"""Controlled comparison boundaries and offline trace analysis; no paid calls."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from io import BytesIO

from harness.cli import main
from harness.errors import ThorError
from harness.inspection import inspect_trace, print_inspection
from harness.model_comparison import acceptance_test, prepare_comparison, run_comparison, validate_models
from harness.model_comparison import REPO
from harness.openrouter import OpenRouterClient, ENDPOINT
from harness.tracing import TraceRecorder
from harness.workspace import Workspace
from test_milestone3 import call, response


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name) / "experiment"
        self.models = ["qwen/test-model", "mistralai/test-model"]
        files = {p.name: p.read_bytes() for p in (REPO / "demo").glob("*.py")}
        def baseline(repo, *args):
            if args[0] == "rev-parse":
                return b"a" * 40
            if args[0] == "ls-tree":
                return "\0".join(files).encode() + b"\0"
            path = args[1].split(":",1)[1]
            if path.startswith("demo/"):
                return files[path.split("/",1)[1]]
            return (REPO / path).read_bytes()
        with patch("harness.model_comparison.git_bytes", side_effect=baseline):
            self.plan = prepare_comparison(self.output, self.models, max_calls=2)
        self.path = self.output / "plan.json"

    def factory(self, model, limits):
        return OpenRouterClient("fixture-not-a-real-key", model, limits["max_tokens"], limits["timeout"])

    @staticmethod
    def failed_visible(workspace, timeout, secrets):
        assert not (workspace.root / "test_acceptance.py").exists()
        return {"status":"FAIL", "tests_run":18}

    def test_preparation_is_identical_and_holdout_is_outside_workspaces(self):
        a, b = (self.output / slot / "workspace" for slot in ("model-a", "model-b"))
        self.assertEqual({p.name:p.read_bytes() for p in a.iterdir()}, {p.name:p.read_bytes() for p in b.iterdir()})
        self.assertEqual(len(list(a.glob("*.py"))), 4)
        self.assertTrue((self.output / "holdout" / "test_acceptance.py").is_file())
        self.assertNotIn("negative_divisor_rounds_down", (self.output / "request.txt").read_text())

    @patch("harness.openrouter.urlopen")
    def test_both_failures_kept_and_holdout_runs_only_after_both_stop(self, send):
        send.side_effect = [response([call("search_text", {"query":"compute_product"}, "a1")]), response(content="Cannot finish"),
                            response([call("search_text", {"query":"compute_product"}, "b1")]), response(content="Cannot finish")]
        accept_events = []

        def acceptance(workspace, data, timeout, secrets):
            self.assertEqual(send.call_count, 4)
            self.assertIn(b"negative_divisor_rounds_down", data)
            self.assertFalse((workspace.root / "test_acceptance.py").exists())
            accept_events.append(workspace.root)
            return {"status":"FAIL", "tests_run":1}

        report = run_comparison(self.path, self.factory, lambda patch: True,
                                visible_runner=self.failed_visible, acceptance_runner=acceptance)
        self.assertEqual(report["status"], "complete")
        self.assertTrue(report["acceptance_evaluated_after_both_runs"])
        self.assertEqual(len(accept_events), 2)
        self.assertEqual([r["visible_result"] for r in report["rows"]], ["FAIL", "FAIL"])
        self.assertEqual([r["acceptance_result"] for r in report["rows"]], ["FAIL", "FAIL"])
        self.assertEqual([r["model_calls"] for r in report["rows"]], [2,2])
        payloads = [json.loads(c.args[0].data) for c in send.call_args_list]
        self.assertEqual(payloads[0]["messages"], payloads[2]["messages"])
        self.assertEqual(payloads[0]["tools"], payloads[2]["tools"])
        for payload in payloads:
            self.assertNotIn("negative_divisor_rounds_down", json.dumps(payload))
        for row in report["rows"]:
            self.assertEqual(row["edits_applied"], 0)
            self.assertAlmostEqual(row["reported_cost_usd"], .0002)
        with self.assertRaisesRegex(ThorError, "already started"):
            run_comparison(self.path, self.factory, lambda patch: True)
        self.assertEqual(send.call_count, 4)

    @patch("harness.openrouter.urlopen")
    def test_unavailable_model_does_not_switch_or_hide_missing_usage(self, send):
        send.side_effect = [HTTPError(ENDPOINT,429,"limit",{},BytesIO(b'{"error":{"message":"Provider returned error"}}')),
                            response(content="Unavailable to implement")]
        report = run_comparison(self.path, self.factory, lambda patch: True,
                                visible_runner=self.failed_visible,
                                acceptance_runner=lambda *args: {"status":"FAIL"})
        self.assertEqual(len(report["rows"]), 2)
        first = report["rows"][0]
        self.assertIn("429", first["error"])
        self.assertIsNone(first["reported_cost_usd"])
        self.assertEqual(first["model_calls"], 1)
        self.assertEqual([json.loads(c.args[0].data)["model"] for c in send.call_args_list], self.models)

    @patch("harness.openrouter.urlopen")
    def test_interrupt_does_not_start_second_or_reveal_holdout(self, send):
        send.side_effect = KeyboardInterrupt()
        acceptance = Mock()
        report = run_comparison(self.path, self.factory, lambda patch: True,
                                visible_runner=self.failed_visible, acceptance_runner=acceptance)
        self.assertEqual(send.call_count, 1)
        self.assertFalse(report["acceptance_evaluated_after_both_runs"])
        self.assertEqual(report["rows"][0]["acceptance_result"], "NOT RUN")
        acceptance.assert_not_called()

    def test_changed_workspace_request_holdout_or_harness_rejected_before_client(self):
        client = Mock()
        target = self.output / "model-a" / "workspace" / "operations.py"
        original = target.read_bytes()
        target.write_bytes(original + b"\n#changed\n")
        with self.assertRaisesRegex(ThorError, "clean baseline"):
            run_comparison(self.path, client, lambda patch: True)
        client.assert_not_called()
        target.write_bytes(original)
        request = self.output / "request.txt"
        original = request.read_bytes()
        request.write_bytes(b"different request")
        with self.assertRaisesRegex(ThorError, "Request or held-out"):
            run_comparison(self.path, client, lambda patch: True)
        request.write_bytes(original)
        with patch("harness.model_comparison.harness_hashes", return_value={}):
            with self.assertRaisesRegex(ThorError, "Harness changed"):
                run_comparison(self.path, client, lambda patch: True)
        client.assert_not_called()

    def test_model_selection_rejects_same_family_and_router(self):
        for models in (["qwen/a","qwen/b"], ["qwen/a","openrouter/auto"], ["bad","mistralai/b"]):
            with self.subTest(models=models), self.assertRaises(ThorError):
                validate_models(models)

    def test_acceptance_is_staged_separately_with_same_runner(self):
        workspace = Workspace(str(self.output / "model-a" / "workspace"))
        original = {p.name:p.read_bytes() for p in workspace.root.iterdir()}
        seen = []
        def run(suite):
            seen.append(suite.workspace.root)
            self.assertNotEqual(suite.workspace.root, workspace.root)
            self.assertEqual(set(suite.snapshot), {"test_acceptance.py"})
            self.assertEqual(suite.timeout, 17)
            self.assertFalse((suite.workspace.root / "test_app.py").exists())
            return {"status":"FAIL", "tests_run":1}
        with patch("harness.unit_tests.TestSuite.run", run):
            result = acceptance_test(workspace, (self.output / "holdout/test_acceptance.py").read_bytes(), 17)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(original, {p.name:p.read_bytes() for p in workspace.root.iterdir()})
        self.assertFalse(seen[0].exists())


class InspectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def trace(self, failed=False):
        t = TraceRecorder()
        with t.span("thor.agent") as root:
            root.set("thor.model_calls", 2)
            root.set("thor.model_call_limit", 2)
            root.set("thor.edits_applied", 0)
            root.set("thor.verification", "FAIL")
            root.set("thor.stop_reason", "model-call limit reached")
            for i in range(2):
                with t.span("openrouter.chat", root.id) as model:
                    model.set("gen_ai.request.model", "qwen/test")
                    if i == 0 or not failed:
                        model.set("thor.reported_cost_usd", .001)
                        model.set("gen_ai.usage.completion_tokens", 10)
                    else:
                        model.error("HTTP 429; Bearer hidden-value sk-or-v1-fake-value")
        return t.save(self.root)

    def test_complete_usage_and_offline_cli(self):
        path = self.trace()
        result = inspect_trace(path)
        self.assertEqual(result["reported_cost_usd"], .002)
        self.assertEqual(result["output_tokens"], 20)
        with patch("harness.cli.load_local_env") as load, patch("harness.openrouter.urlopen") as network, redirect_stdout(StringIO()):
            self.assertEqual(main(["inspect-run", str(path)]), 0)
        load.assert_not_called()
        network.assert_not_called()

    def test_missing_usage_is_unavailable_with_explicit_partial_subtotal(self):
        result = inspect_trace(self.trace(failed=True))
        self.assertIsNone(result["reported_cost_usd"])
        self.assertIsNone(result["output_tokens"])
        self.assertEqual(result["reported_partial_cost_usd"], .001)
        self.assertEqual(result["missing_usage_calls"], 1)
        text = StringIO()
        with redirect_stdout(text):
            print_inspection(result)
        self.assertIn("subtotal only", text.getvalue())
        self.assertIn("rate limiting", text.getvalue())
        self.assertNotIn("hidden-value", text.getvalue())
        self.assertNotIn("sk-or-v1-fake-value", text.getvalue())

    def test_invalid_trace_is_actionable_and_no_history_dump(self):
        path = self.root / "invalid.json"
        path.write_text("not json")
        with self.assertRaisesRegex(ThorError, "valid saved"):
            inspect_trace(path)
