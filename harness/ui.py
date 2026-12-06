"""Loopback-only browser UI around the existing CLI; standard library only."""

from collections import deque
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit
import webbrowser

from . import __version__
from .config import load_local_env
from .errors import ThorError
from .project import find_ripgrep
from .tracing import TraceRecorder
from .unit_tests import TestSuite
from .workspace import Workspace

REPO = Path(__file__).resolve().parent.parent
ASSETS = Path(__file__).resolve().parent / "web"
OUTPUT = REPO / ".local" / "ui-runs"
TAIL_CHARS = 1024 * 1024
LOG_CHARS = 16 * 1024 * 1024
ACTIVE = {"queued", "running", "stopping"}


def settings():
    values = dict(os.environ)
    load_local_env(environ=values)
    return values


def bounded_integer(data, name, default, low, high):
    value = data.get(name, default)
    if type(value) is not int or not low <= value <= high:
        raise ThorError(f"{name} must be an integer from {low} to {high}.")
    return value


def validate_run(data, values):
    if not isinstance(data, dict):
        raise ThorError("Provide a JSON object.")
    allowed = {"action", "workspace", "file", "model", "request", "max_calls", "max_tokens",
               "timeout", "test_timeout", "allow_edits", "semantic_search", "export_respan"}
    if set(data) - allowed:
        raise ThorError("Unsupported run option.")
    action = data.get("action")
    if action not in ("agent", "test", "doctor"):
        raise ThorError("Choose agent, test or doctor.")
    if action == "doctor":
        return {"action": action}
    path, filename = data.get("workspace"), data.get("file", "app.py")
    if not isinstance(path, str) or not path.strip() or len(path) > 4096 or "\x00" in path:
        raise ThorError("Enter an existing workspace folder.")
    if not isinstance(filename, str):
        raise ThorError("Enter a top-level Python entry point.")
    root = Path(path).expanduser()
    if not root.is_absolute():
        root = REPO / root
    workspace = Workspace(str(root), filename)
    timeout = bounded_integer(data, "test_timeout", 20, 1, 120)
    result = {"action": action, "workspace": str(workspace.root), "file": filename, "test_timeout": timeout}
    if action == "test":
        return result
    request, model = data.get("request"), data.get("model")
    if not isinstance(request, str) or not request.strip() or len(request.encode()) > 16384 or "\x00" in request:
        raise ThorError("Enter a request of at most 16 KiB.")
    if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.:/-]*", model):
        raise ThorError("Enter a model ID such as provider/model.")
    if data.get("allow_edits") is not True:
        raise ThorError("Allow validated workspace edits before starting the agent.")
    for name in ("semantic_search", "export_respan"):
        if type(data.get(name, False)) is not bool:
            raise ThorError(f"{name} must be true or false.")
    if not values.get("OPENROUTER_API_KEY", "").strip():
        raise ThorError("Configure OPENROUTER_API_KEY in the local .env before running the agent.")
    if data.get("export_respan") and not values.get("RESPAN_API_KEY", "").strip():
        raise ThorError("Configure RESPAN_API_KEY locally or turn off trace export.")
    suite = TestSuite(workspace, timeout, (values.get("OPENROUTER_API_KEY", ""), values.get("RESPAN_API_KEY", "")))
    if not suite.snapshot:
        raise ThorError("This agent needs a visible test_*.py suite. Supply reviewed tests in the workspace first.")
    if workspace.read() is None:
        raise ThorError("The selected entry point does not exist.")
    result.update(model=model, request=request, allow_edits=True,
                  max_calls=bounded_integer(data, "max_calls", 20, 1, 50),
                  max_tokens=bounded_integer(data, "max_tokens", 2048, 256, 8192),
                  timeout=bounded_integer(data, "timeout", 60, 5, 300),
                  semantic_search=data.get("semantic_search", False), export_respan=data.get("export_respan", False))
    return result


def command_for(spec, folder):
    """A fixed argument vector, never a shell or browser-provided command."""
    prefix = [sys.executable, "-u", "-m", "harness.ui_worker", "--cancel-file", str(folder / "stop"), "--"]
    if spec["action"] == "doctor":
        return prefix + ["doctor", "--tools"]
    common = ["--workspace", spec["workspace"], "--file", spec["file"]]
    if spec["action"] == "test":
        return prefix + ["test", *common, "--timeout", str(spec["test_timeout"])]
    args = prefix + ["agent", *common, "--model", spec["model"], "--request", spec["request"],
                     "--max-calls", str(spec["max_calls"]), "--max-tokens", str(spec["max_tokens"]),
                     "--timeout", str(spec["timeout"]), "--test-timeout", str(spec["test_timeout"]),
                     "--patch-mode", "proposal", "--yes", "--trace-dir", str(folder / "traces")]
    if spec["semantic_search"]:
        args.append("--semantic-search")
    if not spec["export_respan"]:
        args.append("--no-respan")
    return args


def update_summary(summary, line):
    patterns = {
        "request": r"^Model request: (\d+/\d+)$",
        "calls": r"^Model calls: (\d+/\d+);.*stopped: (.+)$",
        "verification": r"^Edits applied: (\d+); unit-test verification: (.+)$",
        "tests": r"^Tests: (\w+); ran: (\d+); passed: (\d+); failed: (\d+); errors: (\d+)",
        "usage": r"^Total output tokens: (\S+); reported cost: (\S+)",
        "trace": r"^Trace ID: ([0-9a-f]{32});",
        "respan": r"^Respan: (.+)$",
        "error": r"^(?:Run error|Error): (.+)$",
    }
    for kind, pattern in patterns.items():
        match = re.search(pattern, line)
        if not match:
            continue
        groups = match.groups()
        if kind == "request":
            summary["calls"] = groups[0]
        elif kind == "calls":
            summary.update(calls=groups[0], stop_reason=groups[1])
        elif kind == "verification":
            summary.update(edits=int(groups[0]), verification=groups[1])
        elif kind == "tests":
            summary.update(tests=groups[0], tests_run=int(groups[1]), passed=int(groups[2]), failed=int(groups[3]), errors=int(groups[4]))
        elif kind == "usage":
            summary.update(output_tokens=groups[0], cost=groups[1])
        else:
            summary[kind] = groups[0]


@dataclass
class Job:
    id: str
    spec: dict
    folder: Path
    state: str = "queued"
    started: float = field(default_factory=time.time)
    finished: float | None = None
    exit_code: int | None = None
    sequence: int = 0
    chars: int = 0
    events: deque = field(default_factory=deque)
    summary: dict = field(default_factory=dict)

    def view(self):
        return {"id": self.id, "action": self.spec["action"], "model": self.spec.get("model"),
                "workspace": self.spec.get("workspace"), "state": self.state, "started": self.started,
                "elapsed_seconds": (self.finished or time.time()) - self.started,
                "exit_code": self.exit_code, "summary": dict(self.summary), "log_path": str(self.folder / "output.log")}


class RunManager:
    def __init__(self, output=OUTPUT, process_factory=subprocess.Popen):
        self.output, self.process_factory = Path(output), process_factory
        self.lock = threading.RLock()
        self.jobs = {}
        self.active = None

    def start(self, data):
        values = settings()
        spec = validate_run(data, values)
        redact = TraceRecorder((values.get("OPENROUTER_API_KEY", ""), values.get("RESPAN_API_KEY", ""))).redact
        with self.lock:
            if self.active and self.jobs[self.active].state in ACTIVE:
                raise RuntimeError("A run is already active. Wait for it or request Stop.")
            identifier = secrets.token_hex(12)
            folder = self.output / identifier
            folder.mkdir(parents=True)
            job = Job(identifier, spec, folder)
            self.jobs[identifier] = job
            self.active = identifier
            # Keep recent in-memory runs; disk evidence is retained.
            for old in list(self.jobs)[:-20]:
                if old != self.active:
                    self.jobs.pop(old)
            self.persist(job, redact)
            # Let the current bounded operation finish and save its evidence on
            # server shutdown, rather than abandoning its stdout/Docker cleanup.
            threading.Thread(target=self.work, args=(job, redact), daemon=False).start()
            return redact(job.view())

    def persist(self, job, redact):
        temporary = job.folder / "run.tmp"
        temporary.write_text(json.dumps(redact(job.view()), indent=2), encoding="utf-8")
        os.replace(temporary, job.folder / "run.json")

    def append(self, job, text):
        with self.lock:
            job.sequence += 1
            job.events.append({"seq": job.sequence, "text": text})
            job.chars += len(text)
            while len(job.events) > 1 and job.chars > TAIL_CHARS:
                job.chars -= len(job.events.popleft()["text"])
            update_summary(job.summary, text.strip())

    def work(self, job, redact):
        process = None
        code = 1
        written = 0
        try:
            if (job.folder / "stop").exists():
                code = 130
                return
            with self.lock:
                if job.state != "stopping":
                    job.state = "running"
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
            process = self.process_factory(command_for(job.spec, job.folder), cwd=REPO, env=env,
                                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                           text=True, encoding="utf-8", errors="replace", shell=False)
            with (job.folder / "output.log").open("w", encoding="utf-8") as log:
                for line in process.stdout:
                    clean = redact(line)
                    if written < LOG_CHARS:
                        part = clean[:LOG_CHARS - written]
                        log.write(part)
                        log.flush()
                        written += len(part)
                    self.append(job, clean[-TAIL_CHARS:])
                code = process.wait()
        except (OSError, ThorError) as error:
            clean = redact(f"Error: {error}\n")
            self.append(job, clean)
            try:
                with (job.folder / "output.log").open("a", encoding="utf-8") as log:
                    log.write(clean)
            except OSError:
                pass
        finally:
            if process is not None and process.stdout is not None:
                process.stdout.close()
            with self.lock:
                job.exit_code, job.finished = code, time.time()
                if (job.folder / "stop").exists() or code == 130:
                    job.state = "stopped"
                elif job.summary.get("stop_reason") == "model-call limit reached":
                    job.state = "limit"
                elif (code == 0 and job.spec["action"] == "agent" and job.summary.get("edits") == 0
                      and job.summary.get("verification") == "NOT RUN"):
                    job.state = "answered"
                else:
                    job.state = "finished" if code == 0 else "failed"
                self.persist(job, redact)

    def stop(self, identifier):
        with self.lock:
            job = self.jobs[identifier]
            if job.state in ACTIVE:
                (job.folder / "stop").touch()
                job.state = "stopping"
                self.append(job, "Stop requested. Finishing the current operation; no later model request will start.\n")
            return job.view()

    def snapshot(self, identifier, after=0):
        with self.lock:
            job = self.jobs[identifier]
            events = [dict(event) for event in job.events if event["seq"] > after]
            return {**job.view(), "events": events, "cursor": job.sequence,
                    "truncated": bool(job.events and after < job.events[0]["seq"] - 1)}

    def list(self):
        with self.lock:
            return [job.view() for job in reversed(list(self.jobs.values()))]

    def close(self):
        with self.lock:
            if self.active:
                self.stop(self.active)


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, manager, workspace, port):
        self.manager, self.workspace, self.token = manager, str(Workspace(workspace).root), secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", port), Handler)
        self.url = f"http://127.0.0.1:{self.server_port}"


class Handler(BaseHTTPRequestHandler):
    server_version = "ThorLocalUI"

    def log_message(self, *args):
        pass  # Never log requests/headers/tokens.

    def respond(self, code, body, content_type="application/json; charset=utf-8"):
        data = json.dumps(body).encode() if not isinstance(body, bytes) else body
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def allowed(self, token=False):
        hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        origins = {"http://" + host for host in hosts}
        if self.headers.get("Host") not in hosts or self.headers.get("Origin", self.server.url) not in origins:
            self.respond(403, {"error": "Local origin required."})
            return False
        if token and not hmac.compare_digest(self.headers.get("X-Thor-Token", "").encode(), self.server.token.encode()):
            self.respond(403, {"error": "Reload the local page before making this request."})
            return False
        return True

    def do_GET(self):
        if not self.allowed():
            return
        parsed = urlsplit(self.path)
        assets = {"/": ("index.html", "text/html; charset=utf-8"),
                  "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                  "/style.css": ("style.css", "text/css; charset=utf-8")}
        try:
            if parsed.path in assets:
                filename, kind = assets[parsed.path]
                self.respond(200, (ASSETS / filename).read_bytes(), kind)
            elif parsed.path == "/api/config":
                values = settings()
                self.respond(200, {"token": self.server.token, "version": __version__, "workspace": self.server.workspace,
                                   "model": values.get("OPENROUTER_MODEL") or "qwen/qwen3-coder-next",
                                   "api_key_configured": bool(values.get("OPENROUTER_API_KEY", "").strip()),
                                   "respan_configured": bool(values.get("RESPAN_API_KEY", "").strip()),
                                   "tools": {"Git": bool(shutil.which("git")), "Docker CLI": bool(shutil.which("docker")), "ripgrep": bool(find_ripgrep())}})
            elif parsed.path == "/api/runs":
                if not self.allowed(token=True):
                    return
                self.respond(200, {"runs": self.server.manager.list()})
            elif re.fullmatch(r"/api/runs/[0-9a-f]{24}", parsed.path):
                if not self.allowed(token=True):
                    return
                after = int(parse_qs(parsed.query).get("after", ["0"])[0])
                if after < 0:
                    raise ValueError
                self.respond(200, self.server.manager.snapshot(parsed.path.rsplit("/", 1)[1], after))
            else:
                self.respond(404, {"error": "Not found."})
        except KeyError:
            self.respond(404, {"error": "Run not found."})
        except (ThorError, OSError, ValueError):
            self.respond(400, {"error": "Cannot load that local resource or configuration."})

    def do_POST(self):
        if not self.allowed(token=True):
            return
        try:
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                self.respond(415, {"error": "JSON required."})
                return
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536:
                self.respond(413, {"error": "Request body is missing or too large."})
                return
            def unique(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError
                    result[key] = value
                return result
            data = json.loads(self.rfile.read(size), object_pairs_hook=unique)
            if self.path == "/api/runs":
                self.respond(202, self.server.manager.start(data))
            elif re.fullmatch(r"/api/runs/[0-9a-f]{24}/stop", self.path):
                self.respond(200, self.server.manager.stop(self.path.split("/")[3]))
            else:
                self.respond(404, {"error": "Not found."})
        except KeyError:
            self.respond(404, {"error": "Run not found."})
        except RuntimeError as error:
            self.respond(409, {"error": str(error)})
        except ThorError as error:
            self.respond(400, {"error": str(error)})
        except (OSError, ValueError, TypeError):
            self.respond(400, {"error": "Cannot start that local operation. Check the form and local settings."})


def serve_ui(port, workspace, open_browser=True):
    if not 1 <= port <= 65535:
        raise ThorError("Choose a port from 1 to 65535.")
    manager = RunManager()
    server = LocalServer(manager, workspace, port)
    print(f"Thor local UI: {server.url}", flush=True)
    print("No model request on startup. Keep this terminal open; Ctrl+C stops the server.", flush=True)
    if open_browser:
        webbrowser.open(server.url)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        print("\nStopping local UI. Active run will stop after its current operation.", flush=True)
    finally:
        manager.close()
        server.server_close()
    return 0
