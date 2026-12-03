"""Terminal entry points for generating and running a milestone 1 demo."""

import argparse
import os
import re
import shlex
import sys
from urllib.request import getproxies

from . import __version__
from .config import load_local_env
from .errors import ThorError
from .openrouter import OpenRouterClient
from .runner import IMAGE, run_program
from .session import Session
from .workspace import Workspace


def positive_int(value: str) -> int:
    try:
        number = int(value)
        if number > 0:
            return number
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("must be a positive integer")


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="python -m harness", description="Thor CLI: generate and revise one Python file using OpenRouter.")
    result.add_argument("--version", action="version", version=f"Thor CLI {__version__}")
    commands = result.add_subparsers(dest="command", required=True)
    chat = commands.add_parser("chat", help="Generate a complete file and make follow-up requests.")
    run = commands.add_parser("run", help="Run the generated file in an isolated Docker container.")
    doctor = commands.add_parser("doctor", help="Check the API key without an inference call or displaying the key.")
    doctor.add_argument("--timeout", type=positive_int, default=20, help="Key-check timeout in seconds (default: 20).")
    doctor.add_argument("--network", action="store_true", help="Also check proxy presence and the public API without sending the key.")
    for command in (chat, run):
        command.add_argument("--workspace", required=True, help="Existing demo folder, separate from the harness.")
        command.add_argument("--file", default="app.py", help="Top-level Python filename (default: app.py).")
    chat.add_argument("--model", help="OpenRouter model ID; otherwise use OPENROUTER_MODEL from the environment or local .env, or prompt.")
    chat.add_argument("--request", help="Make one request and exit; omit for an interactive session.")
    chat.add_argument("--max-calls", type=positive_int, default=5, help="Model calls per session (default: 5); no automatic retries.")
    chat.add_argument("--max-tokens", type=positive_int, default=4096, help="Maximum output tokens per call (default: 4096).")
    chat.add_argument("--timeout", type=positive_int, default=60, help="API request timeout in seconds (default: 60).")
    run.add_argument("--timeout", type=positive_int, default=20, help="Program timeout in seconds (default: 20).")
    run.add_argument("arguments", nargs=argparse.REMAINDER, help="Program arguments after --.")
    return result


def doctor(args: argparse.Namespace) -> int:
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
    session = Session(workspace, client, args.max_calls)
    print(f"Model: {client.model}")
    print(f"Model-call limit: {session.max_calls}; max output tokens: {args.max_tokens}; API timeout: {args.timeout}s")
    print("Edits replace the whole file automatically after syntax and stale-file checks.")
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
            print(f"Saved: {workspace.path} (complete file; syntax checked; behavior unverified)")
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


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    print(f"Thor CLI {__version__}")
    try:
        if args.command in ("chat", "doctor"):
            load_local_env()
        if args.command == "doctor":
            return doctor(args)
        workspace = Workspace(args.workspace, args.file)
        print(f"Workspace: {workspace.root}; source: {workspace.filename}")
        if args.command == "chat":
            return chat(args, workspace)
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
