"""SCRIPTED model replies, REAL Git/Docker/holdout evaluation; no API requests."""

from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from harness.model_comparison import prepare_comparison, run_comparison
from harness.openrouter import OpenRouterClient, ENDPOINT
from harness.project import Project
from test_milestone3 import call, response


class ModelComparisonSmoke(unittest.TestCase):
    @patch("harness.openrouter.urlopen")
    def test_scripted_two_file_delivery_then_heldout_pass_and_failed_model(self, send):
        with tempfile.TemporaryDirectory(prefix="thor-model-smoke-") as folder:
            root = Path(folder) / "experiment"
            models = ["qwen/scripted-fixture", "mistralai/scripted-fixture"]
            plan = prepare_comparison(root, models, "5584772", max_calls=4)
            hashes = plan["baseline_sha256"]
            ops_edit = [{"old_text":"    return left - right", "new_text":
                '    return left - right\n\n\ndef compute_quotient(left: int = LEFT_OPERAND, right: int = RIGHT_OPERAND) -> int:\n'
                '    if right == 0:\n        raise ValueError("division by zero")\n    return left // right'}]
            app_edits = [
                {"old_text":"    compute_difference,", "new_text":"    compute_difference,\n    compute_quotient,"},
                {"old_text":'    parser.add_argument("operands", metavar="N", nargs="*", type=int)',
                 "new_text":'    operation.add_argument("--divide", action="store_true")\n    parser.add_argument("operands", metavar="N", nargs="*", type=int)'},
                {"old_text":'    if args.multiply:', "new_text":'    if args.divide:\n        try:\n            result = compute_quotient(left, right)\n        except ValueError as error:\n            parser.error(str(error))\n    elif args.multiply:'},
            ]
            send.side_effect = [
                response([call("list_files", {}, "list"), call("search_text", {"query":"compute_"}, "search"),
                          call("read_file", {"path":"operations.py"}, "ops"), call("read_file", {"path":"app.py"}, "cli"),
                          call("read_file", {"path":"test_app.py"}, "existing-tests"), call("read_file", {"path":"test_division.py"}, "feature-tests"),
                          call("run_tests", {}, "baseline-tests")]),
                response([call("make_diff", {"path":"operations.py", "base_sha256":hashes["operations.py"], "edits":ops_edit}, "draft-ops"),
                          call("make_diff", {"path":"app.py", "base_sha256":hashes["app.py"], "edits":app_edits}, "draft-cli")]),
                response([call("apply_diff", {"path":"operations.py", "base_sha256":hashes["operations.py"], "proposal_id":"diff-1"}, "edit-ops"),
                          call("apply_diff", {"path":"app.py", "base_sha256":hashes["app.py"], "proposal_id":"diff-2"}, "edit-cli")]),
                response(content="Scripted fixture finished"),
                HTTPError(ENDPOINT,429,"scripted unavailable",{},BytesIO(b'{"error":{"message":"Scripted provider failure"}}')),
            ]
            report = run_comparison(root / "plan.json",
                                    lambda model, limits: OpenRouterClient("fixture-key", model, limits["max_tokens"], limits["timeout"]),
                                    lambda diff: True)
            self.assertEqual(report["status"], "complete")
            first, second = report["rows"]
            self.assertEqual((first["visible_result"], first["acceptance_result"]), ("PASS", "PASS"))
            self.assertEqual(first["visible_tests"]["tests_run"], 18)
            self.assertEqual(first["acceptance_tests"]["tests_run"], 1)
            self.assertEqual(first["changed_source_files"], ["app.py", "operations.py"])
            self.assertEqual((second["visible_result"], second["acceptance_result"]), ("FAIL", "FAIL"))
            self.assertTrue(report["acceptance_evaluated_after_both_runs"])
            self.assertIsNone(second["reported_cost_usd"])
            self.assertEqual(first["model_calls"], 4)
            self.assertEqual(second["model_calls"], 1)
            for slot in ("model-a", "model-b"):
                self.assertFalse((root / slot / "workspace/test_acceptance.py").exists())
            print("SCRIPTED comparison: model A changed two modules, visible 18/18 and holdout 1/1; unavailable model B preserved as FAIL/FAIL. Real Docker isolation; zero API calls.")
