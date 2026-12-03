"""Offline harness checks. No real model calls or generated-code execution."""

from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from harness.cli import main
from harness.errors import ThorError
from harness.openrouter import Completion, ENDPOINT, KEY_ENDPOINT, MODELS_ENDPOINT, OpenRouterClient
from harness.runner import run_program
from harness.session import Session
from harness.workspace import Workspace


def response(code="print('hello')\n", **overrides):
    payload = {
        "model": "test/model",
        "choices": [{"finish_reason": "stop", "message": {"content": code}}],
        "usage": {"completion_tokens": 12, "cost": 0.001},
    }
    payload.update(overrides)
    return BytesIO(json.dumps(payload).encode())


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.workspace = Workspace(self.folder.name)

    def test_create_then_replace_complete_file(self):
        self.workspace.replace("print('first')\n", expected=None)
        before = self.workspace.read()
        self.workspace.replace("print('second')\n", expected=before)
        self.assertEqual(self.workspace.read(), b"print('second')\n")
        self.assertEqual([p.name for p in Path(self.folder.name).iterdir()], ["app.py"])

    def test_invalid_source_preserves_existing_bytes(self):
        before = b"print('keep')\r\n"
        self.workspace.path.write_bytes(before)
        for invalid in ("def broken(:", "", "text\x00"):
            with self.subTest(invalid=invalid), self.assertRaises(ThorError):
                self.workspace.replace(invalid, expected=before)
            self.assertEqual(self.workspace.path.read_bytes(), before)

    def test_external_edit_during_generation_is_preserved(self):
        self.workspace.path.write_bytes(b"print('external edit')\n")
        with self.assertRaisesRegex(ThorError, "changed during"):
            self.workspace.replace("print('model edit')\n", expected=None)
        self.assertEqual(self.workspace.read(), b"print('external edit')\n")

    def test_paths_cannot_escape_or_target_secret_files(self):
        for filename in ("../outside.py", "sub/app.py", "sub\\app.py", "C:app.py", ".env", ".secret.py", "app.txt"):
            with self.subTest(filename=filename), self.assertRaises(ThorError):
                Workspace(self.folder.name, filename)

    def test_workspace_cannot_include_harness_source(self):
        with self.assertRaisesRegex(ThorError, "separate"):
            Workspace(str(Path(__file__).resolve().parents[1]))

    def test_hardlinked_file_is_not_read(self):
        target = Path(self.folder.name, "other.py")
        target.write_text("print('outside')", encoding="utf-8")
        try:
            os.link(target, self.workspace.path)
        except OSError:
            self.skipTest("Hard links unavailable on this filesystem")
        with self.assertRaisesRegex(ThorError, "hard links"):
            self.workspace.read()

    def test_failed_atomic_replace_preserves_source_and_removes_temp(self):
        self.workspace.path.write_bytes(b"print('keep')\n")
        before = self.workspace.read()
        with patch("harness.workspace.os.replace", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                self.workspace.replace("print('new')\n", expected=before)
        self.assertEqual(self.workspace.read(), before)
        self.assertEqual([p.name for p in Path(self.folder.name).iterdir()], ["app.py"])


class OpenRouterTests(unittest.TestCase):
    def setUp(self):
        self.client = OpenRouterClient("test-key", "test/model")

    @patch("harness.openrouter.urlopen")
    def test_direct_api_contract_and_usage(self, send):
        send.return_value = response()
        messages = [{"role": "user", "content": "Write a program"}]
        result = self.client.complete(messages)
        request = send.call_args.args[0]
        self.assertEqual(request.full_url, ENDPOINT)
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
        payload = json.loads(request.data)
        self.assertEqual(payload["messages"], messages)
        self.assertEqual(payload["model"], "test/model")
        self.assertEqual(payload["max_tokens"], 4096)
        self.assertEqual(result.output_tokens, 12)
        self.assertEqual(result.cost, 0.001)

    @patch("harness.openrouter.urlopen")
    def test_fenced_python_and_unavailable_metrics(self, send):
        send.return_value = response("```python\nprint(42)\n```", usage=None)
        result = self.client.complete([])
        self.assertEqual(result.code, "print(42)\n")
        self.assertIsNone(result.output_tokens)
        self.assertIsNone(result.cost)

    @patch("harness.openrouter.urlopen")
    def test_truncated_reply_is_rejected(self, send):
        send.return_value = response(choices=[{"finish_reason": "length", "message": {"content": "print(42)"}}])
        with self.assertRaisesRegex(ThorError, "complete file"):
            self.client.complete([])

    @patch("harness.openrouter.urlopen")
    def test_malformed_or_error_responses_are_rejected(self, send):
        for payload in (b"not json", b"{}", b"[]", b'{"error":{"message":"private"}}'):
            with self.subTest(payload=payload):
                send.return_value = BytesIO(payload)
                with self.assertRaises(ThorError):
                    self.client.complete([])

    @patch("harness.openrouter.urlopen")
    def test_http_error_does_not_expose_provider_body_or_retry(self, send):
        send.side_effect = HTTPError(ENDPOINT, 401, "private", {}, BytesIO(b"secret-from-provider"))
        with self.assertRaises(ThorError) as error:
            self.client.complete([])
        self.assertNotIn("secret-from-provider", str(error.exception))
        self.assertIn("Authentication failed", str(error.exception))
        self.assertEqual(send.call_count, 1)

    @patch("harness.openrouter.urlopen")
    def test_timeout_and_network_errors_are_actionable(self, send):
        for failure in (TimeoutError(), URLError("private connection details")):
            with self.subTest(failure=type(failure)):
                send.side_effect = failure
                with self.assertRaises(ThorError) as error:
                    self.client.complete([])
                self.assertNotIn("private connection details", str(error.exception))

    def test_missing_or_invalid_key_is_not_echoed(self):
        for key in ("", "secret\ninvalid", "secret\u200binvalid"):
            with self.subTest(key=bool(key)), self.assertRaises(ThorError) as error:
                OpenRouterClient(key, "test/model")
            if key:
                self.assertNotIn(key, str(error.exception))

    def test_request_entered_as_model_is_rejected_locally(self):
        with self.assertRaisesRegex(ThorError, "Enter your coding request at thor>"):
            OpenRouterClient("test-key", "1+22")

    @patch("harness.openrouter.urlopen")
    def test_http_400_identifies_invalid_model_without_echoing_private_text(self, send):
        body = {"error": {"message": "bad-id is not a valid model ID; private request", "metadata": {"raw": "private provider payload"}}}
        send.side_effect = HTTPError(ENDPOINT, 400, "Bad Request", {}, BytesIO(json.dumps(body).encode()))
        with self.assertRaises(ThorError) as error:
            self.client.complete([])
        self.assertIn("Unknown model ID", str(error.exception))
        self.assertNotIn("private", str(error.exception))
        self.assertEqual(send.call_count, 1)

    @patch("harness.openrouter.urlopen")
    def test_http_400_classifies_supported_error_shapes(self, send):
        cases = [
            ({"message": "No endpoints found matching your settings"}, "No provider is available"),
            ({"message": "max_tokens exceeds the allowed maximum"}, "output-token setting"),
            ({"message": "Unsupported parameter temperature"}, "does not support"),
            ({"message": "private", "metadata": {"error_type": "invalid_prompt"}}, "message format"),
            ({"message": "private", "metadata": {"error_type": "context_length_exceeded"}}, "context limit"),
            ({"message": "Provider returned error"}, "Server message: Provider returned error"),
        ]
        for details, expected in cases:
            with self.subTest(expected=expected):
                send.side_effect = HTTPError(ENDPOINT, 400, "Bad Request", {}, BytesIO(json.dumps({"error": details}).encode()))
                with self.assertRaises(ThorError) as error:
                    self.client.complete([])
                self.assertIn(expected, str(error.exception))
                self.assertNotIn("private", str(error.exception))

    @patch("harness.openrouter.urlopen")
    def test_unknown_error_redacts_credentials_and_discards_metadata(self, send):
        body = {"error": {"message": "Rejected test-key and sk-or-v1-example and Bearer another-secret\nCheck settings", "metadata": {"raw": "private provider payload"}}}
        send.side_effect = HTTPError(ENDPOINT, 400, "Bad Request", {}, BytesIO(json.dumps(body).encode()))
        with self.assertRaises(ThorError) as error:
            self.client.complete([])
        message = str(error.exception)
        self.assertIn("Server message:", message)
        self.assertIn("[REDACTED]", message)
        for secret in ("test-key", "sk-or-v1-example", "another-secret", "private provider payload", "\n"):
            self.assertNotIn(secret, message)

    @patch("harness.openrouter.urlopen")
    def test_non_json_http_errors_are_identified_without_showing_body(self, send):
        cases = [
            (b"<html>Bad Request secret-from-provider</html>", "expected JSON error format"),
            (b"<html>cloudflare secret-from-provider</html>", "Cloudflare response"),
            (b"proxy error secret-from-provider", "mentioning a proxy"),
            (b"Request header or cookie too large secret-from-provider", "oversized headers"),
            (b"", "empty error body"),
        ]
        for body, expected in cases:
            with self.subTest(expected=expected):
                send.side_effect = HTTPError(KEY_ENDPOINT, 400, "Bad Request", {}, BytesIO(body))
                with self.assertRaises(ThorError) as error:
                    self.client.check_key()
                self.assertIn(expected, str(error.exception))
                self.assertNotIn("secret-from-provider", str(error.exception))
                self.assertNotIn("model ID", str(error.exception))

    @patch("harness.openrouter.urlopen")
    def test_rate_limit_shows_retry_delay_without_retrying_or_switching_model(self, send):
        send.side_effect = HTTPError(ENDPOINT, 429, "Too Many Requests", {"Retry-After": "30"}, BytesIO(b'{"error":{"message":"Provider returned error"}}'))
        with self.assertRaises(ThorError) as error:
            self.client.complete([])
        self.assertIn("wait at least 30 seconds", str(error.exception))
        self.assertIn("No automatic retry", str(error.exception))
        self.assertEqual(send.call_count, 1)
        self.assertEqual(json.loads(send.call_args.args[0].data)["model"], "test/model")

    @patch("harness.openrouter.urlopen")
    def test_rate_limit_does_not_echo_invalid_retry_header(self, send):
        send.side_effect = HTTPError(ENDPOINT, 429, "Too Many Requests", {"Retry-After": "private header"}, BytesIO(b'{"error":{"message":"Rate limit exceeded"}}'))
        with self.assertRaises(ThorError) as error:
            self.client.complete([])
        self.assertNotIn("private header", str(error.exception))
        self.assertEqual(send.call_count, 1)


class DoctorTests(unittest.TestCase):
    def setUp(self):
        loader = patch("harness.cli.load_local_env")
        loader.start()
        self.addCleanup(loader.stop)

    @patch.dict(os.environ, {"OPENROUTER_API_KEY": ""})
    @patch("harness.openrouter.urlopen")
    def test_missing_key_is_reported_without_a_network_call(self, send):
        output, error = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(error):
            status = main(["doctor"])
        self.assertEqual(status, 1)
        self.assertIn("missing in this terminal", error.getvalue())
        send.assert_not_called()

    @patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"})
    @patch("harness.openrouter.urlopen")
    def test_accepted_key_uses_metadata_get_without_exposing_key_or_label(self, send):
        send.return_value = BytesIO(json.dumps({"data": {"label": "private key label", "limit_remaining": 9.99, "usage": 0.01}}).encode())
        output = StringIO()
        with redirect_stdout(output):
            status = main(["doctor"])
        self.assertEqual(status, 0)
        request = send.call_args.args[0]
        self.assertEqual(request.full_url, KEY_ENDPOINT)
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(request.data)
        self.assertIn("Authentication: accepted", output.getvalue())
        self.assertIn("$9.9900", output.getvalue())
        self.assertNotIn("test-key", output.getvalue())
        self.assertNotIn("private key label", output.getvalue())
        self.assertEqual(send.call_count, 1)

    @patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"})
    @patch("harness.openrouter.urlopen")
    def test_rejected_key_does_not_claim_success(self, send):
        send.side_effect = HTTPError(KEY_ENDPOINT, 401, "Unauthorized", {}, BytesIO(b'{"error":{"message":"Invalid API key"}}'))
        output, error = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(error):
            status = main(["doctor"])
        self.assertEqual(status, 1)
        self.assertIn("HTTP 401", error.getvalue())
        self.assertNotIn("Authentication: accepted", output.getvalue())

    @patch("harness.openrouter.urlopen")
    def test_malformed_key_metadata_is_not_accepted(self, send):
        send.return_value = BytesIO(b'{"data":null}')
        client = OpenRouterClient("test-key", "test/model")
        with self.assertRaisesRegex(ThorError, "invalid key-check data"):
            client.check_key()

    @patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-v1-" + "a" * 64})
    @patch("harness.cli.getproxies", return_value={"https": "https://private-proxy-address"})
    @patch("harness.openrouter.urlopen")
    def test_network_check_omits_credentials_and_hides_proxy_address(self, send, proxies):
        send.side_effect = [BytesIO(b'{"data":[]}'), BytesIO(b'{"data":{"limit_remaining":9.99}}')]
        output = StringIO()
        with redirect_stdout(output):
            status = main(["doctor", "--network"])
        self.assertEqual(status, 0)
        public, authenticated = [call.args[0] for call in send.call_args_list]
        self.assertEqual(public.full_url, MODELS_ENDPOINT)
        self.assertIsNone(public.get_header("Authorization"))
        self.assertEqual(authenticated.full_url, KEY_ENDPOINT)
        self.assertIn("matches OpenRouter API keys", output.getvalue())
        self.assertIn("Public API: reachable", output.getvalue())
        self.assertNotIn("private-proxy-address", output.getvalue())
        self.assertNotIn("a" * 64, output.getvalue())

    @patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"})
    @patch("harness.cli.getproxies", return_value={})
    @patch("harness.openrouter.urlopen")
    def test_failed_public_check_does_not_send_key(self, send, proxies):
        send.side_effect = HTTPError(MODELS_ENDPOINT, 400, "Bad Request", {}, BytesIO(b"Bad Request"))
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            status = main(["doctor", "--network"])
        self.assertEqual(status, 1)
        self.assertEqual(send.call_count, 1)
        self.assertIsNone(send.call_args.args[0].get_header("Authorization"))


class SessionAndCliTests(unittest.TestCase):
    def setUp(self):
        loader = patch("harness.cli.load_local_env")
        loader.start()
        self.addCleanup(loader.stop)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.workspace = Workspace(self.folder.name)

    @patch("harness.openrouter.urlopen")
    def test_first_generation_and_followup_send_current_file(self, send):
        send.side_effect = [response("print(60)"), response("print(20)")]
        session = Session(self.workspace, OpenRouterClient("test-key", "test/model"), max_calls=2)
        session.change("Print the total")
        session.change("Print the average instead")
        second = json.loads(json.loads(send.call_args.args[0].data)["messages"][1]["content"])
        self.assertEqual(second["current_source"], "print(60)\n")
        self.assertEqual(second["previous_requests"], ["Print the total"])
        self.assertEqual(self.workspace.read(), b"print(20)\n")
        self.assertEqual(session.calls, 2)
        with self.assertRaisesRegex(ThorError, "limit"):
            session.change("One more request")
        self.assertEqual(send.call_count, 2)

    def test_failed_api_call_counts_toward_limit_and_keeps_source(self):
        self.workspace.path.write_bytes(b"print('keep')\n")
        client = Mock()
        client.complete.side_effect = ThorError("API unavailable")
        session = Session(self.workspace, client, max_calls=1)
        with self.assertRaises(ThorError):
            session.change("Change it")
        self.assertEqual(session.calls, 1)
        self.assertEqual(self.workspace.read(), b"print('keep')\n")
        self.assertEqual(session.requests, [])

    @patch("harness.openrouter.urlopen")
    def test_rate_limit_preserves_source_and_consumes_one_call(self, send):
        before = b"print('keep')\n"
        self.workspace.path.write_bytes(before)
        send.side_effect = HTTPError(ENDPOINT, 429, "Too Many Requests", {}, BytesIO(b'{"error":{"message":"Provider returned error"}}'))
        session = Session(self.workspace, OpenRouterClient("test-key", "test/model"), max_calls=3)
        with self.assertRaises(ThorError):
            session.change("Calculate 22+11")
        self.assertEqual(session.calls, 1)
        self.assertEqual(self.workspace.read(), before)
        self.assertEqual(send.call_count, 1)

    @patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"})
    @patch("harness.openrouter.urlopen")
    def test_cli_generates_and_reports_single_request(self, send):
        send.return_value = response()
        output = StringIO()
        with redirect_stdout(output):
            status = main(["chat", "--workspace", self.folder.name, "--model", "test/model", "--request", "Say hello"])
        self.assertEqual(status, 0)
        self.assertTrue(self.workspace.path.exists())
        self.assertIn("behavior unverified", output.getvalue())
        self.assertIn("Model calls: 1/5; stopped: single request completed", output.getvalue())
        self.assertNotIn("test-key", output.getvalue())

    @patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"})
    @patch("builtins.input", return_value="Say hello")
    @patch("harness.openrouter.urlopen")
    def test_interactive_call_limit_is_visible(self, send, prompt):
        send.return_value = response()
        output = StringIO()
        with redirect_stdout(output):
            status = main(["chat", "--workspace", self.folder.name, "--model", "test/model", "--max-calls", "1"])
        self.assertEqual(status, 0)
        self.assertIn("Model calls: 1/1; stopped: model-call limit reached", output.getvalue())
        self.assertEqual(prompt.call_count, 1)

    @patch.dict(os.environ, {"OPENROUTER_API_KEY": ""})
    @patch("harness.openrouter.urlopen")
    def test_missing_key_fails_before_network(self, send):
        error = StringIO()
        with redirect_stdout(StringIO()), redirect_stderr(error):
            status = main(["chat", "--workspace", self.folder.name, "--model", "test/model", "--request", "Hello"])
        self.assertEqual(status, 1)
        self.assertIn("OPENROUTER_API_KEY", error.getvalue())
        send.assert_not_called()


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.workspace = Workspace(self.folder.name)
        self.workspace.replace("print(60)\n", expected=None)
        Path(self.folder.name, ".env").write_text("PRIVATE=not-for-container", encoding="utf-8")

    @patch("harness.runner.shutil.which", return_value="docker")
    @patch("harness.runner.subprocess.run")
    def test_runner_stages_only_selected_file_and_disables_network(self, execute, which):
        def fake_execute(command, **kwargs):
            if command[1] == "run":
                self.assertIn("--network=none", command)
                self.assertIn("--read-only", command)
                self.assertIn("--pull=never", command)
                self.assertNotIn("--env", command)
                mount = command[command.index("--mount") + 1]
                staged = Path(mount.split("source=", 1)[1].split(",target=", 1)[0])
                self.assertEqual([p.name for p in staged.iterdir()], ["app.py"])
                self.assertEqual((staged / "app.py").read_bytes(), b"print(60)\n")
                self.assertEqual(command[-3:], ["10", "20", "30"])
                kwargs["stdout"].write(b"60\n")
            return subprocess.CompletedProcess(command, 0)
        execute.side_effect = fake_execute
        result = run_program(self.workspace, ["10", "20", "30"])
        self.assertEqual(result.output, "60\n")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(execute.call_args.args[0][1:3], ["rm", "-f"])

    @patch("harness.runner.shutil.which", return_value="docker")
    @patch("harness.runner.subprocess.run")
    def test_timeout_forces_container_cleanup(self, execute, which):
        execute.side_effect = [subprocess.TimeoutExpired("docker", 1), subprocess.CompletedProcess([], 0)]
        result = run_program(self.workspace, [], timeout=1)
        self.assertTrue(result.timed_out)
        self.assertEqual(result.exit_code, 124)
        self.assertEqual(execute.call_args.args[0][1:3], ["rm", "-f"])

    @patch("harness.runner.shutil.which", return_value=None)
    def test_runner_requires_docker(self, which):
        with self.assertRaisesRegex(ThorError, "Docker is required"):
            run_program(self.workspace, [])


if __name__ == "__main__":
    unittest.main()
