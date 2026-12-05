"""Native tool protocol, workspace protection, and redacted trace checks."""

from contextlib import redirect_stderr, redirect_stdout
import difflib
import hashlib
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from harness.agent import ToolAgent
from harness.cli import main
from harness.errors import ThorError
from harness.openrouter import ENDPOINT, OpenRouterClient
from harness.tools import ToolDispatcher
from harness.tracing import RESPAN_ENDPOINT, TraceRecorder
from harness.workspace import Workspace

BEFORE = "print(1)\n"
AFTER = "print(2)\n"
PATCH = "".join(difflib.unified_diff(BEFORE.splitlines(True), AFTER.splitlines(True), fromfile="a/app.py", tofile="b/app.py"))
SHA = hashlib.sha256(BEFORE.encode()).hexdigest()
PREPARATION_TEST = b'''import contextlib
import io
import runpy
import unittest
class OutputTest(unittest.TestCase):
    def test_output(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            runpy.run_path("/workspace/app.py")
        self.assertEqual(output.getvalue(), "2\\n")
'''


def call(name, args, identifier):
    return {"id": identifier, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def preparation_calls(path="app.py", query="print", baseline_id="baseline"):
    """One model turn of genuine prerequisite tool calls for protocol fixtures."""
    return [call("list_files", {}, "inventory"), call("search_text", {"query": query}, "search"),
            call("read_file", {"path": path}, "r"), call("read_file", {"path": "test_app.py"}, "test-read"),
            call("run_tests", {}, baseline_id)]


def response(calls=None, content=None, **message_fields):
    message = {"role": "assistant", "content": content, **message_fields}
    if calls is not None:
        message["tool_calls"] = calls
    return BytesIO(json.dumps({"model": "test/model", "choices": [{"finish_reason": "tool_calls" if calls else "stop", "message": message}], "usage": {"completion_tokens": 10, "cost": 0.0001}}).encode())


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.workspace = Workspace(self.folder.name)
        self.workspace.path.write_bytes(BEFORE.encode())
        self.approve = Mock(return_value=True)
        self.tools = ToolDispatcher(self.workspace, self.approve, ("configured-secret",))

    def execute(self, name, **args):
        return self.tools.execute(name, json.dumps(args))

    def test_read_returns_content_and_exact_version(self):
        result = self.execute("read_file", path="app.py")
        self.assertTrue(result["ok"])
        self.assertEqual(result["content"], BEFORE)
        self.assertEqual(result["sha256"], SHA)

    def test_unsafe_paths_and_non_python_files_are_rejected(self):
        for path in ("../.env", ".env", "sub/app.py", "C:\\outside.py", "secret.txt"):
            with self.subTest(path=path):
                result = self.execute("read_file", path=path)
                self.assertFalse(result["ok"])
                self.assertNotIn("content", result)

    def test_unknown_tool_and_invalid_schema_do_not_modify_source(self):
        for name, arguments in (("shell", '{}'), ("read_file", '[]'), ("read_file", '{'),
                                ("read_file", '{"path":1}'), ("read_file", '{"path":"app.py","extra":1}'),
                                ("read_file", '{"path":"app.py","path":"app.py"}')):
            self.assertFalse(self.tools.execute(name, arguments)["ok"])
        self.assertEqual(self.workspace.read(), BEFORE.encode())

    def test_file_must_be_read_before_a_patch_can_be_applied(self):
        result = self.execute("apply_diff", path="app.py", diff=PATCH, base_sha256=SHA)
        self.assertFalse(result["ok"])
        self.approve.assert_not_called()

    def test_valid_tool_patch_uses_snapshot_and_requires_reread_afterward(self):
        self.execute("read_file", path="app.py")
        result = self.execute("apply_diff", path="app.py", diff=PATCH, base_sha256=SHA)
        self.assertTrue(result["ok"])
        self.assertFalse(result["behavior_verified"])
        self.assertEqual(self.workspace.read(), AFTER.encode())
        self.assertFalse(self.execute("apply_diff", path="app.py", diff=PATCH, base_sha256=SHA)["ok"])

    def test_wrong_hash_is_rejected_before_preview(self):
        self.execute("read_file", path="app.py")
        result = self.execute("apply_diff", path="app.py", diff=PATCH, base_sha256="0" * 64)
        self.assertFalse(result["ok"])
        self.approve.assert_not_called()

    def test_external_edit_is_preserved(self):
        self.execute("read_file", path="app.py")
        self.workspace.path.write_bytes(b"print('external')\n")
        result = self.execute("apply_diff", path="app.py", diff=PATCH, base_sha256=SHA)
        self.assertFalse(result["ok"])
        self.assertEqual(self.workspace.read(), b"print('external')\n")

    def test_declined_patch_is_returned_as_a_tool_error(self):
        self.execute("read_file", path="app.py")
        self.approve.return_value = False
        result = self.execute("apply_diff", path="app.py", diff=PATCH, base_sha256=SHA)
        self.assertTrue(result["declined"])
        self.assertFalse(result["ok"])
        self.assertEqual(self.workspace.read(), BEFORE.encode())

    def test_configured_credentials_cannot_be_read_or_written(self):
        self.workspace.path.write_bytes(b"print('configured-secret')\n")
        result = self.execute("read_file", path="app.py")
        self.assertFalse(result["ok"])
        self.assertNotIn("configured-secret", str(result))
        self.workspace.path.write_bytes(BEFORE.encode())
        self.execute("read_file", path="app.py")
        result = self.execute("apply_diff", path="app.py", diff=PATCH + "configured-secret", base_sha256=SHA)
        self.assertFalse(result["ok"])
        self.approve.assert_not_called()


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.workspace = Workspace(self.folder.name)
        self.workspace.path.write_bytes(BEFORE.encode())
        Path(self.folder.name, "test_app.py").write_bytes(PREPARATION_TEST)
        self.trace = TraceRecorder(("test-key", "respan-fixture"))

    def agent(self, max_calls=5, approve=lambda candidate: True):
        return ToolAgent(self.workspace, OpenRouterClient("test-key", "test/model"), approve, self.trace, max_calls)

    @patch("harness.openrouter.urlopen")
    def test_native_read_and_matching_id_returned_to_model(self, send):
        send.side_effect = [response([call("read_file", {"path": "app.py"}, "read-1")]), response(content="The program prints 1.")]
        result = self.agent().run("Read app.py and describe it.")
        self.assertEqual(result.stop_reason, "model finished")
        self.assertEqual((result.model_calls, result.tool_calls, result.edits_applied), (2, 1, 0))
        first, second = [json.loads(item.args[0].data) for item in send.call_args_list]
        self.assertEqual(first["tools"], second["tools"])
        self.assertEqual(first["tool_choice"], "auto")
        tool_result = second["messages"][-1]
        self.assertEqual(tool_result["role"], "tool")
        self.assertEqual(tool_result["tool_call_id"], "read-1")
        self.assertEqual(json.loads(tool_result["content"])["sha256"], SHA)
        self.assertEqual(second["messages"][-2]["tool_calls"][0]["id"], "read-1")
        self.assertEqual(send.call_args.args[0].full_url, ENDPOINT)

    @patch("harness.openrouter.urlopen")
    @patch("harness.unit_tests.run_isolated")
    def test_read_patch_and_final_answer_are_three_bounded_calls(self, run, send):
        from test_milestone4 import execution
        run.side_effect = [execution(passed=0, failed=1), ThorError("Docker unavailable after baseline")]
        send.side_effect = [response(preparation_calls()),
                            response([call("apply_diff", {"path": "app.py", "diff": PATCH, "base_sha256": SHA}, "p")]),
                            response(content="Updated the program.")]
        result = self.agent(max_calls=3).run("Print 2.")
        self.assertEqual((result.model_calls, result.edits_applied), (3, 1))
        self.assertEqual(self.workspace.read(), AFTER.encode())
        self.assertEqual(result.stop_reason, "edit unverified")
        self.assertEqual(result.verification, "UNVERIFIED")

    @patch("harness.openrouter.urlopen")
    @patch("harness.unit_tests.run_isolated")
    def test_tool_failure_is_sent_back_and_can_be_repaired(self, run, send):
        from test_milestone4 import execution
        run.side_effect = [execution(passed=0, failed=1), execution()]
        send.side_effect = [response(preparation_calls()),
                            response([call("apply_diff", {"path": "app.py", "diff": "bad patch", "base_sha256": SHA}, "bad")]),
                            response([call("apply_diff", {"path": "app.py", "diff": PATCH, "base_sha256": SHA}, "good")]),
                            response(content="Updated.")]
        result = self.agent(max_calls=4).run("Print 2.")
        third = json.loads(send.call_args_list[2].args[0].data)
        self.assertFalse(json.loads(third["messages"][-1]["content"])["ok"])
        self.assertEqual(third["messages"][-1]["tool_call_id"], "bad")
        self.assertEqual(result.edits_applied, 1)
        self.assertEqual(self.workspace.read(), AFTER.encode())

    @patch("harness.openrouter.urlopen")
    def test_one_call_limit_does_not_make_an_extra_request(self, send):
        send.return_value = response([call("read_file", {"path": "app.py"}, "r")])
        result = self.agent(max_calls=1).run("Read the file.")
        self.assertEqual(result.stop_reason, "model-call limit reached")
        self.assertEqual((result.model_calls, result.tool_calls), (1, 1))
        self.assertEqual(send.call_count, 1)

    @patch("harness.openrouter.urlopen")
    def test_duplicate_ids_reject_entire_response(self, send):
        send.return_value = response([call("read_file", {"path": "app.py"}, "same"), call("read_file", {"path": "app.py"}, "same")])
        result = self.agent().run("Read the file.")
        self.assertEqual(result.tool_calls, 0)
        self.assertEqual(result.stop_reason, "model request or protocol failed")

    @patch("harness.openrouter.urlopen")
    def test_id_reuse_across_turns_never_reexecutes_a_tool(self, send):
        send.side_effect = [response([call("read_file", {"path": "app.py"}, "same")]), response([call("apply_diff", {"path": "app.py", "diff": PATCH, "base_sha256": SHA}, "same")])]
        result = self.agent().run("Print 2.")
        self.assertEqual(result.tool_calls, 1)
        self.assertEqual(self.workspace.read(), BEFORE.encode())

    @patch("harness.openrouter.urlopen")
    @patch("harness.unit_tests.run_isolated")
    def test_decline_stops_without_another_model_request(self, run, send):
        from test_milestone4 import execution
        run.return_value = execution(passed=0, failed=1)
        send.side_effect = [response(preparation_calls()), response([call("apply_diff", {"path": "app.py", "diff": PATCH, "base_sha256": SHA}, "p")])]
        result = self.agent(approve=lambda candidate: False).run("Print 2.")
        self.assertEqual(result.stop_reason, "user declined patch")
        self.assertEqual(send.call_count, 2)
        self.assertEqual(self.workspace.read(), BEFORE.encode())

    @patch("harness.openrouter.urlopen")
    def test_failed_model_request_counts_once_and_is_traced(self, send):
        send.side_effect = HTTPError(ENDPOINT, 429, "Limit", {}, BytesIO(b'{"error":{"message":"Provider returned error"}}'))
        result = self.agent().run("Read the file.")
        self.assertEqual(result.model_calls, 1)
        self.assertEqual(result.tool_calls, 0)
        self.assertEqual(self.trace.spans[0].status["code"], 2)

    @patch("harness.openrouter.urlopen")
    def test_reasoning_details_survive_tool_continuation(self, send):
        details = [{"type": "reasoning.text", "text": "Inspect the source."}]
        send.side_effect = [response([call("read_file", {"path": "app.py"}, "r")], reasoning_details=details), response(content="Read it.")]
        self.agent().run("Read it.")
        second = json.loads(send.call_args.args[0].data)
        self.assertEqual(second["messages"][-2]["reasoning_details"], details)


class TraceTests(unittest.TestCase):
    def fixture(self):
        trace = TraceRecorder(("test-key", "respan-fixture"))
        with trace.span("thor.agent") as root:
            root.set("traceloop.entity.input", {"Authorization": "private", "content": "test-key respan-fixture sk-or-v1-secret"})
            with trace.span("tool.read_file", root.id) as child:
                child.set("gen_ai.tool.call.id", "read-1")
        return trace

    def test_trace_has_valid_ids_parentage_and_no_credentials(self):
        payload = self.fixture().payload()
        spans = payload["resourceSpans"][0]["scopeSpans"][0]["spans"]
        self.assertRegex(spans[0]["traceId"], r"^[0-9a-f]{32}$")
        self.assertRegex(spans[0]["spanId"], r"^[0-9a-f]{16}$")
        self.assertEqual(spans[1]["parentSpanId"], spans[0]["spanId"])
        encoded = json.dumps(payload)
        for secret in ("test-key", "respan-fixture", "sk-or-v1-secret", "private"):
            self.assertNotIn(secret, encoded)

    def test_attributes_capture_a_snapshot_not_mutable_history(self):
        trace = TraceRecorder()
        history = [{"role": "user", "content": "first"}]
        with trace.span("model") as span:
            span.set("input", history)
            history.append({"role": "tool", "content": "later"})
        self.assertNotIn("later", json.dumps(trace.payload()))

    @patch("harness.tracing.urlopen", return_value=BytesIO(b'{}'))
    def test_export_uses_respan_key_and_endpoint_only(self, send):
        trace = self.fixture()
        trace.export("respan-fixture")
        request = send.call_args.args[0]
        self.assertEqual(request.full_url, RESPAN_ENDPOINT)
        self.assertEqual(request.get_header("Authorization"), "Bearer respan-fixture")
        self.assertEqual(request.get_method(), "POST")
        self.assertNotIn("test-key", request.data.decode())
        self.assertNotIn("respan-fixture", request.data.decode())

    def test_local_trace_is_redacted_and_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.fixture().save(Path(folder))
            self.assertTrue(path.is_file())
            self.assertNotIn("respan-fixture", path.read_text())

    @patch("harness.tracing.urlopen")
    def test_export_failure_does_not_echo_server_body(self, send):
        send.side_effect = HTTPError(RESPAN_ENDPOINT, 401, "Unauthorized", {}, BytesIO(b"respan-fixture private"))
        with self.assertRaises(ThorError) as error:
            self.fixture().export("respan-fixture")
        self.assertIn("HTTP 401", str(error.exception))
        self.assertNotIn("respan-fixture", str(error.exception))

    @patch("harness.tracing.urlopen", return_value=BytesIO(b'{"partialSuccess":{"rejectedSpans":"1"}}'))
    def test_partial_export_is_not_reported_as_complete(self, send):
        with self.assertRaises(ThorError):
            self.fixture().export("respan-fixture")


class AgentCliTests(unittest.TestCase):
    @patch("harness.cli.load_local_env")
    @patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key", "RESPAN_API_KEY": "respan-fixture"})
    @patch("harness.openrouter.urlopen")
    @patch("harness.tracing.urlopen", return_value=BytesIO(b'{}'))
    def test_cli_reports_stop_counts_and_trace_without_keys(self, export, send, load):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "app.py").write_bytes(BEFORE.encode())
            send.side_effect = [response([call("read_file", {"path": "app.py"}, "r")]), response(content="It prints 1.")]
            output = StringIO()
            with redirect_stdout(output), redirect_stderr(output):
                status = main(["agent", "--workspace", folder, "--model", "test/model", "--request", "Read it", "--max-calls", "2", "--trace-dir", str(Path(folder, "traces"))])
            self.assertEqual(status, 0, output.getvalue())
            self.assertIn("Model calls: 2/2", output.getvalue())
            self.assertIn("stopped: model finished", output.getvalue())
            self.assertIn("trace export accepted", output.getvalue())
            self.assertNotIn("test-key", output.getvalue())
            self.assertNotIn("respan-fixture", output.getvalue())
            self.assertEqual(len(list(Path(folder, "traces").glob("*.json"))), 1)


if __name__ == "__main__":
    unittest.main()
