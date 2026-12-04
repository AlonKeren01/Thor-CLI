"""A pinned, read-only unittest suite executed entirely inside Docker."""

import hashlib
import json

from .errors import ThorError
from .runner import run_isolated
from .workspace import Workspace
from .project import Project

PATTERN = "test_*.py"
BOOTSTRAP_NAME = "__thor_unittest__.py"
COMMAND = f"python -I -B /workspace/{BOOTSTRAP_NAME}"
MARKER = "THOR_UNITTEST_RESULT="

# Import the standard library before adding the explicit demo directory. This
# wrapper uses the same discover() and TextTestRunner as unittest's CLI, while
# reporting counts without guessing them from human-readable output.
BOOTSTRAP = r'''import json
import sys
import unittest

sys.path.insert(0, "/workspace")

class Result(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.passed = 0

    def addSuccess(self, test):
        self.passed += 1
        super().addSuccess(test)

suite = unittest.defaultTestLoader.discover("/workspace", pattern="test_*.py")
result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2, resultclass=Result).run(suite)
problems = [{"name": str(test), "error": message[-2000:]}
            for test, message in result.failures + result.errors]
problems += [{"name": str(test), "error": "Unexpected success of an expected-failure test"}
             for test in result.unexpectedSuccesses]
report = {"tests_run": result.testsRun, "passed": result.passed,
          "failed": len(result.failures), "errors": len(result.errors),
          "skipped": len(result.skipped), "expected_failures": len(result.expectedFailures),
          "unexpected_successes": len(result.unexpectedSuccesses), "problems": problems}
print("THOR_UNITTEST_RESULT=" + json.dumps(report), flush=True)
sys.exit(0 if result.wasSuccessful() else 1)
'''


class TestSuite:
    """Freeze all top-level test_*.py files for this repair session."""

    def __init__(self, workspace: Workspace, timeout: int = 20, known_secrets=()):
        if timeout < 1:
            raise ThorError("Test timeout must be positive.")
        if workspace.filename == BOOTSTRAP_NAME or workspace.filename.startswith("test_"):
            raise ThorError("Select the program source, not a test or the reserved test runner.")
        self.workspace, self.timeout = workspace, timeout
        self.known_secrets = tuple(value for value in known_secrets if value)
        self.project = Project(workspace, self.known_secrets)
        self.snapshot = self._read_tests()

    def _read_tests(self):
        files = {}
        for path in sorted(self.workspace.root.glob(PATTERN)):
            if not path.stem.isidentifier():
                raise ThorError("Unit-test filenames must be importable Python module names.")
            data = Workspace(str(self.workspace.root), path.name).read()
            if data is None:
                raise ThorError("Unit-test files changed while preparing the suite.")
            files[path.name] = data
        return files

    def check_unchanged(self):
        if self._read_tests() != self.snapshot:
            raise ThorError("Unit tests changed during the repair; restart with a reviewed suite.")

    def run(self) -> dict:
        report = {"status": "UNVERIFIED", "command": COMMAND,
                  "discovery": f"unittest discover -s /workspace -p '{PATTERN}' -v",
                  "timeout_seconds": self.timeout, "exit_code": None, "timed_out": False,
                  "tests_run": 0, "passed": 0, "failed": 0, "errors": 0,
                  "skipped": 0, "expected_failures": 0, "unexpected_successes": 0,
                  "problems": [], "output": "", "reason": ""}
        try:
            self.check_unchanged()
            if not self.snapshot:
                raise ThorError("No test_*.py files were found; no tests ran.")
            source = self.workspace.read()
            if source is None:
                raise ThorError("The program source does not exist; no tests ran.")
            files = self.project.snapshot()
            if files.get(self.workspace.filename) != source:
                raise ThorError("Selected program source is excluded from the project inventory.")
            if any(files.get(name) != data for name, data in self.snapshot.items()):
                raise ThorError("A unit-test file is excluded or changed; no tests ran.")
            if any(secret.encode() in data for secret in self.known_secrets for data in files.values()):
                raise ThorError("A staged file contains a configured credential; tests were not run.")
            report["source_sha256"] = hashlib.sha256(source).hexdigest()
            report["test_sha256"] = {name: hashlib.sha256(data).hexdigest() for name, data in self.snapshot.items()}
            report["project_sha256"] = Project.hashes(files)
            files[BOOTSTRAP_NAME] = BOOTSTRAP.encode("utf-8")
            result = run_isolated(files, ["python", "-I", "-B", f"/workspace/{BOOTSTRAP_NAME}"],
                                  self.timeout, keep_tail=True)
            report.update(output=result.output, exit_code=result.exit_code, timed_out=result.timed_out)
            if self._read_tests() != self.snapshot or Project.hashes(self.project.snapshot()) != report["project_sha256"]:
                raise ThorError("Program or unit tests changed while tests ran; result is unverified.")
            if result.timed_out:
                raise ThorError(f"Tests timed out after {self.timeout} seconds.")
            prefix, separator, summary = result.output.rpartition(MARKER)
            try:
                # Docker multiplexes stdout/stderr: trailing stderr may arrive
                # after the stdout report. Decode the object and keep later log
                # text instead of rejecting an otherwise complete report.
                summary = summary.lstrip()
                counts, report_end = json.JSONDecoder().raw_decode(summary) if separator else (None, 0)
                fields = ("tests_run", "passed", "failed", "errors", "skipped", "expected_failures", "unexpected_successes")
                if (not isinstance(counts, dict) or any(type(counts.get(key)) is not int or counts[key] < 0 for key in fields)
                        or not isinstance(counts.get("problems"), list)
                        or any(not isinstance(item, dict) or not isinstance(item.get("name"), str)
                               or not isinstance(item.get("error"), str) for item in counts["problems"])):
                    raise ValueError
            except (ValueError, TypeError):
                raise ThorError("Test command did not produce a complete unittest report; check Docker and test output.") from None
            report.update({key: counts[key] for key in (*fields, "problems")})
            report["output"] = (prefix.rstrip() + "\n" + summary[report_end:].strip()).rstrip() + "\n"
            if counts["tests_run"] == 0:
                raise ThorError("No tests ran; the suite is empty or discovery/setup could not complete.")
            if counts["failed"] or counts["errors"] or counts["unexpected_successes"]:
                report.update(status="FAIL", reason="The full unit-test suite has failures or errors.")
            elif result.exit_code != 0:
                raise ThorError(f"Test command exited with status {result.exit_code}; edit is unverified.")
            elif counts["passed"] == 0:
                raise ThorError("No passing tests ran (the suite may be empty or entirely skipped/expected failures).")
            else:
                report.update(status="PASS", reason="The full pinned unit-test suite passed.")
        except (ThorError, OSError) as error:
            report.update(status="UNVERIFIED", reason=str(error))
        return report
