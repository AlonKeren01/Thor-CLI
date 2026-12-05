"""Multi-module discovery, exact search hits, ranged reads and versioned edits."""

import difflib
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.agent import ToolAgent
from harness.errors import ThorError
from harness.openrouter import OpenRouterClient
from harness.project import Project, find_ripgrep
from harness.tools import ToolDispatcher
from harness.tracing import TraceRecorder
from harness.unit_tests import TestSuite
from harness.workspace import Workspace
from test_milestone3 import call, response, preparation_calls, PREPARATION_TEST
from test_milestone4 import execution


class MultiModuleTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.workspace = Workspace(self.folder.name)
        self.workspace.path.write_bytes(b'from operations import value\nprint(value)\n')
        (self.root / 'operations.py').write_bytes(b'value = 1\n# Exact needle\n# third line\n')
        self.tools = ToolDispatcher(self.workspace, lambda candidate: True, ('configured-secret',))

    def execute(self, name, **args):
        return self.tools.execute(name, json.dumps(args))

    def test_listing_filters_secrets_hidden_files_and_directories(self):
        for name in ('.env', '.hidden.py', 'secrets.py', 'credentials.py', 'secret_values.py'):
            (self.root / name).write_text('configured-secret', encoding='utf-8')
        (self.root / 'leaked.py').write_text("key = 'configured-secret'", encoding='utf-8')
        for name in ('.git', 'node_modules', '__pycache__', 'output', '.venv'):
            (self.root / name).mkdir()
            (self.root / name / 'private.py').write_text('private = 1', encoding='utf-8')
        result = self.execute('list_files')
        self.assertEqual(result['files'], ['app.py', 'operations.py'])
        self.assertNotIn('configured-secret', json.dumps(result))

    def test_range_is_inclusive_numbered_and_hashes_entire_file(self):
        result = self.execute('read_lines', path='operations.py', start_line=2, end_line=2)
        self.assertEqual(result['lines'], [{'line_number': 2, 'line': '# Exact needle'}])
        self.assertEqual(result['total_lines'], 3)
        self.assertEqual(result['sha256'], hashlib.sha256((self.root / 'operations.py').read_bytes()).hexdigest())

    def test_invalid_ranges_types_and_extra_arguments_are_rejected(self):
        for start, end in ((0, 1), (-1, 2), (3, 2), (1, 201), (5, 5), (True, 2), (1.5, 2)):
            self.assertFalse(self.execute('read_lines', path='operations.py', start_line=start, end_line=end)['ok'])
        self.assertFalse(self.execute('list_files', path='.')['ok'])
        self.assertFalse(self.execute('search_text', query='x', case_sensitive='false')['ok'])

    def test_out_of_bounds_range_reports_real_file_length(self):
        result = self.execute('read_lines', path='operations.py', start_line=4, end_line=9)
        self.assertFalse(result['ok'])
        self.assertEqual(result['total_lines'], 3)
        self.assertIn('File has 3 lines', result['error'])

    def test_failed_patch_returns_exact_numbered_eof_context_without_modifying_file(self):
        path = self.root / 'operations.py'
        original = path.read_bytes()
        read = self.execute('read_file', path=path.name)
        self.assertEqual(read['total_lines'], 3)
        self.assertTrue(read['ends_with_newline'])
        # This adds a phantom blank context line after the actual final line.
        invalid = '--- a/operations.py\n+++ b/operations.py\n@@ -3,2 +3,3 @@\n # third line\n \n+value = 2\n'
        result = self.execute('apply_diff', path=path.name, diff=invalid, base_sha256=read['sha256'])
        self.assertFalse(result['ok'])
        self.assertEqual(result['total_lines'], 3)
        self.assertEqual(result['last_lines'][-1], {'line_number': 3, 'line': '# third line'})
        self.assertIn('extra blank line', result['hint'])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(result['append_context']['old_start'], 1)
        self.assertEqual(result['append_context']['lines'][-1], ' # third line')

    def test_native_patch_recounts_metadata_and_adds_missing_patch_terminator(self):
        path = self.root / 'operations.py'
        original = path.read_bytes()
        malformed = '--- a/operations.py\n+++ b/operations.py\n@@ -1,50 +1,80 @@\n-value = 1\n+value = 2\n # Exact needle\n # third line'
        # Historical/manual diff mode remains strict for reproducibility.
        with self.assertRaises(ThorError):
            Workspace(self.folder.name, path.name).apply_diff(malformed, original)
        self.assertEqual(path.read_bytes(), original)
        read = self.execute('read_file', path=path.name)
        previews = []
        self.tools.approve = lambda proposed: previews.append(proposed) or True
        result = self.execute('apply_diff', path=path.name, diff=malformed, base_sha256=read['sha256'])
        self.assertTrue(result['ok'], result)
        self.assertTrue(result['hunk_counts_recounted'])
        self.assertTrue(result['patch_final_newline_added'])
        self.assertTrue(previews[0].endswith('\n'))
        self.assertEqual(path.read_bytes(), original.replace(b'value = 1', b'value = 2'))

    def test_native_recount_rejects_bad_second_hunk_without_partial_application(self):
        original = self.workspace.read()
        text = '--- a/app.py\n+++ b/app.py\n@@ -1,99 +1,99 @@\n-from operations import value\n+from operations import other\n print(value)\n@@ -10,99 +10,99 @@\n-missing = 1\n+missing = 2'
        read = self.execute('read_file', path='app.py')
        result = self.execute('apply_diff', path='app.py', diff=text, base_sha256=read['sha256'])
        self.assertFalse(result['ok'])
        self.assertTrue(result['hunk_counts_recounted'])
        self.assertEqual(self.workspace.read(), original)

    @patch('harness.openrouter.urlopen')
    @patch('harness.unit_tests.run_isolated', return_value=execution())
    def test_required_search_blocks_same_turn_edit_until_result_is_delivered(self, run, send):
        (self.root / 'test_app.py').write_bytes(PREPARATION_TEST)
        original = (self.root / 'operations.py').read_bytes()
        updated = original.replace(b'value = 1', b'value = 2')
        diff = ''.join(difflib.unified_diff(original.decode().splitlines(True), updated.decode().splitlines(True),
                                            fromfile='a/operations.py', tofile='b/operations.py'))
        arguments = dict(path='operations.py', diff=diff, base_sha256=hashlib.sha256(original).hexdigest())
        send.side_effect = [response(preparation_calls(path='operations.py', query='Exact needle')
                                    + [call('apply_diff', arguments, 'too-soon')]),
                            response([call('apply_diff', arguments, 'after-receipt')]),
                            response(content='Applied the change.')]
        trace = TraceRecorder()
        agent = ToolAgent(self.workspace, OpenRouterClient('fixture-only', 'test/model'), lambda p: True,
                          trace, max_calls=3, require_search=True)
        result = agent.run('Find relevant code and make the change.')
        self.assertEqual(result.edits_applied, 1)
        self.assertEqual((self.root / 'operations.py').read_bytes(), updated)
        second = json.loads(send.call_args_list[1].args[0].data)['messages'][-1]
        self.assertEqual(second['tool_call_id'], 'too-soon')
        self.assertFalse(json.loads(second['content'])['ok'])
        models = [s for s in trace.spans if s.name == 'openrouter.chat']
        self.assertEqual(models[0].attributes['thor.received_positive_search_call_ids'], [])
        self.assertEqual(models[1].attributes['thor.received_positive_search_call_ids'], ['search'])

    @patch('harness.openrouter.urlopen')
    def test_empty_search_cannot_unlock_required_search_edits(self, send):
        original = (self.root / 'operations.py').read_bytes()
        send.side_effect = [response([call('read_file', {'path':'operations.py'}, 'r'),
                                      call('search_text', {'query':'no such term'}, 'empty')]),
                            response([call('apply_diff', {'path':'operations.py', 'diff':'bad',
                                      'base_sha256':hashlib.sha256(original).hexdigest()}, 'blocked')]),
                            response(content='Finished.')]
        result = ToolAgent(self.workspace, OpenRouterClient('fixture-only', 'test/model'), lambda p: True,
                           TraceRecorder(), max_calls=3, require_search=True).run('Search and edit.')
        self.assertEqual(result.edits_applied, 0)
        self.assertEqual(result.stop_reason, 'required search not completed')
        self.assertEqual((self.root / 'operations.py').read_bytes(), original)

    def test_unsafe_and_excluded_paths_cannot_be_read_or_created(self):
        for path in ('../outside.py', 'sub/module.py', '.hidden.py', 'secrets.py', 'credentials.py', 'script.txt'):
            self.assertFalse(self.execute('read_file', path=path)['ok'])

    def test_search_returns_path_one_based_line_and_matching_text(self):
        result = self.execute('search_text', query='Exact needle')
        self.assertTrue(result['ok'], result)
        hit = result['hits'][0]
        self.assertEqual((hit['path'], hit['line_number'], hit['line']), ('operations.py', 2, '# Exact needle'))
        self.assertEqual(result['backend'], 'ripgrep')
        self.assertFalse(result['truncated'])
        self.assertEqual(self.execute('search_text', query='exact NEEDLE')['hits'], [])
        self.assertEqual(len(self.execute('search_text', query='exact NEEDLE', case_sensitive=False)['hits']), 1)

    def test_search_is_literal_and_result_cap_is_explicit(self):
        (self.root / 'operations.py').write_text('# a+b\n' * 101, encoding='utf-8')
        result = self.execute('search_text', query='a+b')
        self.assertEqual(len(result['hits']), 100)
        self.assertTrue(result['truncated'])
        self.assertEqual(result['hits'][0]['line_number'], 1)
        self.assertEqual(result['hits'][-1]['line_number'], 100)

    @patch('harness.project.find_ripgrep', return_value=None)
    def test_missing_ripgrep_is_an_actionable_tool_error(self, which):
        result = self.execute('search_text', query='value')
        self.assertFalse(result['ok'])
        self.assertIn('requires ripgrep', result['error'])

    @patch('harness.project.shutil.which', return_value=None)
    def test_local_ripgrep_fallback_is_found_without_path(self, which):
        binary = self.root / ('rg.exe' if os.name == 'nt' else 'rg')
        binary.write_bytes(b'fixture')
        with patch('harness.project.LOCAL_RG', binary):
            self.assertEqual(find_ripgrep(), str(binary))

    @patch('harness.cli.load_local_env')
    @patch('harness.openrouter.urlopen')
    @patch('harness.cli.check_ripgrep', return_value='fixture-rg')
    @patch('harness.cli.shutil.which', return_value='fixture-executable')
    def test_tools_doctor_does_not_load_keys_or_call_api(self, which, check, send, load):
        from contextlib import redirect_stdout
        from io import StringIO
        from harness.cli import main
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(['doctor', '--tools']), 0)
        self.assertIn('ripgrep: ready', output.getvalue())
        load.assert_not_called()
        send.assert_not_called()

    @patch('harness.openrouter.urlopen')
    @patch('harness.agent.check_ripgrep', side_effect=ThorError('ripgrep missing'))
    def test_required_search_missing_dependency_fails_before_inference(self, check, send):
        with self.assertRaisesRegex(ThorError, 'ripgrep missing'):
            ToolAgent(self.workspace, OpenRouterClient('fixture-only', 'test/model'), lambda p: True,
                      TraceRecorder(), require_search=True)
        send.assert_not_called()

    def test_search_rejects_invalid_queries(self):
        for query in ('', 'a\nb', '\x00', 'x' * 257):
            self.assertFalse(self.execute('search_text', query=query)['ok'])

    def test_search_never_returns_configured_credentials(self):
        (self.root / 'private.py').write_text("value = 'configured-secret'", encoding='utf-8')
        self.assertEqual(self.execute('search_text', query='configured-secret')['hits'], [])

    def test_search_excludes_generated_files_and_other_credential_material(self):
        files = {'generated_schema.py': '# private needle\n',
                 'messages_pb2.py': '# private needle\n',
                 'marked.py': '# Automatically generated; do not edit\n# private needle\n',
                 'key_holder.py': "key = 'sk-or-v1-12345678901234567890'\n# private needle\n",
                 'key_material.py': "key = '-----BEGIN PRIVATE KEY-----'\n# private needle\n"}
        for name, text in files.items():
            (self.root / name).write_text(text, encoding='utf-8')
        result = self.execute('search_text', query='private needle')
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['hits'], [])
        for name in files:
            self.assertFalse(self.execute('read_file', path=name)['ok'])
        self.assertEqual(self.execute('list_files')['files'], ['app.py', 'operations.py'])

    def test_hard_links_are_excluded_from_listing_and_reads(self):
        os.link(self.root / 'operations.py', self.root / 'linked.py')
        self.assertEqual(self.execute('list_files')['files'], ['app.py'])
        self.assertFalse(self.execute('read_file', path='linked.py')['ok'])

    def test_ranged_read_allows_version_checked_edit_to_another_module(self):
        before = (self.root / 'operations.py').read_text(encoding='utf-8')
        read = self.execute('read_lines', path='operations.py', start_line=1, end_line=1)
        after = before.replace('value = 1', 'value = 2')
        diff = ''.join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), fromfile='a/operations.py', tofile='b/operations.py'))
        result = self.execute('apply_diff', path='operations.py', diff=diff, base_sha256=read['sha256'])
        self.assertTrue(result['ok'], result)
        self.assertEqual((self.root / 'operations.py').read_text(encoding='utf-8'), after)
        self.assertEqual(self.tools.edits_applied, 1)

    def test_new_module_requires_a_missing_read_and_creation_headers(self):
        diff = '--- /dev/null\n+++ b/new_module.py\n@@ -0,0 +1 @@\n+value = 42\n'
        self.assertFalse(self.execute('apply_diff', path='new_module.py', diff=diff, base_sha256=None)['ok'])
        read = self.execute('read_file', path='new_module.py')
        self.assertFalse(read['exists'])
        self.assertIsNone(read['sha256'])
        result = self.execute('apply_diff', path='new_module.py', diff=diff, base_sha256=None)
        self.assertTrue(result['ok'], result)
        self.assertEqual((self.root / 'new_module.py').read_bytes(), b'value = 42\n')

    def test_new_file_rejects_invalid_syntax_and_concurrent_creation(self):
        self.execute('read_file', path='new_module.py')
        diff = '--- /dev/null\n+++ b/new_module.py\n@@ -0,0 +1 @@\n+def broken(:\n'
        self.assertFalse(self.execute('apply_diff', path='new_module.py', diff=diff, base_sha256=None)['ok'])
        self.assertFalse((self.root / 'new_module.py').exists())
        (self.root / 'new_module.py').write_bytes(b'value = 7\n')
        valid = diff.replace('def broken(:', 'value = 42')
        self.assertFalse(self.execute('apply_diff', path='new_module.py', diff=valid, base_sha256=None)['ok'])
        self.assertEqual((self.root / 'new_module.py').read_bytes(), b'value = 7\n')

    @patch('harness.unit_tests.run_isolated', return_value=execution())
    def test_suite_stages_all_modules_and_invalidates_changed_helper(self, run):
        (self.root / 'test_app.py').write_text('import unittest\n', encoding='utf-8')
        suite = TestSuite(self.workspace)
        self.tools = ToolDispatcher(self.workspace, lambda p: True, test_suite=suite)
        self.assertTrue(self.execute('run_tests')['ok'])
        self.assertIn('operations.py', run.call_args.args[0])
        self.assertEqual(self.tools.verification(), 'PASS')
        (self.root / 'operations.py').write_text('value = 9\n', encoding='utf-8')
        self.assertEqual(self.tools.verification(), 'UNVERIFIED')

    @patch('harness.openrouter.urlopen')
    def test_discovery_search_and_range_results_have_matching_ids_and_traces(self, send):
        send.side_effect = [response([call('list_files', {}, 'list'), call('search_text', {'query': 'Exact needle'}, 'search'),
                                      call('read_lines', {'path':'operations.py', 'start_line':1, 'end_line':2}, 'range')]),
                            response(content='Found the requested code.')]
        trace = TraceRecorder()
        result = ToolAgent(self.workspace, OpenRouterClient('fixture-only', 'test/model'), lambda p: True, trace, max_calls=2).run('Find the needle and read its context.')
        self.assertEqual(result.stop_reason, 'model finished')
        messages = json.loads(send.call_args_list[1].args[0].data)['messages'][-3:]
        self.assertEqual([m['tool_call_id'] for m in messages], ['list', 'search', 'range'])
        hit = json.loads(messages[1]['content'])['hits'][0]
        self.assertEqual((hit['path'], hit['line_number']), ('operations.py', 2))
        self.assertTrue(any(span.name == 'tool.search_text' for span in trace.spans))
        search_span = next(span for span in trace.spans if span.name == 'tool.search_text')
        hit_span = next(span for span in trace.spans if span.name == 'search.hit')
        self.assertEqual(hit_span.parent, search_span.id)
        self.assertEqual(hit_span.attributes['thor.search.path'], 'operations.py')
        self.assertEqual(hit_span.attributes['thor.search.line_number'], 2)
        self.assertEqual(hit_span.attributes['thor.search.line'], '# Exact needle')
        models = [span for span in trace.spans if span.name == 'openrouter.chat']
        self.assertEqual(models[0].attributes['thor.received_search_call_ids'], [])
        self.assertEqual(models[1].attributes['thor.received_search_call_ids'], ['search'])

    @patch('harness.openrouter.urlopen')
    def test_initial_prompt_contains_request_and_tools_without_project_context(self, send):
        self.workspace.path.write_bytes(b'print("UNIQUE_SOURCE_MUST_NOT_BE_IN_INITIAL_PROMPT")\n')
        send.return_value = response([call('list_files', {}, 'discover')])
        request = 'Add the new integer operation while preserving existing behavior.'
        ToolAgent(self.workspace, OpenRouterClient('fixture-only', 'test/model'), lambda p: True,
                  TraceRecorder(), max_calls=1).run(request)
        payload = json.loads(send.call_args.args[0].data)
        self.assertEqual(payload['messages'][1], {'role': 'user', 'content': request})
        self.assertEqual(len(payload['messages']), 2)
        context = json.dumps(payload)
        for private_context in ('app.py', 'operations.py', str(self.root), 'UNIQUE_SOURCE_MUST_NOT_BE_IN_INITIAL_PROMPT'):
            self.assertNotIn(private_context, context)
        self.assertIn('list_files', {tool['function']['name'] for tool in payload['tools']})

    @patch('harness.project.MAX_FILES', 1)
    def test_inventory_limit_does_not_silently_skip_modules(self):
        with self.assertRaisesRegex(ThorError, 'exceeds'):
            Project(self.workspace).snapshot()


if __name__ == '__main__':
    unittest.main()
