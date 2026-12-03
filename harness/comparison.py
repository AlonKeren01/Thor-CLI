"""Compare complete-file and unified-diff edits from identical source copies."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import time

from .errors import PatchDeclined, ThorError
from .openrouter import OpenRouterClient
from .runner import run_program
from .session import Session
from .workspace import Workspace


@dataclass
class ComparisonRow:
    mode: str
    edit_applied: bool
    test_result: str
    model_calls: int
    output_tokens: int | None
    cost: float | None
    edit_elapsed_seconds: float
    elapsed_seconds: float
    response_models: list[str]
    errors: list[str]
    tests: list[dict]


def load_cases(path: Path) -> list[dict]:
    try:
        cases = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise ThorError("Cannot read the comparison case file as JSON.") from None
    if not isinstance(cases, list) or not 1 <= len(cases) <= 32:
        raise ThorError("Provide between 1 and 32 comparison cases.")
    for case in cases:
        if (not isinstance(case, dict) or not isinstance(case.get("args"), list)
                or not all(isinstance(item, str) for item in case["args"])
                or not isinstance(case.get("stdout"), str)
                or type(case.get("exit_code", 0)) is not int):
            raise ThorError("Each case requires string args, expected stdout, and an integer exit_code.")
    return cases


def compare_edits(baseline: Path, filename: str, request: str, cases: list[dict],
                  output: Path, client_factory: Callable[[], OpenRouterClient],
                  approve: Callable[[str], bool], attempts: int = 1,
                  test_timeout: int = 20) -> dict:
    if not 1 <= attempts <= 3:
        raise ThorError("Comparison attempts must be between 1 and 3 per mode.")
    baseline = baseline.resolve()
    source = Workspace(str(baseline.parent), baseline.name).read()
    if source is None:
        raise ThorError("Comparison baseline does not exist.")
    clients = [client_factory(), client_factory()]
    requested_models = [client.model for client in clients]
    if len(set(requested_models)) != 1 or requested_models[0] in ("openrouter/free", "openrouter/auto"):
        raise ThorError("Comparisons require the same fixed model ID for both modes.")
    output = output.resolve()
    if output.exists():
        raise ThorError("Comparison output already exists; choose a fresh directory to preserve prior results.")
    output.mkdir(parents=True)
    rows = []
    for mode, client in zip(("whole", "diff"), clients):
        folder = output / mode
        folder.mkdir()
        workspace = Workspace(str(folder), filename)
        workspace.path.write_bytes(source)
        session = Session(workspace, client, max_calls=attempts, edit_mode=mode, approve=approve)
        errors = []
        applied = False
        started = time.perf_counter()
        for attempt in range(attempts):
            try:
                # A failed edit is atomic, so retries use the same starting file.
                session.change(request)
                applied = True
                break
            except (ThorError, OSError) as error:
                errors.append(str(error))
                if isinstance(error, PatchDeclined) or session.calls == 0:
                    break
                if workspace.read() != source:
                    errors.append("Comparison source changed externally; no retry was made.")
                    break
        edit_elapsed = time.perf_counter() - started
        test_result = "NOT RUN"
        results = []
        if applied:
            test_result = "PASS"
            for case in cases:
                try:
                    result = run_program(workspace, case["args"], timeout=test_timeout)
                except (ThorError, OSError) as error:
                    errors.append(str(error))
                    test_result = "UNVERIFIED"
                    break
                passed = (not result.timed_out and result.exit_code == case.get("exit_code", 0)
                          and result.output == case["stdout"])
                results.append({"args": case["args"], "expected_stdout": case["stdout"],
                                "expected_exit_code": case.get("exit_code", 0),
                                "stdout": result.output, "exit_code": result.exit_code,
                                "passed": passed, "timed_out": result.timed_out})
                if result.timed_out:
                    test_result = "UNVERIFIED"
                    break
                if not passed:
                    test_result = "FAIL"
        usage = client.usage
        tokens = sum(item.output_tokens for item in usage) if usage and all(item.output_tokens is not None for item in usage) else None
        cost = sum(item.cost for item in usage) if usage and all(item.cost is not None for item in usage) else None
        models = sorted({item.model for item in usage if isinstance(item.model, str)})
        row = ComparisonRow(mode, applied, test_result, session.calls, tokens, cost,
                            edit_elapsed, time.perf_counter() - started, models, errors, results)
        rows.append(asdict(row))
        # Save each completed arm even if the next arm is interrupted.
        report = {"model": requested_models[0], "baseline_sha256": hashlib.sha256(source).hexdigest(),
                  "request": request, "cases": cases, "attempt_limit_per_mode": attempts,
                  "test_timeout_seconds": test_timeout, "rows": rows}
        (output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    models = {model for row in rows for model in row["response_models"]}
    report["same_response_model"] = len(models) == 1 if models else None
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def print_comparison(report: dict) -> None:
    print(f"Requested model: {report['model']}; baseline SHA-256: {report['baseline_sha256']}")
    print("Mode   Edit     Tests       Calls  Output tokens  Cost USD     Edit time  Total time")
    for row in report["rows"]:
        tokens = row["output_tokens"] if row["output_tokens"] is not None else "unavailable"
        cost = f"{row['cost']:.6f}" if row["cost"] is not None else "unavailable"
        edit = "applied" if row["edit_applied"] else "FAILED"
        print(f"{row['mode']:<6} {edit:<8} {row['test_result']:<11} {row['model_calls']:<6} {str(tokens):<14} {cost:<12} {row['edit_elapsed_seconds']:.2f}s      {row['elapsed_seconds']:.2f}s")
        for error in row["errors"]:
            print(f"  {error}")
        for case in row["tests"]:
            if not case["passed"]:
                print(f"  Failed case {case['args']!r}: exit={case['exit_code']}; stdout={case['stdout']!r}")
    if report.get("same_response_model") is False:
        print("Warning: different response model IDs were reported; this is not a controlled model comparison.")
