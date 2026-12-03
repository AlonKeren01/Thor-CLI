"""Configuration tests use temporary fixture files, never the real local .env."""

from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.cli import main
from harness.config import load_local_env
from harness.errors import ThorError


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name, ".env")

    def test_missing_file_leaves_environment_unchanged(self):
        environment = {"OTHER": "keep"}
        load_local_env(self.path, environment)
        self.assertEqual(environment, {"OTHER": "keep"})

    def test_loads_only_allowed_settings_with_quotes_comments_and_bom(self):
        self.path.write_text("\ufeff# local settings\nOPENROUTER_API_KEY = 'fixture-key'\nOPENROUTER_MODEL=\"test/model\"\nOTHER=ignored\n", encoding="utf-8")
        environment = {}
        load_local_env(self.path, environment)
        self.assertEqual(environment, {"OPENROUTER_API_KEY": "fixture-key", "OPENROUTER_MODEL": "test/model"})

    def test_terminal_environment_takes_priority_even_when_empty(self):
        self.path.write_text("OPENROUTER_API_KEY=file-key\nOPENROUTER_MODEL=test/file\n", encoding="utf-8")
        environment = {"OPENROUTER_API_KEY": "terminal-key", "OPENROUTER_MODEL": ""}
        load_local_env(self.path, environment)
        self.assertEqual(environment, {"OPENROUTER_API_KEY": "terminal-key", "OPENROUTER_MODEL": ""})

    def test_values_are_literal_without_variable_or_command_expansion(self):
        self.path.write_text("OPENROUTER_API_KEY=$(command)${VARIABLE}\n", encoding="utf-8")
        environment = {}
        load_local_env(self.path, environment)
        self.assertEqual(environment["OPENROUTER_API_KEY"], "$(command)${VARIABLE}")

    def test_invalid_file_does_not_echo_values_or_partially_load(self):
        self.path.write_text('OPENROUTER_MODEL=test/model\nOPENROUTER_API_KEY="private-value\n', encoding="utf-8")
        environment = {}
        with self.assertRaises(ThorError) as error:
            load_local_env(self.path, environment)
        self.assertNotIn("private-value", str(error.exception))
        self.assertEqual(environment, {})

    @patch.dict(os.environ, {}, clear=True)
    @patch("harness.config.ENV_FILE")
    @patch("harness.openrouter.urlopen")
    def test_doctor_uses_file_key_without_printing_it(self, send, env_file):
        self.path.write_text("OPENROUTER_API_KEY=fixture-key\n", encoding="utf-8")
        env_file.open.side_effect = self.path.open
        send.return_value = BytesIO(b'{"data":{"limit_remaining":9.99}}')
        output, error = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(error):
            status = main(["doctor"])
        self.assertEqual(status, 0, error.getvalue())
        self.assertEqual(send.call_args.args[0].get_header("Authorization"), "Bearer fixture-key")
        self.assertNotIn("fixture-key", output.getvalue() + error.getvalue())

    @patch.dict(os.environ, {}, clear=True)
    @patch("harness.config.ENV_FILE")
    @patch("harness.openrouter.urlopen")
    def test_chat_loads_file_model_and_cli_model_overrides_it(self, send, env_file):
        self.path.write_text("OPENROUTER_API_KEY=fixture-key\nOPENROUTER_MODEL=test/file\n", encoding="utf-8")
        env_file.open.side_effect = self.path.open
        for supplied, expected in (([], "test/file"), (["--model", "test/cli"], "test/cli")):
            with self.subTest(expected=expected):
                send.return_value = BytesIO(json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": "print(33)"}}]}).encode())
                with redirect_stdout(StringIO()):
                    status = main(["chat", "--workspace", self.folder.name, "--request", "Print 33", "--edit-mode", "whole", *supplied])
                self.assertEqual(status, 0)
                self.assertEqual(json.loads(send.call_args.args[0].data)["model"], expected)


if __name__ == "__main__":
    unittest.main()
