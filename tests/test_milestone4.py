"""Unittest isolation, fixed suites, repair feedback, and success gating."""

from contextlib import redirect_stdout
import difflib
import hashlib
from io import StringIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness.agent import ToolAgent
from harness.cli import main
from harness.errors import ThorError
from harness.openrouter import OpenRouterClient
from harness.runner import RunResult
from harness.tools import ToolDispatcher
from harness.tracing import TraceRecorder
from harness.unit_tests import BOOTSTRAP_NAME, MARKER, TestSuite
from harness.workspace import Workspace
from test_milestone3 import call, response

SOURCE = b'def add(a, b):\n    return a - b\n'
FIXED = b'def add(a, b):\n    return a + b\n'
TEST = b'import unittest\nimport app\nclass TestAdd(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(app.add(2, 3), 5)\n'
DIFF = ''.join(difflib.unified_diff(SOURCE.decode().splitlines(True), FIXED.decode().splitlines(True), fromfile='a/app.py', tofile='b/app.py'))


def execution(passed=1, failed=0, errors=0, skipped=0, tests_run=1, output='test output\n'):
    counts = dict(tests_run=tests_run, passed=passed, failed=failed, errors=errors, skipped=skipped,
                  expected_failures=0, unexpected_successes=0,
                  problems=[dict(name='test_add (test_app.TestAdd.test_add)', error='AssertionError: -1 != 5')] if failed else [])
    return RunResult(output + MARKER + json.dumps(counts) + '\n', 1 if failed or errors else 0)


class SuiteFixture(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.workspace = Workspace(self.folder.name)
        self.workspace.path.write_bytes(SOURCE)
        self.test_path = Path(self.folder.name, 'test_app.py')
        self.test_path.write_bytes(TEST)
        self.suite = TestSuite(self.workspace, timeout=3)


class SuiteTests(SuiteFixture):
    @patch('harness.unit_tests.run_isolated')
    def test_stages_project_modules_frozen_tests_and_wrapper(self, run):
        Path(self.folder.name, '.env').write_text('private=secret')
        Path(self.folder.name, 'unrelated.py').write_text('private=1')
        run.return_value = execution()
        report = self.suite.run()
        files, argv, timeout = run.call_args.args
        self.assertEqual(set(files), {'app.py', 'unrelated.py', 'test_app.py', BOOTSTRAP_NAME})
        self.assertEqual(files['test_app.py'], TEST)
        self.assertEqual(argv, ['python', '-I', '-B', '/workspace/' + BOOTSTRAP_NAME])
        self.assertEqual(timeout, 3)
        self.assertEqual(report['status'], 'PASS')
        self.assertEqual(report['passed'], 1)
        self.assertEqual(report['source_sha256'], hashlib.sha256(SOURCE).hexdigest())

    @patch('harness.unit_tests.run_isolated')
    def test_failure_preserves_name_error_output_and_exit(self, run):
        run.return_value = execution(passed=0, failed=1)
        report = self.suite.run()
        self.assertEqual(report['status'], 'FAIL')
        self.assertEqual(report['exit_code'], 1)
        self.assertIn('test_add', report['problems'][0]['name'])
        self.assertIn('-1 != 5', report['problems'][0]['error'])
        self.assertIn('test output', report['output'])

    @patch('harness.unit_tests.run_isolated')
    def test_late_docker_stderr_does_not_invalidate_complete_json_report(self, run):
        run.return_value = RunResult(execution().output + 'late stderr\nOK\n', 0)
        report = self.suite.run()
        self.assertEqual(report['status'], 'PASS')
        self.assertIn('late stderr', report['output'])

    @patch('harness.unit_tests.run_isolated')
    def test_no_tests_or_skipped_only_is_unverified(self, run):
        for result in (execution(passed=0, tests_run=0), execution(passed=0, skipped=1),
                       execution(passed=0, tests_run=0, errors=1)):
            run.return_value = result
            self.assertEqual(self.suite.run()['status'], 'UNVERIFIED')

    @patch('harness.unit_tests.run_isolated')
    def test_timeout_or_no_report_or_docker_failure_is_unverified(self, run):
        for result in (RunResult('sleeping', 124, True), RunResult('Docker unavailable', 125), RunResult('OK', 0)):
            run.return_value = result
            self.assertEqual(self.suite.run()['status'], 'UNVERIFIED')
        run.side_effect = ThorError('Docker is required')
        report = self.suite.run()
        self.assertEqual(report['status'], 'UNVERIFIED')
        self.assertIn('Docker is required', report['reason'])

    @patch('harness.unit_tests.run_isolated')
    def test_missing_suite_does_not_start_docker(self, run):
        self.test_path.unlink()
        report = TestSuite(self.workspace).run()
        self.assertEqual(report['status'], 'UNVERIFIED')
        self.assertIn('No test_', report['reason'])
        run.assert_not_called()

    @patch('harness.unit_tests.run_isolated')
    def test_modified_added_or_removed_tests_prevent_execution(self, run):
        for action in ('modify', 'add', 'remove'):
            with self.subTest(action=action):
                if action == 'modify':
                    self.test_path.write_bytes(TEST + b'# changed\n')
                elif action == 'add':
                    self.test_path.write_bytes(TEST)
                    Path(self.folder.name, 'test_extra.py').write_bytes(TEST)
                else:
                    Path(self.folder.name, 'test_extra.py').unlink()
                    self.test_path.unlink()
                self.assertEqual(self.suite.run()['status'], 'UNVERIFIED')
        run.assert_not_called()

    @patch('harness.unit_tests.run_isolated')
    def test_external_source_change_during_execution_is_unverified(self, run):
        def edit(*args, **kwargs):
            self.workspace.path.write_bytes(FIXED)
            return execution()
        run.side_effect = edit
        self.assertEqual(self.suite.run()['status'], 'UNVERIFIED')
        self.assertEqual(self.workspace.read(), FIXED)

    @patch('harness.unit_tests.run_isolated')
    def test_invalid_counts_or_nonzero_exit_cannot_pass(self, run):
        for result in (RunResult(MARKER + '{"tests_run":true}', 0),
                       RunResult(execution().output, 2)):
            run.return_value = result
            self.assertEqual(self.suite.run()['status'], 'UNVERIFIED')

    @patch('harness.unit_tests.run_isolated')
    def test_configured_credentials_prevent_staging(self, run):
        suite = TestSuite(self.workspace, known_secrets=('return a - b',))
        self.assertEqual(suite.run()['status'], 'UNVERIFIED')
        run.assert_not_called()


class RepairTests(SuiteFixture):
    def tools(self):
        return ToolDispatcher(self.workspace, lambda patch: True, test_suite=self.suite)

    @patch('harness.unit_tests.run_isolated')
    def test_successful_patch_always_runs_suite_even_without_run_tool(self, run):
        run.return_value = execution()
        tools = self.tools()
        tools.execute('read_file', '{"path":"app.py"}')
        result = tools.execute('apply_diff', json.dumps(dict(path='app.py', diff=DIFF, base_sha256=hashlib.sha256(SOURCE).hexdigest())))
        self.assertTrue(result['ok'])
        self.assertTrue(result['behavior_verified'])
        self.assertEqual(result['tests']['status'], 'PASS')
        self.assertEqual(self.test_path.read_bytes(), TEST)
        self.assertEqual(run.call_count, 1)
        self.workspace.path.write_bytes(SOURCE)
        self.assertEqual(tools.verification(), 'UNVERIFIED')

    def test_model_cannot_edit_tests_or_choose_test_command(self):
        tools = self.tools()
        result = tools.execute('apply_diff', json.dumps(dict(path='test_app.py', diff='bad', base_sha256='0'*64)))
        self.assertFalse(result['ok'])
        self.assertIn('tests stay unchanged', result['error'])
        self.assertFalse(tools.execute('run_tests', '{"command":"anything"}')['ok'])
        self.assertEqual(self.test_path.read_bytes(), TEST)

    @patch('harness.openrouter.urlopen')
    @patch('harness.unit_tests.run_isolated')
    def test_failing_tests_patch_and_automatic_rerun_reach_model(self, run, send):
        run.side_effect = [execution(passed=0, failed=1), execution()]
        send.side_effect = [response([call('read_file', {'path':'app.py'}, 'read'), call('run_tests', {}, 'before')]),
                            response([call('apply_diff', dict(path='app.py', diff=DIFF, base_sha256=hashlib.sha256(SOURCE).hexdigest()), 'fix')]),
                            response(content='The full suite passed.')]
        trace = TraceRecorder()
        agent = ToolAgent(self.workspace, OpenRouterClient('test-key', 'test/model'), lambda p: True, trace, max_calls=3)
        result = agent.run('Run tests first and fix the bug without changing tests.')
        self.assertEqual((result.model_calls, result.edits_applied, result.verification), (3, 1, 'PASS'))
        self.assertEqual(result.stop_reason, 'model finished')
        second = json.loads(send.call_args_list[1].args[0].data)['messages'][-1]
        self.assertEqual(second['tool_call_id'], 'before')
        self.assertEqual(json.loads(second['content'])['tests']['exit_code'], 1)
        third = json.loads(send.call_args_list[2].args[0].data)['messages'][-1]
        self.assertEqual(third['tool_call_id'], 'fix')
        self.assertEqual(json.loads(third['content'])['tests']['status'], 'PASS')
        self.assertEqual([item.args[0]['test_app.py'] for item in run.call_args_list], [TEST, TEST])
        self.assertTrue(any(s.name == 'tool.run_tests' for s in trace.spans))

    @patch('harness.openrouter.urlopen')
    @patch('harness.unit_tests.run_isolated')
    def test_model_claiming_success_after_failed_tests_still_fails(self, run, send):
        run.return_value = execution(passed=0, failed=1)
        send.side_effect = [response([call('read_file', {'path':'app.py'}, 'r')]),
                            response([call('apply_diff', dict(path='app.py', diff=DIFF, base_sha256=hashlib.sha256(SOURCE).hexdigest()), 'p')]),
                            response(content='Everything works!')]
        agent = ToolAgent(self.workspace, OpenRouterClient('test-key', 'test/model'), lambda p: True, TraceRecorder(), max_calls=3)
        result = agent.run('Fix the bug.')
        self.assertEqual(result.stop_reason, 'tests failed')
        self.assertEqual(result.verification, 'FAIL')

    @patch('harness.openrouter.urlopen')
    @patch('harness.unit_tests.run_isolated')
    def test_last_budgeted_patch_still_runs_tests_without_extra_model_call(self, run, send):
        run.return_value = execution()
        send.return_value = response([call('read_file', {'path':'app.py'}, 'r'),
                                     call('apply_diff', dict(path='app.py', diff=DIFF, base_sha256=hashlib.sha256(SOURCE).hexdigest()), 'p')])
        result = ToolAgent(self.workspace, OpenRouterClient('test-key', 'test/model'), lambda p: True, TraceRecorder(), max_calls=1).run('Fix it.')
        self.assertEqual(result.stop_reason, 'model-call limit reached')
        self.assertEqual(result.verification, 'PASS')
        self.assertEqual(send.call_count, 1)
        self.assertEqual(run.call_count, 1)


class TestCliTests(unittest.TestCase):
    @patch('harness.cli.load_local_env')
    @patch.dict('os.environ', {'OPENROUTER_API_KEY': 'test-key', 'RESPAN_API_KEY': ''})
    @patch('harness.openrouter.urlopen')
    @patch('harness.unit_tests.run_isolated', return_value=execution(passed=0, failed=1))
    def test_agent_cannot_exit_successfully_with_failed_tests(self, run, send, load):
        send.side_effect = [response([call('run_tests', {}, 't')]), response(content='Everything passed!')]
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'app.py').write_bytes(SOURCE)
            Path(folder, 'test_app.py').write_bytes(TEST)
            output = StringIO()
            with redirect_stdout(output):
                status = main(['agent', '--workspace', folder, '--model', 'test/model', '--request', 'Run tests',
                               '--no-respan', '--trace-dir', str(Path(folder, 'traces'))])
            self.assertEqual(status, 1)
            self.assertIn('stopped: tests failed', output.getvalue())
            self.assertIn('unit-test verification: FAIL', output.getvalue())

    @patch('harness.unit_tests.run_isolated', return_value=execution(passed=0, failed=1))
    def test_command_prints_failure_and_returns_nonzero(self, run):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'app.py').write_bytes(SOURCE)
            Path(folder, 'test_app.py').write_bytes(TEST)
            output = StringIO()
            with redirect_stdout(output):
                status = main(['test', '--workspace', folder, '--timeout', '3'])
            self.assertEqual(status, 1)
            for text in ('Test command:', 'timeout: 3s', 'passed: 0; failed: 1', 'test_add', 'AssertionError: -1 != 5', 'Test exit status: 1'):
                self.assertIn(text, output.getvalue())

    @patch('harness.runner.shutil.which', return_value='docker')
    @patch('harness.runner.subprocess.run')
    def test_test_runner_reuses_docker_isolation_and_forced_cleanup(self, execute, which):
        def fake(command, **kwargs):
            if command[1] == 'run':
                for flag in ('--network=none', '--read-only', '--user=65534:65534', '--cap-drop=ALL', '--pull=never'):
                    self.assertIn(flag, command)
                self.assertNotIn('--env', command)
                kwargs['stdout'].write(execution().output.encode())
            return subprocess.CompletedProcess(command, 0)
        execute.side_effect = fake
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'app.py').write_bytes(SOURCE)
            Path(folder, 'test_app.py').write_bytes(TEST)
            report = TestSuite(Workspace(folder)).run()
            self.assertEqual(report['status'], 'PASS')
        self.assertEqual(execute.call_args.args[0][1:3], ['rm', '-f'])

    @patch('harness.runner.shutil.which', return_value='docker')
    @patch('harness.runner.subprocess.run')
    def test_large_output_keeps_final_structured_report(self, execute, which):
        def fake(command, **kwargs):
            if command[1] == 'run':
                kwargs['stdout'].write(execution(output='x' * 100_000 + '\n').output.encode())
            return subprocess.CompletedProcess(command, 0)
        execute.side_effect = fake
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'app.py').write_bytes(SOURCE)
            Path(folder, 'test_app.py').write_bytes(TEST)
            report = TestSuite(Workspace(folder)).run()
        self.assertEqual(report['status'], 'PASS')
        self.assertIn('Output truncated', report['output'])
        self.assertLess(len(report['output']), 66000)


if __name__ == '__main__':
    unittest.main()
