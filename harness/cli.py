"""Terminal entry points for generating and running a milestone 1 demo."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import shlex
import sys
import shutil
from urllib.request import getproxies

from . import __version__
from .agent import ToolAgent
from .config import load_local_env
from .comparison import compare_edits, load_cases, print_comparison
from .errors import ThorError
from .openrouter import OpenRouterClient
from .runner import IMAGE, run_program
from .session import Session
from .tracing import TraceRecorder
from .workspace import Workspace
from .unit_tests import TestSuite
from .project import check_ripgrep


def positive_int(value: str) -> int:
    try:
        number = int(value)
        if number > 0:
            return number
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("must be a positive integer")


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="python -m harness", description="Thor CLI: generate Python files and preview safe unified-diff edits.")
    result.add_argument("--version", action="version", version=f"Thor CLI {__version__}")
    commands = result.add_subparsers(dest="command", required=True)
    chat = commands.add_parser("chat", help="Generate a Python file or preview a follow-up diff.")
    agent = commands.add_parser("agent", help="Discover, search, read and edit Python modules, then run pinned tests.")
    run = commands.add_parser("run", help="Run the generated file in an isolated Docker container.")
    test = commands.add_parser("test", help="Run all top-level test_*.py files using unittest in Docker.")
    doctor = commands.add_parser("doctor", help="Check the API key without an inference call or displaying the key.")
    apply = commands.add_parser("apply-patch", help="Preview and validate a saved patch against a known source version.")
    compare = commands.add_parser("compare", help="Compare whole-file and diff edits from identical baseline copies.")
    index = commands.add_parser("index", help="Build/refresh the local code embedding index; no API calls.")
    search = commands.add_parser("search-code", help="Search local code embeddings and print paths/line ranges.")
    search_compare = commands.add_parser("compare-search", help="Compare four marked text/embedding lookups and verify index refresh.")
    prepare_models = commands.add_parser("prepare-comparison", help="Prepare two clean Git copies and a withheld acceptance test; zero API calls.")
    prepare_models.add_argument("--model-a", required=True)
    prepare_models.add_argument("--model-b", required=True)
    prepare_models.add_argument("--revision", default="HEAD")
    prepare_models.add_argument("--output", type=Path, required=True)
    prepare_models.add_argument("--max-calls", type=positive_int, default=12)
    prepare_models.add_argument("--max-tokens", type=positive_int, default=2048)
    prepare_models.add_argument("--timeout", type=positive_int, default=60)
    prepare_models.add_argument("--test-timeout", type=positive_int, default=20)
    prepare_models.add_argument("--semantic-search", action="store_true", help="Give both models the same local embedding tool as well as text search.")
    compare_models = commands.add_parser("compare-models", help="Run one prepared, bounded two-model experiment; paid inference.")
    compare_models.add_argument("--plan", type=Path, required=True)
    compare_models.add_argument("--yes", action="store_true", help="Preview and automatically approve workspace patches for both models.")
    compare_models.add_argument("--export-respan", action="store_true", help="Export both redacted traces using the local Respan key.")
    inspect = commands.add_parser("inspect-run", help="Summarize a saved local trace without APIs, retries or source changes.")
    inspect.add_argument("trace", type=Path)
    ui = commands.add_parser("ui", help="Open the local browser interface; no model request on startup.")
    ui.add_argument("--port", type=positive_int, default=8765)
    ui.add_argument("--workspace", default=str(Path(__file__).resolve().parent.parent / "demo"))
    ui.add_argument("--no-browser", action="store_true", help="Print the local URL without opening a browser tab.")
    for command in (index, search, search_compare):
        command.add_argument("--workspace", required=True)
        command.add_argument("--file", default="app.py")
    index.add_argument("--download-model", action="store_true", help="Permit one-time model download; ordinary searches only use cached weights.")
    search.add_argument("--query", required=True)
    search.add_argument("--top-k", type=int, choices=range(1, 11), default=3)
    search_compare.add_argument("--output", type=Path, required=True, help="New result folder outside the demo workspace.")
    search_compare.add_argument("--questions", type=Path, help="Four predeclared questions; default docs/search-questions.json.")
    doctor.add_argument("--timeout", type=positive_int, default=20, help="Key-check timeout in seconds (default: 20).")
    doctor.add_argument("--network", action="store_true", help="Also check proxy presence and the public API without sending the key.")
    doctor.add_argument("--tools", action="store_true", help="Check local Git/Docker executables and ripgrep startup without loading API keys or contacting an API.")
    for command in (chat, run, apply, agent, test):
        command.add_argument("--workspace", required=True, help="Existing demo folder, separate from the harness.")
        command.add_argument("--file", default="app.py", help="Top-level Python filename (default: app.py).")
    chat.add_argument("--model", help="OpenRouter model ID; otherwise use OPENROUTER_MODEL from the environment or local .env, or prompt.")
    chat.add_argument("--request", help="Make one request and exit; omit for an interactive session.")
    chat.add_argument("--max-calls", type=positive_int, default=5, help="Model calls per session (default: 5); no automatic retries.")
    chat.add_argument("--max-tokens", type=positive_int, default=4096, help="Maximum output tokens per call (default: 4096).")
    chat.add_argument("--timeout", type=positive_int, default=60, help="API request timeout in seconds (default: 60).")
    chat.add_argument("--edit-mode", choices=("diff", "whole"), default="diff", help="Existing-file edits use diffs by default; new files use complete source.")
    chat.add_argument("--yes", action="store_true", help="Apply previewed diffs without an interactive confirmation.")
    agent.add_argument("--model", help="Tool-capable model ID, or OPENROUTER_MODEL from local settings.")
    agent.add_argument("--request", required=True, help="Developer request; the model chooses which tools to call.")
    agent.add_argument("--max-calls", type=positive_int, default=5, help="Maximum model requests including failures (default: 5).")
    agent.add_argument("--max-tokens", type=positive_int, default=4096)
    agent.add_argument("--timeout", type=positive_int, default=60, help="API timeout in seconds.")
    agent.add_argument("--test-timeout", type=positive_int, default=20, help="Full-suite test timeout in seconds (default: 20).")
    agent.add_argument("--require-search", action="store_true", help="Also require useful search on read-only completion and preflight ripgrep; every edit already requires preparation.")
    agent.add_argument("--semantic-search", action="store_true", help="Enable preconfigured local embedding search, with index preflight before inference.")
    agent.add_argument("--patch-mode", choices=("diff", "proposal"), default="diff", help="Use raw diffs or require exact-edit proposals generated by make_diff (default: diff).")
    agent.add_argument("--yes", action="store_true", help="Apply tool-requested patches after displaying the preview without confirmation.")
    agent.add_argument("--trace-dir", type=Path, default=Path(__file__).resolve().parent.parent / ".local" / "traces")
    agent.add_argument("--no-respan", action="store_true", help="Keep the redacted local trace but do not export it to Respan.")
    apply.add_argument("--patch", required=True, type=Path, help="UTF-8 unified-diff file.")
    apply.add_argument("--base-sha256", required=True, help="SHA-256 of the source version the patch was made against.")
    apply.add_argument("--yes", action="store_true", help="Apply after displaying the preview without confirmation.")
    compare.add_argument("--baseline", required=True, type=Path, help="Existing Python source used for both starting copies.")
    compare.add_argument("--file", default="app.py", help="Filename inside each comparison workspace.")
    compare.add_argument("--cases", required=True, type=Path, help="JSON cases with args, stdout, and optional exit_code.")
    compare.add_argument("--request", required=True, help="The same developer request for both edit modes.")
    compare.add_argument("--model", required=True, help="Fixed OpenRouter model ID for both modes.")
    compare.add_argument("--output", required=True, type=Path, help="Fresh directory for both workspaces and report.json.")
    compare.add_argument("--attempts", type=int, choices=(1, 2, 3), default=1, help="Call limit per mode, including retries (default: 1).")
    compare.add_argument("--max-tokens", type=positive_int, default=4096)
    compare.add_argument("--timeout", type=positive_int, default=60, help="API timeout in seconds.")
    compare.add_argument("--test-timeout", type=positive_int, default=20, help="Timeout per isolated program check.")
    compare.add_argument("--yes", action="store_true", help="Apply the displayed comparison diff without confirmation.")
    run.add_argument("--timeout", type=positive_int, default=20, help="Program timeout in seconds (default: 20).")
    run.add_argument("arguments", nargs=argparse.REMAINDER, help="Program arguments after --.")
    test.add_argument("--timeout", type=positive_int, default=20, help="Full-suite test timeout in seconds (default: 20).")
    return result


def preview_patch(patch: str, automatic: bool = False) -> bool:
    print("Proposed unified diff:")
    print(patch, end="" if patch.endswith("\n") else "\n")
    if automatic:
        print("Approval: automatic (--yes)")
        return True
    try:
        return input("Apply this patch? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def doctor(args: argparse.Namespace) -> int:
    if args.tools:
        missing = False
        for label, executable in (("Git", "git"), ("Docker CLI", "docker")):
            available = shutil.which(executable) is not None
            print(f"{label}: " + ("available" if available else "missing"))
            missing = missing or not available
        try:
            check_ripgrep()
            print("ripgrep: ready (PATH or ignored .local/tools fallback)")
        except ThorError as error:
            print(str(error))
            missing = True
        print("Local dependency check only; no API keys loaded and no API requests made.")
        return 1 if missing else 0
    api_key = os.environ.get("OPENROUTER_API_KEY", "")
    if not api_key.strip():
        raise ThorError("OPENROUTER_API_KEY is missing in this terminal and the local .env file. Set it locally, then run doctor again.")
    print("API key: configured (value hidden)")
    client = OpenRouterClient(api_key, "openrouter/free", timeout=args.timeout)
    standard_format = re.fullmatch(r"sk-or-v1-[0-9a-f]{64}", client.api_key)
    print("API key format: " + ("matches OpenRouter API keys" if standard_format else "unexpected; recopy the course API key if authentication fails"))
    if args.network:
        proxies = getproxies()
        print("HTTPS proxy: " + ("configured (address hidden)" if proxies.get("https") or proxies.get("all") else "not detected"))
        print("Checking GET /api/v1/models without credentials...")
        client.check_network()
        print("Public API: reachable; JSON model catalog received")
    print("Checking authentication with GET /api/v1/key; no model inference requested.")
    info = client.check_key()
    print("Authentication: accepted by OpenRouter")
    remaining = info.get("limit_remaining")
    if type(remaining) in (int, float):
        print(f"Key spending allowance remaining: ${remaining:.4f}")
    else:
        print("Key spending allowance remaining: not reported; check the course portal.")
    print("The check succeeded. If chat still fails, its HTTP 400 needs separate diagnosis.")
    return 0


def chat(args: argparse.Namespace, workspace: Workspace) -> int:
    model = args.model or os.environ.get("OPENROUTER_MODEL")
    if not model:
        if not sys.stdin.isatty():
            raise ThorError("Provide --model or set OPENROUTER_MODEL in the environment or local .env.")
        model = input("OpenRouter model ID: ").strip()
    client = OpenRouterClient(os.environ.get("OPENROUTER_API_KEY", ""), model, args.max_tokens, args.timeout)
    session = Session(workspace, client, args.max_calls, edit_mode=args.edit_mode,
                      approve=lambda patch: preview_patch(patch, args.yes))
    print(f"Model: {client.model}")
    print(f"Model-call limit: {session.max_calls}; max output tokens: {args.max_tokens}; API timeout: {args.timeout}s")
    print(f"Edit mode: {args.edit_mode}; new files use complete source. Syntax and source-version checks are enforced.")
    if args.request is None:
        print("Enter a request. Type /exit to stop. Run the program separately with python -m harness run.")
    reason = "user exited"
    try:
        while session.calls < session.max_calls:
            if args.request is not None:
                request = args.request
            else:
                try:
                    request = input("thor> ").strip()
                except EOFError:
                    reason = "end of input"
                    break
                if request == "/exit":
                    break
                if not request:
                    continue
            try:
                completion, elapsed = session.change(request)
            except ThorError:
                reason = "request failed"
                raise
            tokens = completion.output_tokens if completion.output_tokens is not None else "unavailable"
            cost = f"${completion.cost:.6f}" if completion.cost is not None else "unavailable"
            print(f"Saved: {workspace.path} ({session.last_mode} edit; syntax checked; behavior unverified)")
            print(f"Response model: {completion.model}; output tokens: {tokens}; reported cost: {cost}; elapsed: {elapsed:.2f}s")
            if args.request is not None:
                reason = "single request completed"
                break
        else:
            reason = "model-call limit reached"
        return 0
    except KeyboardInterrupt:
        reason = "interrupted by user"
        raise
    finally:
        print(f"Model calls: {session.calls}/{session.max_calls}; stopped: {reason}")


def agent_run(args: argparse.Namespace, workspace: Workspace, cancel_requested=None) -> int:
    model = args.model or os.environ.get("OPENROUTER_MODEL")
    if not model:
        raise ThorError("Select a tool-capable model with --model or OPENROUTER_MODEL.")
    client = OpenRouterClient(os.environ.get("OPENROUTER_API_KEY", ""), model, args.max_tokens, args.timeout)
    respan_key = os.environ.get("RESPAN_API_KEY", "").strip()
    if respan_key and (not respan_key.isascii() or any(char.isspace() for char in respan_key) or "\x00" in respan_key):
        raise ThorError("RESPAN_API_KEY contains invalid characters; check it locally.")
    tracer = TraceRecorder((client.api_key, respan_key))
    print(f"Model: {model}; native tools: list_files, read_file, read_lines, search_text, make_diff, apply_diff, run_tests" + (", semantic_search" if args.semantic_search else ""))
    print(f"Model-call limit: {args.max_calls}; API timeout: {args.timeout}s; max output tokens: {args.max_tokens}")
    print("Patch approval: " + ("automatic after preview (--yes)" if args.yes else "interactive"))
    print("Native patch format: add a missing final patch newline; Git recounts hunk counts; source context must match.")
    print("Before edits: file discovery, useful search/context read, source and all visible-test reads, completed baseline tests.")
    print("Preparation results and each target read must reach the model in a prior turn; editing tools stay locked until ready.")
    print("Search on read-only completion: " + ("required (--require-search)" if args.require_search else "optional"))
    print(f"Patch mode: {args.patch_mode}")
    print(f"Unit tests: test_*.py; full-suite timeout: {args.test_timeout}s; tests pinned during repair")

    def notify(name, identifier, result):
        status = "OK" if result["ok"] else "ERROR"
        print(tracer.redact(f"Tool: {name}; call ID: {identifier}; result: {status}"))
        if "preparation" in result:
            prep = result["preparation"]
            print("Editing preparation: " + ("ready" if prep["ready"] else "pending: " + ", ".join(prep["missing"])))
        if not result["ok"]:
            print(tracer.redact(result["error"]))
        if name == "search_text" and result["ok"]:
            print(tracer.redact(f"Search: {result['query']!r}; hits: {len(result['hits'])}; result limit reached: {result['truncated']}"))
            for hit in result["hits"][:20]:
                print(tracer.redact(f"{hit['path']}:{hit['line_number']}: {hit['line'][:1000]}"))
            if len(result["hits"]) > 20:
                print("Terminal preview shows 20 hits; complete tool results are recorded in the trace.")
        if name == "semantic_search" and result["ok"]:
            print(tracer.redact(f"Semantic search: {result['query']!r}; model: {result['model']}"))
            for hit in result["hits"]:
                print(tracer.redact(f"{hit['path']}:{hit['start_line']}-{hit['end_line']}: {hit['symbol']}; cosine={hit['score']:.4f}"))
        if "tests" in result:
            print_tests(result["tests"], tracer.redact)

    agent = ToolAgent(workspace, client, lambda patch: preview_patch(patch, args.yes),
                      tracer, args.max_calls, notify, test_timeout=args.test_timeout, require_search=args.require_search,
                      patch_mode=args.patch_mode, semantic_search=args.semantic_search, cancel_requested=cancel_requested,
                      on_model_request=lambda current, limit: print(f"Model request: {current}/{limit}", flush=True))
    result = agent.run(args.request)
    if result.final_text:
        print("Model response:")
        print(tracer.redact(result.final_text))
    if result.error:
        print(f"Run error: {tracer.redact(result.error)}")
    print(f"Model calls: {result.model_calls}/{args.max_calls}; tool results: {result.tool_calls}; stopped: {result.stop_reason}")
    print(f"Edits applied: {result.edits_applied}; unit-test verification: {result.verification}")
    usage = client.usage
    tokens = sum(item.output_tokens for item in usage) if usage and all(item.output_tokens is not None for item in usage) else "unavailable"
    cost = sum(item.cost for item in usage) if usage and all(item.cost is not None for item in usage) else None
    print(f"Total output tokens: {tokens}; reported cost: " + (f"${cost:.6f}" if cost is not None else "unavailable"))
    trace_file = tracer.save(args.trace_dir)
    print(f"Trace ID: {tracer.trace_id}; local trace: {trace_file}")
    trace_failed = False
    if respan_key and not args.no_respan and result.stop_reason != "interrupted by user":
        try:
            tracer.export(respan_key)
            print("Respan: trace export accepted. Open Respan Logs and find this trace ID.")
        except ThorError as error:
            trace_failed = True
            print(str(error))
    else:
        print("Respan: not exported; local trace preserved.")
    if result.stop_reason == "interrupted by user":
        return 130
    return 0 if result.stop_reason == "model finished" and not trace_failed else 1


def print_tests(report: dict, redact=lambda text: text) -> None:
    print(f"Test command: {report['command']}")
    print(f"Discovery: {report['discovery']}; timeout: {report['timeout_seconds']}s; network disabled")
    if report["output"]:
        print(redact(report["output"]), end="" if report["output"].endswith("\n") else "\n")
    print(f"Tests: {report['status']}; ran: {report['tests_run']}; passed: {report['passed']}; failed: {report['failed']}; errors: {report['errors']}; skipped: {report['skipped']}; expected failures: {report['expected_failures']}; unexpected successes: {report['unexpected_successes']}")
    for problem in report["problems"]:
        print(redact(f"Failing test: {problem['name']}\n{problem['error']}"))
    print(f"Test exit status: {report['exit_code']}; " + redact(report["reason"]))


def main(argv: list[str] | None = None, cancel_requested=None) -> int:
    args = parser().parse_args(argv)
    print(f"Thor CLI {__version__}")
    try:
        if args.command == "ui":
            from .ui import serve_ui
            return serve_ui(args.port, args.workspace, not args.no_browser)
        if args.command in ("chat", "doctor", "compare", "agent", "index", "search-code", "compare-search", "compare-models") and not (args.command == "doctor" and args.tools):
            load_local_env()
        if args.command == "inspect-run":
            from .inspection import inspect_trace, print_inspection
            print_inspection(inspect_trace(args.trace))
            return 0
        if args.command == "prepare-comparison":
            from .model_comparison import prepare_comparison
            plan = prepare_comparison(args.output, [args.model_a, args.model_b], args.revision, args.max_calls,
                                      args.max_tokens, args.timeout, args.test_timeout, args.semantic_search)
            print(f"Prepared: {args.output.resolve() / 'plan.json'}; clean revision: {plan['revision']}")
            print(f"Models: {', '.join(plan['models'])}; call limit: {args.max_calls} each, {2 * args.max_calls} total")
            print("No API calls or key loading. Acceptance test is withheld outside both model workspaces.")
            return 0
        if args.command == "compare-models":
            from .model_comparison import load_plan, run_comparison, print_model_comparison
            plan = load_plan(args.plan)
            print(f"Models: {', '.join(plan['models'])}; call limit: {plan['limits']['max_calls']} each")
            print("Same revision/request/tools/visible tests. Held-out test evaluated after BOTH runs stop.")
            api_key = os.environ.get("OPENROUTER_API_KEY", "")
            respan_key = os.environ.get("RESPAN_API_KEY", "")
            if args.export_respan and not respan_key:
                raise ThorError("Set RESPAN_API_KEY locally or omit --export-respan; no model calls made.")
            def client_factory(model, limits):
                return OpenRouterClient(api_key, model, limits["max_tokens"], limits["timeout"])
            def progress(slot, name, identifier, result):
                print(f"{slot}: {name} ({identifier}): {'OK' if result['ok'] else 'ERROR'}")
                if "preparation" in result:
                    prep = result["preparation"]
                    print(f"{slot}: editing preparation: " + ("ready" if prep["ready"] else "pending: " + ", ".join(prep["missing"])))
                if not result["ok"]:
                    print(TraceRecorder((api_key, respan_key)).redact(result["error"]))
                if "tests" in result:
                    print_tests(result["tests"], TraceRecorder((api_key, respan_key)).redact)
            report = run_comparison(args.plan, client_factory, lambda patch: preview_patch(patch, args.yes),
                                    (api_key, respan_key), (lambda tracer: tracer.export(respan_key)) if args.export_respan else None,
                                    progress)
            print_model_comparison(report)
            print(f"Saved report: {args.plan.resolve().parent / 'report.json'}")
            if report["status"].startswith("interrupted"):
                return 130
            return 0 if report["status"] == "complete" else 1
        if args.command == "doctor":
            return doctor(args)
        if args.command == "compare":
            if args.model in ("openrouter/free", "openrouter/auto"):
                raise ThorError("Comparison requires a fixed model ID.")
            print(f"Model-call limit: {args.attempts} per mode; {2 * args.attempts} total")
            report = compare_edits(
                args.baseline, args.file, args.request, load_cases(args.cases), args.output,
                lambda: OpenRouterClient(os.environ.get("OPENROUTER_API_KEY", ""), args.model, args.max_tokens, args.timeout),
                lambda patch: preview_patch(patch, args.yes), args.attempts, args.test_timeout,
            )
            print_comparison(report)
            print(f"Results: {args.output.resolve() / 'report.json'}")
            passed = all(row["edit_applied"] and row["test_result"] == "PASS" for row in report["rows"])
            return 0 if passed and report.get("same_response_model") is not False else 1
        workspace = Workspace(args.workspace, args.file)
        print(f"Workspace: {workspace.root}; source: {workspace.filename}")
        if args.command in ("index", "search-code", "compare-search"):
            from .project import Project
            from .semantic import FastEmbedder, SemanticIndex
            from .search_comparison import DEFAULT_QUESTIONS, compare_search, print_search_comparison
            import json
            print("Embeddings: local CPU; no OpenRouter calls. Downloads: " + ("permitted" if getattr(args, "download_model", False) else "disabled"))
            embedder = FastEmbedder(download=getattr(args, "download_model", False))
            project = Project(workspace, (os.environ.get("OPENROUTER_API_KEY", ""), os.environ.get("RESPAN_API_KEY", "")))
            if args.command == "compare-search":
                report = compare_search(project, embedder, args.output, args.questions or DEFAULT_QUESTIONS)
                print_search_comparison(report)
                print(f"Report: {args.output.resolve() / 'report.json'}")
                return 0 if report["refresh_check"]["current_lines_verified"] else 1
            index = SemanticIndex(project, embedder)
            if args.command == "index":
                print(json.dumps(index.refresh(), indent=2))
            else:
                result = index.search(args.query, args.top_k)
                for hit in result["hits"]:
                    print(f"{hit['path']}:{hit['start_line']}-{hit['end_line']} {hit['symbol']}; cosine={hit['score']:.4f}; sha256={hit['sha256']}")
            return 0
        if args.command == "test":
            report = TestSuite(workspace, args.timeout).run()
            print_tests(report)
            return 0 if report["status"] == "PASS" else 1
        if args.command == "chat":
            return chat(args, workspace)
        if args.command == "agent":
            return agent_run(args, workspace, cancel_requested)
        if args.command == "apply-patch":
            before = workspace.read()
            if before is None or hashlib.sha256(before).hexdigest() != args.base_sha256.lower():
                raise ThorError("Source does not match the supplied base SHA-256; file unchanged.")
            try:
                patch = args.patch.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                raise ThorError("Patch file must use UTF-8 encoding; file unchanged.") from None
            if not preview_patch(patch, args.yes):
                raise ThorError("Patch declined; file unchanged.")
            workspace.apply_diff(patch, before)
            print("Patch applied atomically; syntax checked; behavior unverified.")
            return 0
        arguments = args.arguments
        if arguments[:1] == ["--"]:
            arguments = arguments[1:]
        print(f"Program: {shlex.join(['python', workspace.filename, *arguments])}")
        print(f"Isolation: Docker {IMAGE}; network disabled; timeout: {args.timeout}s")
        result = run_program(workspace, arguments, args.timeout)
        print(result.output, end="" if result.output.endswith("\n") else "\n")
        if result.timed_out:
            print(f"Program timed out after {args.timeout}s.")
        print(f"Exit status: {result.exit_code}")
        return result.exit_code if 0 <= result.exit_code <= 125 else 1
    except (ThorError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
