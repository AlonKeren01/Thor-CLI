"""Real Docker checks; model replies are scripted and no API key is loaded.

Run: python -m unittest discover -s tests -p docker_unittest_smoke.py -v
"""

import difflib
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.agent import ToolAgent
from harness.openrouter import OpenRouterClient
from harness.tracing import TraceRecorder
from harness.unit_tests import TestSuite
from harness.workspace import Workspace
from harness.project import Project
from test_milestone3 import call, response, preparation_calls

ROOT = Path(__file__).resolve().parent.parent


class DockerUnitTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.workspace = Workspace(self.folder.name)

    def test_current_demo_suite(self):
        for name, data in Project(Workspace(str(ROOT / 'demo'))).snapshot().items():
            Path(self.folder.name, name).write_bytes(data)
        report = TestSuite(self.workspace).run()
        self.assertEqual(report['status'], 'PASS', report)
        self.assertEqual(report['passed'], 18)

    @patch('harness.openrouter.urlopen')
    def test_scripted_native_repair_with_real_failing_and_passing_tests(self, send):
        self.workspace.path.write_bytes((ROOT / 'demo/app.py').read_bytes())
        fixed = (ROOT / 'demo/operations.py').read_bytes()
        broken = fixed.replace(b'return left - right', b'return left + right')
        self.assertNotEqual(broken, fixed)
        tests = (ROOT / 'demo/test_app.py').read_bytes()
        Path(self.folder.name, 'operations.py').write_bytes(broken)
        test_path = Path(self.folder.name, 'test_app.py')
        test_path.write_bytes(tests)
        diff = ''.join(difflib.unified_diff(broken.decode().splitlines(True), fixed.decode().splitlines(True), fromfile='a/operations.py', tofile='b/operations.py'))
        send.side_effect = [response(preparation_calls(path='operations.py', query='def compute_difference', baseline_id='tests-before')),
                            response([call('apply_diff', dict(path='operations.py', diff=diff, base_sha256=hashlib.sha256(broken).hexdigest()), 'repair')]),
                            response(content='The full pinned suite passed after the repair.')]
        agent = ToolAgent(self.workspace, OpenRouterClient('fixture-only', 'test/model'), lambda p: True, TraceRecorder(), max_calls=3)
        result = agent.run('Run the tests first, fix subtraction, and keep the tests unchanged.')
        self.assertEqual(result.verification, 'PASS', agent.dispatcher.last_tests)
        self.assertEqual((result.model_calls, result.edits_applied), (3, 1))
        second = json.loads(send.call_args_list[1].args[0].data)['messages'][-1]
        before = json.loads(second['content'])['tests']
        self.assertEqual((before['passed'], before['failed'], before['exit_code']), (9, 3, 1))
        self.assertTrue(any('test_subtraction' in p['name'] and 'AssertionError' in p['error'] for p in before['problems']))
        after = json.loads(json.loads(send.call_args_list[2].args[0].data)['messages'][-1]['content'])['tests']
        self.assertEqual((after['passed'], after['failed'], after['exit_code']), (12, 0, 0))
        self.assertEqual(before['test_sha256'], after['test_sha256'])
        self.assertEqual(test_path.read_bytes(), tests)
        self.assertEqual(Path(self.folder.name, 'operations.py').read_bytes(), fixed)

    def test_suite_timeout(self):
        self.workspace.path.write_bytes(b'import time\ntime.sleep(60)\n')
        Path(self.folder.name, 'test_app.py').write_text('import unittest\nimport app\n', encoding='utf-8')
        report = TestSuite(self.workspace, timeout=1).run()
        self.assertEqual(report['status'], 'UNVERIFIED', report)
        self.assertTrue(report['timed_out'])
        self.assertEqual(report['exit_code'], 124)

    def test_empty_suite(self):
        self.workspace.path.write_bytes(b'x = 1\n')
        Path(self.folder.name, 'test_app.py').write_text('import unittest\n', encoding='utf-8')
        report = TestSuite(self.workspace).run()
        self.assertEqual(report['tests_run'], 0)
        self.assertEqual(report['status'], 'UNVERIFIED', report)

    def test_test_process_isolation(self):
        self.workspace.path.write_bytes(b'x = 1\n')
        Path(self.folder.name, '.env').write_text('THOR_UNITTEST_SECRET=fixture-only', encoding='utf-8')
        Path(self.folder.name, 'unrelated.py').write_text('private=1', encoding='utf-8')
        Path(self.folder.name, 'test_isolation.py').write_text('''import os
import socket
import unittest
class Isolation(unittest.TestCase):
    def test_environment(self):
        self.assertNotIn("THOR_UNITTEST_SECRET", os.environ)
        self.assertNotEqual(os.getuid(), 0)
        self.assertEqual(set(os.listdir("/workspace")), {"app.py", "unrelated.py", "test_isolation.py", "__thor_unittest__.py"})
        with self.assertRaises(OSError):
            open("/workspace/test_isolation.py", "w")
        with socket.socket() as connection:
            connection.settimeout(0.5)
            with self.assertRaises(OSError):
                connection.connect(("1.1.1.1", 53))
''', encoding='utf-8')
        with patch.dict(os.environ, {'THOR_UNITTEST_SECRET': 'fixture-only'}):
            report = TestSuite(self.workspace).run()
        self.assertEqual(report['status'], 'PASS', report)


if __name__ == '__main__':
    unittest.main()
