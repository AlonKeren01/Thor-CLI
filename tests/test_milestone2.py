"""Patch safety and comparison accounting checks without model inference."""

from contextlib import redirect_stderr, redirect_stdout
import difflib
import hashlib
from io import BytesIO, StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.cli import main
from harness.comparison import compare_edits, load_cases
from harness.errors import ThorError
from harness.openrouter import Completion, OpenRouterClient
from harness.runner import RunResult
from harness.session import Session
from harness.workspace import Workspace


def diff(before, after, filename="app.py"):
    return "".join(difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True), fromfile=f"a/{filename}", tofile=f"b/{filename}"))


def api_response(content, tokens=10, cost=0.001, finish="stop"):
    return BytesIO(json.dumps({"model": "test/model", "choices": [{"finish_reason": finish, "message": {"content": content}}], "usage": {"completion_tokens": tokens, "cost": cost}}).encode())


class PatchTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.workspace = Workspace(self.folder.name)
        self.before = b"def value():\n    return 1\n\nprint(value())\n"
        self.workspace.path.write_bytes(self.before)

    def test_valid_diff_is_applied(self):
        after = self.before.decode().replace("return 1", "return 2")
        self.workspace.apply_diff(diff(self.before.decode(), after), self.before)
        self.assertEqual(self.workspace.read(), after.encode())

    def test_stale_source_is_preserved(self):
        self.workspace.path.write_bytes(b"print('external edit')\n")
        with self.assertRaisesRegex(ThorError, "changed"):
            self.workspace.apply_diff(diff(self.before.decode(), "print(2)\n"), self.before)
        self.assertEqual(self.workspace.read(), b"print('external edit')\n")

    def test_second_bad_hunk_never_partially_modifies_file(self):
        patch_text = "--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n def value():\n-    return 1\n+    return 2\n@@ -4 +4 @@\n-print(missing())\n+print(2)\n"
        with self.assertRaises(ThorError):
            self.workspace.apply_diff(patch_text, self.before)
        self.assertEqual(self.workspace.read(), self.before)

    def test_other_paths_multiple_files_and_mode_changes_are_rejected(self):
        valid = diff(self.before.decode(), "print(2)\n")
        attempts = [
            diff(self.before.decode(), "print(2)\n", "../outside.py"),
            diff(self.before.decode(), "print(2)\n", "other.py"),
            valid + diff("print(1)\n", "print(2)\n", "other.py"),
            "old mode 100644\nnew mode 100755\n" + valid,
            "not a diff\n",
        ]
        for candidate in attempts:
            with self.subTest(candidate=candidate[:70]), self.assertRaises(ThorError):
                self.workspace.apply_diff(candidate, self.before)
            self.assertEqual(self.workspace.read(), self.before)

    def test_syntax_error_keeps_original(self):
        with self.assertRaisesRegex(ThorError, "syntax"):
            self.workspace.apply_diff(diff(self.before.decode(), "def broken(:\n"), self.before)
        self.assertEqual(self.workspace.read(), self.before)

    def test_bare_headers_are_supported(self):
        candidate = diff(self.before.decode(), "print(2)\n").replace("--- a/app.py", "--- app.py").replace("+++ b/app.py", "+++ app.py")
        self.workspace.apply_diff(candidate, self.before)
        self.assertEqual(self.workspace.read(), b"print(2)\n")

    def test_no_final_newline_markers_are_supported(self):
        self.workspace.path.write_bytes(b"print(1)")
        candidate = "--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-print(1)\n\\ No newline at end of file\n+print(2)\n\\ No newline at end of file\n"
        self.workspace.apply_diff(candidate, b"print(1)")
        self.assertEqual(self.workspace.read(), b"print(2)")

    def test_manual_patch_hash_failure_leaves_source_unchanged(self):
        patch_file = Path(self.folder.name, "edit.diff")
        patch_file.write_text(diff(self.before.decode(), "print(2)\n"), encoding="utf-8")
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            result = main(["apply-patch", "--workspace", self.folder.name, "--patch", str(patch_file), "--base-sha256", "0" * 64, "--yes"])
        self.assertEqual(result, 1)
        self.assertEqual(self.workspace.read(), self.before)

    def test_manual_patch_shows_preview_and_applies(self):
        patch_file = Path(self.folder.name, "edit.diff")
        patch_file.write_text(diff(self.before.decode(), "print(2)\n"), encoding="utf-8")
        output = StringIO()
        with redirect_stdout(output):
            result = main(["apply-patch", "--workspace", self.folder.name, "--patch", str(patch_file), "--base-sha256", hashlib.sha256(self.before).hexdigest(), "--yes"])
        self.assertEqual(result, 0)
        self.assertIn("Proposed unified diff", output.getvalue())
        self.assertEqual(self.workspace.read(), b"print(2)\n")


class DiffSessionTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.workspace = Workspace(self.folder.name)
        self.workspace.path.write_bytes(b"print(1)\n")

    @patch("harness.openrouter.urlopen")
    def test_model_is_asked_for_diff_and_decline_preserves_file(self, send):
        send.return_value = api_response(diff("print(1)\n", "print(2)\n"))
        shown = []
        session = Session(self.workspace, OpenRouterClient("test-key", "test/model"), edit_mode="diff", approve=lambda candidate: shown.append(candidate) or False)
        with self.assertRaisesRegex(ThorError, "declined"):
            session.change("Print 2")
        messages = json.loads(send.call_args.args[0].data)["messages"]
        self.assertIn("Git unified diff", messages[0]["content"])
        self.assertEqual(len(shown), 1)
        self.assertEqual(self.workspace.read(), b"print(1)\n")

    @patch("harness.openrouter.urlopen")
    def test_edit_during_preview_is_not_overwritten(self, send):
        send.return_value = api_response(diff("print(1)\n", "print(2)\n"))
        def approve(candidate):
            self.workspace.path.write_bytes(b"print('external')\n")
            return True
        session = Session(self.workspace, OpenRouterClient("test-key", "test/model"), edit_mode="diff", approve=approve)
        with self.assertRaisesRegex(ThorError, "changed"):
            session.change("Print 2")
        self.assertEqual(self.workspace.read(), b"print('external')\n")

    @patch("harness.openrouter.urlopen")
    def test_new_file_in_diff_mode_still_uses_complete_source(self, send):
        self.workspace.path.unlink()
        send.return_value = api_response("print(2)\n")
        session = Session(self.workspace, OpenRouterClient("test-key", "test/model"), edit_mode="diff")
        session.change("Print 2")
        self.assertEqual(session.last_mode, "whole")
        self.assertEqual(self.workspace.read(), b"print(2)\n")

    @patch("harness.openrouter.urlopen")
    def test_diff_trailing_blank_context_survives_api_normalization(self, send):
        candidate = "--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n-print(1)\n+print(2)\n \n"
        send.return_value = api_response("```diff\n" + candidate + "```\n")
        client = OpenRouterClient("test-key", "test/model")
        self.assertEqual(client.complete([]).code, candidate)

    @patch("harness.openrouter.urlopen")
    def test_usage_is_kept_for_incomplete_replies(self, send):
        send.return_value = api_response("partial", tokens=99, cost=0.002, finish="length")
        client = OpenRouterClient("test-key", "test/model")
        with self.assertRaises(ThorError):
            client.complete([])
        self.assertEqual(client.usage[0].output_tokens, 99)
        self.assertEqual(client.usage[0].cost, 0.002)


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.baseline = Path(self.folder.name, "baseline.py")
        self.baseline.write_bytes(b"print(1)\n")
        self.output = Path(self.folder.name, "results")
        self.cases = [{"args": [], "stdout": "2\n", "exit_code": 0}]

    def compare(self, attempts=1):
        return compare_edits(self.baseline, "app.py", "Print 2", self.cases, self.output,
                             lambda: OpenRouterClient("test-key", "test/model"), lambda candidate: True, attempts)

    @patch("harness.comparison.run_program", return_value=RunResult("2\n", 0))
    @patch("harness.openrouter.urlopen")
    def test_identical_start_request_tests_and_saved_versions(self, send, run):
        send.side_effect = [api_response("print(2)\n", 20), api_response(diff("print(1)\n", "print(2)\n"), 10)]
        report = self.compare()
        requests = [json.loads(call.args[0].data) for call in send.call_args_list]
        self.assertEqual(requests[0]["model"], requests[1]["model"])
        self.assertEqual(requests[0]["messages"][1], requests[1]["messages"][1])
        self.assertEqual([row["test_result"] for row in report["rows"]], ["PASS", "PASS"])
        self.assertEqual([row["output_tokens"] for row in report["rows"]], [20, 10])
        for mode in ("whole", "diff"):
            self.assertEqual((self.output / mode / "app.py").read_bytes(), b"print(2)\n")
        self.assertEqual(self.baseline.read_bytes(), b"print(1)\n")
        self.assertEqual(run.call_count, 2)
        self.assertTrue((self.output / "report.json").exists())

    @patch("harness.comparison.run_program", return_value=RunResult("2\n", 0))
    @patch("harness.openrouter.urlopen")
    def test_failed_patch_is_failed_even_if_old_program_could_pass_tests(self, send, run):
        send.side_effect = [api_response("print(2)\n"), api_response("not a diff")]
        report = self.compare()
        row = report["rows"][1]
        self.assertFalse(row["edit_applied"])
        self.assertEqual(row["test_result"], "NOT RUN")
        self.assertEqual(run.call_count, 1)
        self.assertEqual((self.output / "diff" / "app.py").read_bytes(), b"print(1)\n")

    @patch("harness.comparison.run_program", return_value=RunResult("2\n", 0))
    @patch("harness.openrouter.urlopen")
    def test_retry_usage_and_missing_measurements(self, send, run):
        send.side_effect = [api_response("invalid python !", 5, 0.001), api_response("print(2)", 7, 0.002), api_response(diff("print(1)\n", "print(2)\n"), None, None)]
        report = self.compare(attempts=2)
        whole, patch_row = report["rows"]
        self.assertEqual(whole["model_calls"], 2)
        self.assertEqual(whole["output_tokens"], 12)
        self.assertAlmostEqual(whole["cost"], 0.003)
        self.assertIsNone(patch_row["output_tokens"])
        self.assertIsNone(patch_row["cost"])
        self.assertGreaterEqual(whole["elapsed_seconds"], whole["edit_elapsed_seconds"])

    def test_output_is_never_overwritten(self):
        self.output.mkdir()
        with self.assertRaisesRegex(ThorError, "already exists"):
            self.compare()

    @patch("harness.openrouter.urlopen")
    def test_different_model_ids_are_rejected_before_any_call(self, send):
        clients = iter([OpenRouterClient("test-key", "test/one"), OpenRouterClient("test-key", "test/two")])
        with self.assertRaisesRegex(ThorError, "same fixed model"):
            compare_edits(self.baseline, "app.py", "Print 2", self.cases, self.output,
                          lambda: next(clients), lambda candidate: True)
        send.assert_not_called()

    @patch("harness.comparison.run_program", return_value=RunResult("2\n", 0))
    @patch("harness.openrouter.urlopen")
    def test_declined_diff_is_not_retried(self, send, run):
        send.side_effect = [api_response("print(2)\n"), api_response(diff("print(1)\n", "print(2)\n"))]
        report = compare_edits(self.baseline, "app.py", "Print 2", self.cases, self.output,
                               lambda: OpenRouterClient("test-key", "test/model"), lambda candidate: False, attempts=3)
        self.assertEqual(report["rows"][1]["model_calls"], 1)
        self.assertFalse(report["rows"][1]["edit_applied"])
        self.assertEqual(send.call_count, 2)

    @patch("harness.comparison.run_program", return_value=RunResult("2\n", 0))
    @patch("harness.openrouter.urlopen")
    def test_external_edit_stops_retries_and_is_preserved(self, send, run):
        send.side_effect = [api_response("print(2)\n"), api_response(diff("print(1)\n", "print(2)\n"))]
        def approve(candidate):
            (self.output / "diff" / "app.py").write_bytes(b"print('external')\n")
            return True
        report = compare_edits(self.baseline, "app.py", "Print 2", self.cases, self.output,
                               lambda: OpenRouterClient("test-key", "test/model"), approve, attempts=3)
        self.assertEqual(report["rows"][1]["model_calls"], 1)
        self.assertEqual((self.output / "diff" / "app.py").read_bytes(), b"print('external')\n")
        self.assertEqual(send.call_count, 2)

    @patch("harness.comparison.run_program", return_value=RunResult("", 124, True))
    @patch("harness.openrouter.urlopen")
    def test_timed_out_checks_are_unverified(self, send, run):
        send.side_effect = [api_response("print(2)\n"), api_response(diff("print(1)\n", "print(2)\n"))]
        report = self.compare()
        self.assertEqual([row["test_result"] for row in report["rows"]], ["UNVERIFIED", "UNVERIFIED"])

    def test_case_schema_rejects_empty_or_invalid_checks(self):
        case_file = Path(self.folder.name, "cases.json")
        for cases in ([], [{}], [{"args": [1], "stdout": "2"}]):
            case_file.write_text(json.dumps(cases), encoding="utf-8")
            with self.assertRaises(ThorError):
                load_cases(case_file)


if __name__ == "__main__":
    unittest.main()
