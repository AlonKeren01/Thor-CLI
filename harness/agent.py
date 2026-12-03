"""An explicitly bounded native OpenRouter tool loop."""

from dataclasses import dataclass
import json

from .errors import ThorError
from .openrouter import OpenRouterClient
from .tools import TOOL_SCHEMAS, ToolDispatcher
from .tracing import TraceRecorder
from .workspace import Workspace
from .unit_tests import TestSuite

AGENT_PROMPT = """You are Thor, a coding agent working in a single demo workspace.
Use native read_file, apply_diff, and run_tests tool calls. Always read a file before describing
its actual contents or editing it. Use the selected filename for the initial read,
then use the exact paths and hashes returned by the tools for patches. Apply
changes using a correctly counted Git unified diff with context, including the
--- a/filename and +++ b/filename headers before each @@ hunk header.
Do not return code or a patch as plain text instead of using apply_diff.
Read the visible test_*.py files to understand the expected behavior. Run run_tests
before a repair to observe the failure. apply_diff automatically runs the same full
unittest suite after every applied edit. If tests fail, read the error and repair
the program, then check the returned rerun result. Never edit or weaken the tests.
You can access existing top-level Python files only and edit only the selected
program source. There is no shell tool. A missing, empty, skipped-only, timed-out,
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
                 tracer: TraceRecorder, max_calls: int = 5, notify=None, test_timeout: int = 20):
        if max_calls < 1:
            raise ThorError("Model-call limit must be positive.")
        self.workspace, self.client, self.tracer = workspace, client, tracer
        self.dispatcher = ToolDispatcher(workspace, approve, tracer.known_secrets,
                                         TestSuite(workspace, test_timeout, tracer.known_secrets))
        self.max_calls = max_calls
        self.notify = notify or (lambda name, identifier, result: None)
        self.messages = []

    def run(self, request: str) -> AgentResult:
        if not request.strip() or len(request.encode("utf-8")) > 16384:
            raise ThorError("Provide a nonempty request of at most 16 KiB.")
        self.messages = [{"role": "system", "content": AGENT_PROMPT + f"\nSelected source filename: {self.workspace.filename}"},
                         {"role": "user", "content": request}]
        calls, tools = 0, 0
        seen_ids = set()
        final, reason, failure = "", "model-call limit reached", None
        with self.tracer.span("thor.agent") as root:
            root.set("traceloop.span.kind", "agent")
            root.set("traceloop.workflow.name", "thor.agent")
            root.set("traceloop.entity.input", request)
            root.set("thor.model_call_limit", self.max_calls)
            try:
                while calls < self.max_calls:
                    calls += 1
                    with self.tracer.span("thor.turn", root.id) as turn:
                        turn.set("traceloop.span.kind", "task")
                        turn.set("thor.model_call", calls)
                        with self.tracer.span("openrouter.chat", turn.id, kind=3) as model_span:
                            model_span.set("gen_ai.system", "openrouter")
                            model_span.set("gen_ai.provider.name", "openrouter")
                            model_span.set("gen_ai.request.model", self.client.model)
                            model_span.set("llm.request.type", "chat")
                            model_span.set("traceloop.entity.input", self.messages)
                            reply = self.client.tool_chat(self.messages, TOOL_SCHEMAS)
                            model_span.set("gen_ai.response.model", reply.model)
                            model_span.set("gen_ai.usage.completion_tokens", reply.output_tokens)
                            model_span.set("thor.reported_cost_usd", reply.cost)
                            model_span.set("traceloop.entity.output", reply.message)
                        self.messages.append(reply.message)
                        requested = reply.message.get("tool_calls", [])
                        if not requested:
                            final = reply.message.get("content") or ""
                            reason = "model finished"
                            verification = self.dispatcher.verification()
                            if verification == "FAIL":
                                reason = "tests failed"
                            elif verification == "UNVERIFIED" or (self.dispatcher.edits_applied and verification != "PASS"):
                                reason = "edit unverified"
                            break
                        if any(call["id"] in seen_ids for call in requested):
                            raise ThorError("The model reused a tool-call ID; no calls from this response were executed.")
                        seen_ids.update(call["id"] for call in requested)
                        declined = False
                        for call in requested:
                            tools += 1
                            name = call["function"]["name"]
                            with self.tracer.span(f"tool.{name}", turn.id) as tool_span:
                                tool_span.set("traceloop.span.kind", "tool")
                                tool_span.set("gen_ai.tool.name", name)
                                tool_span.set("gen_ai.tool.call.id", call["id"])
                                tool_span.set("thor.model_span_id", model_span.id)
                                tool_span.set("traceloop.entity.input", call["function"]["arguments"])
                                result = ({"ok": False, "error": "Skipped after the user declined a patch."} if declined
                                          else self.dispatcher.execute(name, call["function"]["arguments"]))
                                tool_span.set("traceloop.entity.output", result)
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
            root.set("traceloop.entity.output", final)
        return AgentResult(final, reason, calls, tools, self.dispatcher.edits_applied, failure,
                           self.dispatcher.verification())
