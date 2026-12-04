"""Two-model experiment with identical Git baselines and a held-out input.

Preparation is offline. Acceptance code stays outside both workspaces and is
only staged for isolated evaluation after both inference loops have stopped.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from .agent import ToolAgent
from .errors import ThorError
from .project import Project, check_ripgrep
from .tracing import TraceRecorder
from .unit_tests import TestSuite
from .workspace import Workspace

REPO = Path(__file__).resolve().parent.parent
SLOTS = ("model-a", "model-b")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, data):
    """Replace only this experiment's metadata, never an existing experiment."""
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def git_bytes(repo, *arguments):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    try:
        # Scope ownership trust to this explicit repo for this read only. This
        # also works under Windows sandbox accounts without global Git edits.
        result = subprocess.run(["git", "-c", f"safe.directory={Path(repo).resolve().as_posix()}", *arguments],
                                cwd=repo, env=env, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        raise ThorError("Cannot read the selected Git baseline.") from None
    if result.returncode:
        raise ThorError("Selected Git revision or baseline file is unavailable.")
    return result.stdout


def validate_models(models):
    if (not isinstance(models, list) or len(models) != 2
            or any(not isinstance(m, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.:/-]+", m) for m in models)
            or any(m.startswith("openrouter/") for m in models)):
        raise ThorError("Select two fixed tool-capable model IDs, not routing aliases.")
    # Requiring different publishers makes the intended Qwen/Mistral-style
    # family comparison explicit. The user must still choose actual families.
    if models[0].split("/")[0].casefold() == models[1].split("/")[0].casefold():
        raise ThorError("Choose models from different families/publishers for this comparison.")


def harness_hashes():
    return {p.name: sha(p.read_bytes()) for p in sorted((REPO / "harness").glob("*.py"))}


def prepare_comparison(output: Path, models: list[str], revision="HEAD", max_calls=12,
                       max_tokens=2048, timeout=60, test_timeout=20, semantic=False):
    validate_models(models)
    if any(type(n) is not int or n < 1 for n in (max_calls, max_tokens, timeout, test_timeout)):
        raise ThorError("Call/token limits and timeouts must be positive integers.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]{0,99}", revision):
        raise ThorError("Use a commit hash or ordinary Git revision name.")
    commit = git_bytes(REPO, "rev-parse", "--verify", "--end-of-options", revision + "^{commit}").decode().strip()
    names = git_bytes(REPO, "ls-tree", "--name-only", "-z", commit + ":demo").decode().split("\0")
    files = {name: git_bytes(REPO, "show", f"{commit}:demo/{name}")
             for name in names if name and name.endswith(".py") and "/" not in name}
    if not {"app.py", "operations.py", "test_app.py"} <= set(files):
        raise ThorError("Choose the multi-file calculator revision used for milestone 5.")
    files["test_division.py"] = git_bytes(REPO, "show", f"{commit}:tests/fixtures/division_suite.py")
    request = git_bytes(REPO, "show", f"{commit}:docs/requests/integer-division.txt")
    acceptance = (REPO / "acceptance" / "division_acceptance.py").read_bytes()
    output = output.resolve()
    if output.exists():
        raise ThorError("Choose a new comparison directory; saved runs cannot be overwritten.")
    if output.is_relative_to(REPO / "demo") or output.is_relative_to(REPO / "harness"):
        raise ThorError("Keep comparison output outside the demo and harness directories.")
    output.mkdir(parents=True)
    for slot in SLOTS:
        root = output / slot / "workspace"
        root.mkdir(parents=True)
        for name, data in files.items():
            (root / name).write_bytes(data)
        # Also applies all normal path, credential and generated-file filters.
        if Project.hashes(Project(Workspace(str(root))).snapshot()) != Project.hashes(files):
            raise ThorError("Baseline contains an excluded project file; no model request was made.")
    (output / "holdout").mkdir()
    (output / "holdout" / "test_acceptance.py").write_bytes(acceptance)
    (output / "request.txt").write_bytes(request)
    plan = {"format": 1, "revision": commit, "models": models,
            "limits": {"max_calls": max_calls, "max_tokens": max_tokens, "timeout": timeout, "test_timeout": test_timeout},
            "semantic_search": bool(semantic), "require_search": True, "patch_mode": "proposal",
            "baseline_sha256": Project.hashes(files), "request_sha256": sha(request),
            "acceptance_sha256": sha(acceptance), "harness_sha256": harness_hashes(),
            "acceptance_policy": "Do not stage, read into a prompt or index, or evaluate until both model runs stop."}
    write_json(output / "plan.json", plan)
    return plan


def load_plan(path):
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
        if plan["format"] != 1 or plan["require_search"] is not True or plan["patch_mode"] != "proposal":
            raise ValueError
        validate_models(plan["models"])
        if set(plan["limits"]) != {"max_calls", "max_tokens", "timeout", "test_timeout"}:
            raise ValueError
        if any(type(v) is not int or v < 1 for v in plan["limits"].values()) or type(plan["semantic_search"]) is not bool:
            raise ValueError
        for key in ("request_sha256", "acceptance_sha256"):
            if not isinstance(plan[key], str) or not re.fullmatch(r"[0-9a-f]{64}", plan[key]):
                raise ValueError
        for key in ("baseline_sha256", "harness_sha256"):
            if not isinstance(plan[key], dict) or not plan[key] or not all(
                isinstance(k, str) and isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v)
                for k, v in plan[key].items()
            ):
                raise ValueError
        return plan
    except (OSError, ValueError, KeyError, TypeError):
        raise ThorError("Cannot load a valid prepared model-comparison plan.") from None


def acceptance_test(workspace, data, timeout, known_secrets=()):
    """Use the SAME Docker/unittest runner but keep holdout out of saved versions."""
    files = Project(workspace, known_secrets).snapshot()
    with tempfile.TemporaryDirectory(prefix="thor-acceptance-") as folder:
        root = Path(folder)
        for name, content in files.items():
            if not name.startswith("test_"):
                (root / name).write_bytes(content)
        (root / "test_acceptance.py").write_bytes(data)
        return TestSuite(Workspace(folder), timeout, known_secrets).run()


def usage_summary(client):
    usage = client.usage
    return {"output_tokens": sum(u.output_tokens for u in usage) if usage and all(u.output_tokens is not None for u in usage) else None,
            "reported_cost_usd": sum(u.cost for u in usage) if usage and all(u.cost is not None for u in usage) else None,
            "response_models": sorted({u.model for u in usage if u.model})}


def run_comparison(plan_path: Path, client_factory, approve, known_secrets=(),
                   export=None, notify=None, visible_runner=None, acceptance_runner=None):
    """No implicit model switch, inference retry, or re-use of consumed plans."""
    plan_path = plan_path.resolve()
    output = plan_path.parent
    plan = load_plan(plan_path)
    if (output / "run-started.json").exists():
        raise ThorError("This comparison already started. Prepare a fresh plan for another paid run.")
    if plan["harness_sha256"] != harness_hashes():
        raise ThorError("Harness changed since preparation. Prepare a fresh plan before inference.")
    request = (output / "request.txt").read_bytes()
    holdout_path = output / "holdout" / "test_acceptance.py"
    if sha(request) != plan["request_sha256"] or sha(holdout_path.read_bytes()) != plan["acceptance_sha256"]:
        raise ThorError("Request or held-out test changed since preparation; no model calls made.")
    check_ripgrep()
    agents = []
    limits = plan["limits"]
    for slot, model in zip(SLOTS, plan["models"]):
        workspace = Workspace(str(output / slot / "workspace"))
        if not workspace.root.is_relative_to(output):
            raise ThorError("Prepared workspace resolves outside the experiment directory.")
        if Project.hashes(Project(workspace, known_secrets).snapshot()) != plan["baseline_sha256"]:
            raise ThorError("A model workspace differs from the clean baseline; no model calls made.")
        tracer = TraceRecorder(known_secrets)
        client = client_factory(model, limits)
        if client.model != model:
            raise ThorError("Client model differs from the prepared selection; no model calls made.")
        def progress(name, identifier, result, slot=slot):
            if notify:
                notify(slot, name, identifier, result)
        agent = ToolAgent(workspace, client, approve, tracer, limits["max_calls"], progress,
                          test_timeout=limits["test_timeout"], require_search=True, patch_mode="proposal",
                          semantic_search=plan["semantic_search"])
        agents.append((slot, workspace, client, tracer, agent))
    if agents[0][-1].tool_schemas != agents[1][-1].tool_schemas:
        raise ThorError("Comparison tool schemas differ; no model calls made.")
    if plan["semantic_search"] and (agents[0][-1].dispatcher.semantic_index.embedder.identity
                                    != agents[1][-1].dispatcher.semantic_index.embedder.identity):
        raise ThorError("Local embedding configurations differ; no model calls made.")
    # Freeze the exact schemas and mark the budget consumed before any request.
    write_json(output / "tools.json", agents[0][-1].tool_schemas)
    try:
        with (output / "run-started.json").open("x", encoding="utf-8") as stream:
            json.dump({"started_unix": time.time(), "models": plan["models"]}, stream)
    except FileExistsError:
        raise ThorError("Comparison was already started by another process.") from None
    report = {"revision": plan["revision"], "models": plan["models"], "limits": limits,
              "acceptance_sha256": plan["acceptance_sha256"], "rows": [], "status": "incomplete; acceptance withheld",
              "acceptance_evaluated_after_both_runs": False}
    acceptance_runner = acceptance_runner or acceptance_test
    for slot, workspace, client, tracer, agent in agents:
        # Check the second baseline again in case it was modified during run A.
        if Project.hashes(Project(workspace, known_secrets).snapshot()) != plan["baseline_sha256"]:
            raise ThorError("Clean comparison baseline changed during the first run; second run not started.")
        started = time.perf_counter()
        result = agent.run(request.decode("utf-8").strip())
        elapsed = time.perf_counter() - started
        evaluation_started = time.perf_counter()
        visible = (visible_runner(workspace, limits["test_timeout"], known_secrets) if visible_runner
                   else agent.dispatcher.run_tests())
        visible_seconds = time.perf_counter() - evaluation_started
        trace_path = tracer.save(output / slot / "traces")
        exported = "not requested"
        if export and result.stop_reason != "interrupted by user":
            try:
                export(tracer)
                exported = "accepted"
            except (ThorError, OSError) as error:
                exported = tracer.redact(str(error))
        after = Project.hashes(Project(workspace, known_secrets).snapshot())
        row = {"model_id": client.model, "slot": slot, "visible_result": visible["status"],
               "visible_tests": visible, "acceptance_result": "NOT RUN", "model_calls": result.model_calls,
               "elapsed_seconds": elapsed, "stop_reason": result.stop_reason, "error": result.error,
               "visible_evaluation_seconds": visible_seconds,
               "edits_applied": result.edits_applied,
               "changed_source_files": [name for name in sorted(set(after) | set(plan["baseline_sha256"]))
                                        if not name.startswith("test_") and after.get(name) != plan["baseline_sha256"].get(name)],
               "delivered_sha256": after, "trace_id": tracer.trace_id, "trace_path": str(trace_path),
               "respan": exported, **usage_summary(client)}
        report["rows"].append(row)
        write_json(output / "report.json", tracer.redact(report))
        if result.stop_reason == "interrupted by user":
            report["status"] = "interrupted; acceptance withheld because both runs did not finish"
            write_json(output / "report.json", tracer.redact(report))
            return report
    # There is deliberately no acceptance evaluation in the loop above.
    acceptance = holdout_path.read_bytes()
    if sha(acceptance) != plan["acceptance_sha256"]:
        raise ThorError("Held-out test changed during inference; acceptance evaluation refused.")
    for row, (_, workspace, _, tracer, _) in zip(report["rows"], agents):
        if Project.hashes(Project(workspace, known_secrets).snapshot()) != row["delivered_sha256"]:
            raise ThorError("Saved model version changed before acceptance evaluation.")
        evaluation_started = time.perf_counter()
        result = acceptance_runner(workspace, acceptance, limits["test_timeout"], known_secrets)
        row["acceptance_result"] = result["status"]
        row["acceptance_tests"] = result
        row["acceptance_evaluation_seconds"] = time.perf_counter() - evaluation_started
    report["acceptance_evaluated_after_both_runs"] = True
    report["status"] = "complete"
    # Redact all reporters' known credentials, including evaluator diagnostics.
    for _, _, _, tracer, _ in agents:
        report = tracer.redact(report)
    write_json(output / "report.json", report)
    return report


def print_model_comparison(report):
    print("Model | Visible tests | Acceptance | Calls | Agent seconds | Output tokens | Reported USD")
    for row in report["rows"]:
        cost = row["reported_cost_usd"]
        print(f"{row['model_id']} | {row['visible_result']} | {row['acceptance_result']} | {row['model_calls']} | {row['elapsed_seconds']:.2f} | {row['output_tokens'] if row['output_tokens'] is not None else 'unavailable'} | {f'{cost:.6f}' if cost is not None else 'unavailable'}")
        print(f"  stopped: {row['stop_reason']}; edits: {row['edits_applied']}; changed: {', '.join(row['changed_source_files']) or 'none'}")
        if row["error"]:
            print(f"  error: {row['error']}")
    print(f"Comparison: {report['status']}")
    print("Unavailable/unsupported models are recorded as failures. Select another fixed model ID in a NEW plan; no automatic fallback or retry.")
