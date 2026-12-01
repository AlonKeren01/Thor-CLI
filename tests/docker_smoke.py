"""Explicit Docker integration checks, excluded from the default offline suite.

Run: python -m unittest discover -s tests -p docker_smoke.py -v
"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.runner import run_program
from harness.workspace import Workspace


class DockerSmokeTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.workspace = Workspace(self.folder.name)

    def test_known_input_and_isolation(self):
        # This is a harness test fixture, not the model-generated demo program.
        code = '''import os
import socket
import sys
from decimal import Decimal

assert "THOR_TEST_SECRET" not in os.environ
assert sorted(os.listdir("/workspace")) == ["app.py"]
assert os.getuid() != 0
with socket.socket() as connection:
    connection.settimeout(0.5)
    try:
        connection.connect(("1.1.1.1", 53))
    except OSError:
        pass
    else:
        raise AssertionError("Network should be disabled")
print(f"Total: {sum(Decimal(value) for value in sys.argv[1:]):.2f}")
print("Isolation checks passed")
'''
        self.workspace.replace(code, expected=None)
        Path(self.folder.name, ".env").write_text("THOR_TEST_SECRET=fixture-only", encoding="utf-8")
        with patch.dict(os.environ, {"THOR_TEST_SECRET": "fixture-only"}):
            result = run_program(self.workspace, ["10", "20", "30"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(result.output, "Total: 60.00\nIsolation checks passed\n")

    def test_timeout(self):
        self.workspace.replace("import time\ntime.sleep(60)\n", expected=None)
        result = run_program(self.workspace, [], timeout=2)
        self.assertTrue(result.timed_out, result.output)
        self.assertEqual(result.exit_code, 124)
