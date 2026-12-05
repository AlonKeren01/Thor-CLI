"""Exact text proposals produce real, version-bound diffs without source edits."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from harness.agent import ToolAgent
from harness.errors import ThorError
from harness.openrouter import OpenRouterClient
from harness.proposals import replacement_diff
from harness.tools import TOOL_SCHEMAS, ToolDispatcher
from harness.tracing import TraceRecorder
from harness.workspace import Workspace
from test_milestone3 import call, response, preparation_calls, PREPARATION_TEST


class ProposalTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.workspace = Workspace(self.folder.name)
        self.source = b'value = 1\n'
        self.workspace.path.write_bytes(self.source)
        self.sha = hashlib.sha256(self.source).hexdigest()
        self.approve = Mock(return_value=True)
        self.tools = ToolDispatcher(self.workspace, self.approve, ('configured-secret',))
        self.tools.execute('read_file', '{"path":"app.py"}')

    def execute(self, name, **args):
        return self.tools.execute(name, json.dumps(args))

    def propose(self, edits=None):
        return self.execute('make_diff', path='app.py', base_sha256=self.sha,
                            edits=edits or [{'old_text':'value = 1', 'new_text':'value = 2'}])

    def test_proposal_builds_diff_without_approval_or_writes(self):
        result = self.propose()
        self.assertTrue(result['ok'], result)
        self.assertFalse(result['applied'])
        self.assertIn('-value = 1\n+value = 2', result['diff'])
        self.assertEqual(self.workspace.read(), self.source)
        self.approve.assert_not_called()
        self.assertEqual(self.tools.edits_applied, 0)

    def test_apply_proposal_reuses_diff_preview_git_and_version_checks(self):
        proposal = self.propose()
        result = self.execute('apply_diff', path='app.py', base_sha256=self.sha, proposal_id=proposal['proposal_id'])
        self.assertTrue(result['ok'], result)
        self.approve.assert_called_once_with(proposal['diff'])
        self.assertEqual(self.workspace.read(), b'value = 2\n')
        self.assertEqual(self.tools.edits_applied, 1)
        self.assertFalse(result['behavior_verified'])  # No visible suite in this fixture.

    def test_declined_proposal_keeps_original(self):
        proposal = self.propose()
        self.approve.return_value = False
        result = self.execute('apply_diff', path='app.py', base_sha256=self.sha, proposal_id=proposal['proposal_id'])
        self.assertTrue(result['declined'])
        self.assertEqual(self.workspace.read(), self.source)

    def test_stale_proposal_cannot_overwrite_external_change(self):
        proposal = self.propose()
        self.workspace.path.write_bytes(b'value = 9\n')
        self.execute('read_file', path='app.py')
        result = self.execute('apply_diff', path='app.py', base_sha256=hashlib.sha256(b'value = 9\n').hexdigest(), proposal_id=proposal['proposal_id'])
        self.assertFalse(result['ok'])
        self.assertEqual(self.workspace.read(), b'value = 9\n')
        self.approve.assert_not_called()

    def test_proposal_bound_to_path_and_apply_argument_choice(self):
        proposal = self.propose()
        Path(self.folder.name, 'other.py').write_bytes(self.source)
        self.execute('read_file', path='other.py')
        self.assertFalse(self.execute('apply_diff', path='other.py', base_sha256=self.sha, proposal_id=proposal['proposal_id'])['ok'])
        self.assertFalse(self.execute('apply_diff', path='app.py', base_sha256=self.sha)['ok'])
        self.assertFalse(self.execute('apply_diff', path='app.py', base_sha256=self.sha, proposal_id=proposal['proposal_id'], diff=proposal['diff'])['ok'])
        self.approve.assert_not_called()

    def test_tests_and_credentials_cannot_be_proposed(self):
        Path(self.folder.name, 'test_app.py').write_bytes(self.source)
        self.execute('read_file', path='test_app.py')
        self.assertFalse(self.execute('make_diff', path='test_app.py', base_sha256=self.sha,
                                     edits=[dict(old_text='value = 1', new_text='value = 2')])['ok'])
        self.assertFalse(self.propose([dict(old_text='value = 1', new_text='value = "configured-secret"')])['ok'])
        self.assertEqual(self.workspace.read(), self.source)

    def test_invalid_edits_fail_without_mutation(self):
        for edits in ([], [dict(old_text='', new_text='x')], [dict(old_text='missing', new_text='x')],
                      [dict(old_text='value = 1', new_text='def broken(:')],
                      [dict(old_text='value = 1', new_text='value = 1')], [dict(old_text=1,new_text='x')],
                      [dict(old_text='value',new_text='x',extra=1)], [None]):
            result = self.execute('make_diff', path='app.py', base_sha256=self.sha, edits=edits)
            self.assertFalse(result['ok'], edits)
        self.assertEqual(self.workspace.read(), self.source)

    def test_missing_proposal_path_is_identified_without_echoing_argument_values(self):
        result = self.tools.execute('make_diff', json.dumps(dict(base_sha256=self.sha,
            edits=[dict(old_text='private-input-marker',new_text='other')])) )
        self.assertFalse(result['ok'])
        self.assertIn('Missing required tool arguments: path', result['error'])
        self.assertNotIn('private-input-marker', result['error'])
        self.assertEqual(self.workspace.read(), self.source)

    def test_repeated_anchor_is_rejected_instead_of_guessed(self):
        with self.assertRaisesRegex(ThorError, 'matches 2 times'):
            replacement_diff('app.py', b'value = 1\nother = 1\n', [dict(old_text='= 1',new_text='= 2')])

    def test_missing_source_final_newline_is_preserved(self):
        self.workspace.path.write_bytes(b'value = 1')
        self.execute('read_file', path='app.py')
        sha = hashlib.sha256(b'value = 1').hexdigest()
        proposal = self.execute('make_diff', path='app.py', base_sha256=sha, edits=[dict(old_text='1',new_text='2')])
        self.assertIn('\\ No newline at end of file', proposal['diff'])
        result = self.execute('apply_diff', path='app.py', base_sha256=sha, proposal_id=proposal['proposal_id'])
        self.assertTrue(result['ok'], result)
        self.assertEqual(self.workspace.read(), b'value = 2')

    @patch('harness.openrouter.urlopen')
    @patch('harness.unit_tests.run_isolated')
    def test_proposal_mode_exposes_id_only_and_rejects_raw_patch(self, run, send):
        from test_milestone4 import execution
        Path(self.folder.name, 'test_app.py').write_bytes(PREPARATION_TEST)
        run.return_value = execution()
        send.side_effect = [response(preparation_calls(query='value')),
                            response([call('apply_diff', dict(path='app.py',base_sha256=self.sha,diff='bad'), 'raw')]),
                            response(content='Stopped.')]
        result = ToolAgent(self.workspace, OpenRouterClient('fixture','test/model'), self.approve,
                           TraceRecorder(), max_calls=3, patch_mode='proposal').run('Change the value.')
        self.assertEqual(result.edits_applied, 0)
        payload = json.loads(send.call_args_list[1].args[0].data)
        schema = next(t['function']['parameters'] for t in payload['tools'] if t['function']['name']=='apply_diff')
        self.assertNotIn('diff', schema['properties'])
        self.assertIn('proposal_id', schema['required'])
        self.assertIn('diff', next(t['function']['parameters']['properties'] for t in TOOL_SCHEMAS if t['function']['name']=='apply_diff'))
        self.approve.assert_not_called()


if __name__ == '__main__':
    unittest.main()
