"""An explicitly bounded native OpenRouter tool loop."""

from dataclasses import dataclass
from copy import deepcopy
import json

from .errors import ThorError
from .openrouter import OpenRouterClient
from .tools import TOOL_SCHEMAS, SEMANTIC_TOOL_SCHEMA, ToolDispatcher
from .tracing import TraceRecorder
from .workspace import Workspace
from .unit_tests import TestSuite
from .project import check_ripgrep
from .preparation import EDIT_TOOLS, EditPreparation

AGENT_PROMPT = """You are Thor, a coding agent working in a single demo workspace.
Use native list_files, read_file, read_lines, search_text, make_diff, apply_diff, and run_tests.
Editing tools are withheld until preparation results have reached you. Before
proposing or applying any edit: list the files, find a nonempty search result,
read its context and the relevant source modules, read ALL pinned visible test
files completely, and run the full baseline tests on the unchanged project.
read_file or combined read_lines ranges can cover a test file. A completed
baseline PASS or FAIL is valid; UNVERIFIED, empty or timed-out runs are not.
Each tool result includes preparation progress and the next required action.
You may batch independent preparation calls. Once all prerequisites have arrived,
make_diff and apply_diff become available. Do not call tools not yet advertised.
Every edit target must have been read in an earlier model turn. After the first
edit, use the same pinned tests and their repair feedback; do not repeat the
original preparation for each module. Keep both modules' names/imports consistent
with the behavior specified in the visible tests.
Discover available modules with list_files and find relevant code using literal
search_text. Search treats | and other regex characters literally; use separate
queries for alternatives. If no hits are returned, retry a shorter plain term.
For a multi-module change, find a nonempty search result and read its context
before editing. Each text hit includes its path, line_number and matching line. Read
the relevant range with read_lines (1-based inclusive, at most 200 lines), or use
read_file for the whole module. Always read a file before describing or editing it.
Use exact paths and full-file hashes returned by reads for patches. Apply
existing-file changes by preferably calling make_diff with small exact old_text
and new_text fragments copied from a read, then apply_diff with its proposal_id.
Thor constructs the unified diff; do not retype that generated patch. For a raw
diff instead, apply
changes using a correctly counted Git unified diff with context, including the
--- a/filename and +++ b/filename headers before each @@ hunk header.
Git recounts hunk line counts, but context/removal lines must match the file
exactly. When appending code, added blank lines start with +, not a space.
Do not return code or a patch as plain text instead of using apply_diff.
Read the visible test_*.py files to understand the expected behavior. Run run_tests
before a repair to observe the failure. apply_diff automatically runs the same full
unittest suite after every applied edit. If tests fail, read the error and repair
the program, then check the returned rerun result. Never edit or weaken the tests.
You can access top-level Python project modules and tests. You may change several
modules by separate apply_diff calls. To create a module, first read its missing
path; use base_sha256=null and --- /dev/null with +++ b/filename in the new-file
diff. Tests stay unchanged. Intermediate refactor steps may fail tests until the
other module is updated; continue repairing within the call limit. There is no
shell tool. A missing, empty, skipped-only, timed-out,
or broken test run leaves an edit unverified. Report success only when the full
suite has passed for the current source. If unverified, explain the reason.
After a tool error, use the error to correct your request within the remaining call
limit. When finished, briefly describe what you actually did. If asked only to read,
do not modify any files.
"""


@dataclass(frozen=True)
class AgentResult:
    final_text: str
    stop_reason: str
    model_calls: int
    tool_calls: int
    edits_applied: int
    error: str | None = None
    verification: str = "NOT RUN"


class ToolAgent:
    def __init__(self, workspace: Workspace, client: OpenRouterClient, approve,
                 tracer: TraceRecorder, max_calls: int = 5, notify=None, test_timeout: int = 20,
                 require_search: bool = False, patch_mode: str = "diff", semantic_search: bool = False,
                 cancel_requested=None, on_model_request=None):
        if max_calls < 1:
            raise ThorError("Model-call limit must be positive.")
        # This dependency cannot be repaired by a workspace-limited model. Stop
        # before inference rather than spending the call budget retrying it.
        self.search_executable = check_ripgrep() if require_search else None
        self.workspace, self.client, self.tracer = workspace, client, tracer
        self.dispatcher = ToolDispatcher(workspace, approve, tracer.known_secrets,
                                         TestSuite(workspace, test_timeout, tracer.known_secrets))
        if semantic_search:
            from .semantic import FastEmbedder, SemanticIndex
            self.dispatcher.semantic_index = SemanticIndex(self.dispatcher.project, FastEmbedder())
            # Stop before paid inference if local setup/indexing fails.
            self.dispatcher.semantic_index.refresh()
        self.max_calls = max_calls
        self.cancel_requested = cancel_requested or (lambda: False)
        self.on_model_request = on_model_request or (lambda current, limit: None)
        self.notify = notify or (lambda name, identifier, result: None)
        self.messages = []
        self.preparation = EditPreparation()
        self.require_search = require_search
        if patch_mode not in ("diff", "proposal"):
            raise ThorError("Patch mode must be diff or proposal.")
        self.patch_mode = patch_mode
        self.tool_schemas = deepcopy(TOOL_SCHEMAS)
        if semantic_search:
            self.tool_schemas.append(deepcopy(SEMANTIC_TOOL_SCHEMA))
        if patch_mode == "proposal":
            apply_schema = next(t["function"] for t in self.tool_schemas if t["function"]["name"] == "apply_diff")
            apply_schema["parameters"]["properties"].pop("diff")
            apply_schema["parameters"]["required"].append("proposal_id")
            apply_schema["description"] = "Apply a make_diff proposal using its path, base_sha256 and proposal_id. Preview, version/Git checks, and pinned tests are enforced."

    def run(self, request: str) -> AgentResult:
        if not request.strip() or len(request.encode("utf-8")) > 16384:
            raise ThorError("Provide a nonempty request of at most 16 KiB.")
        # The entry point is a local execution setting, never initial context.
        # The model discovers filenames and source through its tools.
        extra = ("\nThis run requires a nonempty search result delivered to you before any edit."
                 if self.require_search else "")
        if self.patch_mode == "proposal":
            extra += "\nThis run requires make_diff proposals for edits. Supply exact replacement fragments to make_diff, then apply_diff with the returned proposal_id. Do not send raw diff text."
        if self.dispatcher.semantic_index is not None:
            extra += "\nYou can also call semantic_search for code names or natural-language lookup. It uses local embeddings and returns paths and inclusive line ranges. Read matching code with read_lines. A nonempty semantic result also satisfies the search-before-edit requirement."
        self.messages = [{"role": "system", "content": AGENT_PROMPT + extra},
                         {"role": "user", "content": request}]
        system_prompt = self.messages[0]["content"]
        calls, tools = 0, 0
        seen_ids = set()
        delivered_search_ids = []
        positive_search_ids = []
        final, reason, failure = "", "model-call limit reached", None
        with self.tracer.span("thor.agent") as root:
            root.set("traceloop.span.kind", "agent")
            root.set("traceloop.workflow.name", "thor.agent")
            root.set("traceloop.entity.input", request)
            root.set("thor.model_call_limit", self.max_calls)
            root.set("thor.require_search", self.require_search)
            root.set("thor.patch_mode", self.patch_mode)
            root.set("thor.require_edit_preparation", True)
            try:
                while calls < self.max_calls:
                    if self.cancel_requested():
                        raise KeyboardInterrupt
                    calls += 1
                    self.messages[0]["content"] = (system_prompt +
                        f"\nThis is model request {calls} of {self.max_calls}. After this response, "
                        f"{self.max_calls - calls} model requests remain. Batch independent tools when "
                        "their arguments are already known, and reserve requests to apply proposals "
                        "and repair any test failures. The harness will stop at the limit.")
                    # Only results from a previous turn are in this request.
                    # A search and edit requested together cannot depend on a
                    # search result that the model has not received yet.
                    received_positive_ids = list(positive_search_ids)
                    prepared = self.preparation.status(self.dispatcher)
                    delivered_reads = dict(self.dispatcher.snapshots)
                    delivered_baseline = (dict(self.preparation.baseline["project_sha256"])
                                          if prepared["ready"] else None)
                    available_tools = [tool for tool in self.tool_schemas
                                       if prepared["ready"] or tool["function"]["name"] not in EDIT_TOOLS]
                    with self.tracer.span("thor.turn", root.id) as turn:
                        turn.set("traceloop.span.kind", "task")
                        turn.set("thor.model_call", calls)
                        with self.tracer.span("openrouter.chat", turn.id, kind=3) as model_span:
                            model_span.set("gen_ai.system", "openrouter")
                            model_span.set("gen_ai.provider.name", "openrouter")
                            model_span.set("gen_ai.request.model", self.client.model)
                            model_span.set("llm.request.type", "chat")
                            model_span.set("traceloop.entity.input", self.messages)
                            model_span.set("thor.received_search_call_ids", delivered_search_ids)
                            model_span.set("thor.received_positive_search_call_ids", received_positive_ids)
                            model_span.set("thor.edit_preparation", prepared)
                            model_span.set("thor.model_call", calls)
                            model_span.set("thor.remaining_model_calls", self.max_calls - calls)
                            self.on_model_request(calls, self.max_calls)
                            reply = self.client.tool_chat(self.messages, available_tools)
                            model_span.set("gen_ai.response.model", reply.model)
                            model_span.set("gen_ai.usage.completion_tokens", reply.output_tokens)
                            model_span.set("thor.reported_cost_usd", reply.cost)
                            model_span.set("traceloop.entity.output", reply.message)
                        self.messages.append(reply.message)
                        if self.cancel_requested():
                            raise KeyboardInterrupt
                        requested = reply.message.get("tool_calls", [])
                        if not requested:
                            final = reply.message.get("content") or ""
                            reason = "model finished"
                            verification = self.dispatcher.verification()
                            if verification == "FAIL":
                                reason = "tests failed"
                            elif verification == "UNVERIFIED" or (self.dispatcher.edits_applied and verification != "PASS"):
                                reason = "edit unverified"
                            elif self.require_search and not received_positive_ids:
                                reason = "required search not completed"
                            break
                        if any(call["id"] in seen_ids for call in requested):
                            raise ThorError("The model reused a tool-call ID; no calls from this response were executed.")
                        seen_ids.update(call["id"] for call in requested)
                        declined = False
                        for call in requested:
                            if self.cancel_requested():
                                raise KeyboardInterrupt
                            tools += 1
                            name = call["function"]["name"]
                            with self.tracer.span(f"tool.{name}", turn.id) as tool_span:
                                tool_span.set("traceloop.span.kind", "tool")
                                tool_span.set("gen_ai.tool.name", name)
                                tool_span.set("gen_ai.tool.call.id", call["id"])
                                tool_span.set("thor.model_span_id", model_span.id)
                                tool_span.set("traceloop.entity.input", call["function"]["arguments"])
                                current_preparation = (self.preparation.status(self.dispatcher)
                                                       if name in EDIT_TOOLS and prepared["ready"] else prepared)
                                if declined:
                                    result = {"ok": False, "error": "Skipped after the user declined a patch."}
                                elif name in EDIT_TOOLS and not prepared["ready"]:
                                    result = {"ok": False, "error": "Before proposing or applying edits, complete preparation in a previous model turn. Missing: " + ", ".join(prepared["missing"]) + ". " + prepared["next"]}
                                elif name in EDIT_TOOLS and (not current_preparation["ready"] or
                                        (not self.preparation.started and self.preparation.baseline["project_sha256"] != delivered_baseline)):
                                    result = {"ok": False, "error": "Project or preparation changed after this model request began. Complete and receive the updated preparation results before editing. " + current_preparation["next"]}
                                else:
                                    try:
                                        requested_args = json.loads(call["function"]["arguments"])
                                    except ValueError:
                                        requested_args = {}
                                    if (name in EDIT_TOOLS and isinstance(requested_args, dict)
                                            and isinstance(requested_args.get("path"), str)
                                            and (requested_args["path"] not in delivered_reads
                                                 or requested_args["path"] not in self.dispatcher.snapshots
                                                 or self.dispatcher.snapshots[requested_args["path"]] != delivered_reads[requested_args["path"]])):
                                        result = {"ok": False, "error": "Read this target with read_file or read_lines and receive the result before proposing or applying its edit in a later model turn."}
                                    elif (name == "apply_diff" and self.patch_mode == "proposal"
                                            and (not isinstance(requested_args, dict) or "proposal_id" not in requested_args or "diff" in requested_args)):
                                        result = {"ok": False, "error": "Use make_diff with exact old_text/new_text edits first, then apply_diff with its proposal_id. Raw patch text is disabled in this run."}
                                    else:
                                        result = self.dispatcher.execute(name, call["function"]["arguments"])
                                self.preparation.observe(name, result)
                                result["preparation"] = self.preparation.status(self.dispatcher)
                                tool_span.set("thor.edit_preparation", result["preparation"])
                                tool_span.set("traceloop.entity.output", result)
                                if name in ("search_text", "semantic_search") and result["ok"]:
                                    tool_span.set("thor.search.query", result["query"])
                                    tool_span.set("thor.search.hit_count", len(result["hits"]))
                                    tool_span.set("thor.search.truncated", result["truncated"])
                                    # Each hit gets its own child span so a long
                                    # tool-history attribute cannot hide it.
                                    for hit in result["hits"]:
                                        with self.tracer.span("search.hit", tool_span.id) as hit_span:
                                            hit_span.set("traceloop.span.kind", "task")
                                            hit_span.set("gen_ai.tool.call.id", call["id"])
                                            hit_span.set("thor.search.path", hit["path"])
                                            hit_span.set("thor.search.line_number", hit.get("line_number", hit.get("start_line")))
                                            hit_span.set("thor.search.end_line", hit.get("end_line"))
                                            hit_span.set("thor.search.score", hit.get("score"))
                                            hit_span.set("thor.search.line", hit.get("line", ""))
                                            hit_span.set("thor.search.line_truncated", len(hit.get("line", "")) > 16384)
                                            hit_span.set("thor.search.sha256", hit["sha256"])
                                    delivered_search_ids.append(call["id"])
                                    if result["hits"]:
                                        positive_search_ids.append(call["id"])
                                if "tests" in result:
                                    tool_span.set("thor.tests.status", result["tests"]["status"])
                                    tool_span.set("thor.tests.passed", result["tests"]["passed"])
                                    tool_span.set("thor.tests.failed", result["tests"]["failed"])
                                if not result["ok"]:
                                    tool_span.error(result["error"])
                                declined = declined or result.get("declined", False)
                            self.messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result)})
                            self.notify(name, call["id"], result)
                        if declined:
                            reason = "user declined patch"
                            break
            except (ThorError, OSError) as error:
                reason, failure = "model request or protocol failed", str(error)
                root.error(error)
            except KeyboardInterrupt:
                reason = "interrupted by user"
                root.error(reason)
            root.set("thor.stop_reason", reason)
            root.set("thor.model_calls", calls)
            root.set("thor.tool_calls", tools)
            root.set("thor.edits_applied", self.dispatcher.edits_applied)
            root.set("thor.verification", self.dispatcher.verification())
            root.set("thor.edit_preparation", self.preparation.status(self.dispatcher))
            root.set("traceloop.entity.output", final)
        return AgentResult(final, reason, calls, tools, self.dispatcher.edits_applied, failure,
                           self.dispatcher.verification())
