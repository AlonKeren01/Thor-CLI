"""Native editing prerequisites, freshness and delivery ordering without APIs."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from harness.agent import ToolAgent
from harness.errors import ThorError
from harness.openrouter import OpenRouterClient
from harness.preparation import EDIT_TOOLS, EditPreparation
from harness.proposals import replacement_diff
from harness.runner import RunResult
from harness.tools import ToolDispatcher
from harness.tracing import TraceRecorder
from harness.workspace import Workspace
from test_milestone3 import call, response, preparation_calls
from test_milestone4 import execution

SOURCE = b'def add(a, b):\n    """preparation_fixture_marker"""\n    return a + b\n'
TEST = b'import unittest\nimport app\nclass TestAdd(unittest.TestCase):\n    def test_sum(self):\n        self.assertEqual(app.add(2, 3), 5)\n'


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = Workspace(self.temp.name)
        self.workspace.path.write_bytes(SOURCE)
        (self.root / 'test_app.py').write_bytes(TEST)
        self.tools = ToolDispatcher(self.workspace, lambda patch: True)
        self.state = EditPreparation()

    def observe(self, name, **args):
        result = self.tools.execute(name, json.dumps(args))
        self.state.observe(name, result)
        return result

    def prepare(self, omit=(), query='def add'):
        steps = [('list_files', {}), ('search_text', {'query':query}),
                 ('read_file', {'path':'app.py'}), ('read_file', {'path':'test_app.py'}), ('run_tests', {})]
        for name, args in steps:
            key = args.get('path', name)
            if key not in omit:
                self.observe(name, **args)
        return self.state.status(self.tools)

    @patch('harness.unit_tests.run_isolated', return_value=execution())
    def test_each_prerequisite_is_required(self, run):
        requirements = {'list_files':'list_files', 'search_text':'nonempty_search_and_context_read',
                        'app.py':'source_read', 'test_app.py':'visible_test_reads', 'run_tests':'baseline_test_run'}
        for omitted, missing in requirements.items():
            with self.subTest(omitted=omitted):
                self.state = EditPreparation()
                result = self.prepare(omit={omitted})
                self.assertFalse(result['ready'])
                self.assertIn(missing, result['missing'])
                self.assertTrue(result['next'])
        self.state = EditPreparation()
        self.assertTrue(self.prepare()['ready'])

    @patch('harness.unit_tests.run_isolated')
    def test_completed_passing_and_failing_baselines_both_unlock(self, run):
        for outcome in (execution(), execution(passed=0,failed=1)):
            run.return_value = outcome
            self.state = EditPreparation()
            self.assertTrue(self.prepare()['ready'])

    @patch('harness.unit_tests.run_isolated')
    def test_unverified_empty_skipped_timeout_and_missing_docker_never_unlock(self, run):
        for outcome in (execution(passed=0,tests_run=0), execution(passed=0,skipped=1),
                        RunResult('timeout',124,True), ThorError('Docker unavailable')):
            with self.subTest(outcome=type(outcome).__name__):
                run.side_effect = outcome if isinstance(outcome,Exception) else None
                run.return_value = outcome
                self.state = EditPreparation()
                result = self.prepare()
                self.assertFalse(result['ready'])
                self.assertIn('baseline_test_run',result['missing'])

    @patch('harness.unit_tests.run_isolated', return_value=execution())
    def test_search_requires_nonempty_hit_and_read_matching_context(self, run):
        self.assertFalse(self.prepare(query='absent search term')['ready'])
        self.observe('search_text',query='def add')
        self.assertTrue(self.state.status(self.tools)['ready'])
        self.state = EditPreparation()
        self.prepare(omit={'app.py'})
        self.observe('read_lines',path='app.py',start_line=3,end_line=3)
        self.assertIn('nonempty_search_and_context_read',self.state.status(self.tools)['missing'])
        self.observe('read_lines',path='app.py',start_line=1,end_line=1)
        self.assertTrue(self.state.status(self.tools)['ready'])

    @patch('harness.unit_tests.run_isolated', return_value=execution())
    def test_full_test_coverage_can_combine_ranges_but_a_gap_stays_locked(self, run):
        self.prepare(omit={'test_app.py'})
        self.observe('read_lines',path='test_app.py',start_line=1,end_line=2)
        self.observe('read_lines',path='test_app.py',start_line=4,end_line=5)
        self.assertEqual(self.state.status(self.tools)['unread_tests'],['test_app.py'])
        self.observe('read_lines',path='test_app.py',start_line=3,end_line=3)
        self.assertTrue(self.state.status(self.tools)['ready'])

    @patch('harness.unit_tests.run_isolated', return_value=execution())
    def test_every_visible_test_file_must_be_read(self, run):
        (self.root / 'test_other.py').write_bytes(TEST.replace(b'TestAdd',b'AnotherTest'))
        self.tools = ToolDispatcher(self.workspace,lambda patch:True)
        self.assertEqual(self.prepare()['unread_tests'],['test_other.py'])
        self.observe('read_file',path='test_other.py')
        self.assertTrue(self.state.status(self.tools)['ready'])

    @patch('harness.unit_tests.run_isolated')
    def test_no_visible_suite_cannot_unlock_or_start_a_container(self, run):
        (self.root/'test_app.py').unlink()
        self.tools = ToolDispatcher(self.workspace,lambda patch:True)
        result = self.prepare()
        self.assertFalse(result['ready'])
        self.assertIn('visible_test_reads',result['missing'])
        self.assertIn('baseline_test_run',result['missing'])
        run.assert_not_called()

    @patch('harness.unit_tests.run_isolated', return_value=execution())
    def test_external_source_change_stales_read_search_and_baseline(self, run):
        self.assertTrue(self.prepare()['ready'])
        self.workspace.path.write_bytes(SOURCE+b'\n# external edit\n')
        result=self.state.status(self.tools)
        self.assertFalse(result['ready'])
        self.assertIn('baseline_test_run',result['missing'])
        self.assertIn('source_read',result['missing'])
        self.observe('read_file',path='app.py')
        self.observe('search_text',query='def add')
        self.observe('run_tests')
        self.assertTrue(self.state.status(self.tools)['ready'])

    @patch('harness.unit_tests.run_isolated', return_value=execution())
    def test_inventory_change_requires_new_discovery_and_baseline(self, run):
        self.assertTrue(self.prepare()['ready'])
        (self.root/'helper.py').write_bytes(b'value=1\n')
        result=self.state.status(self.tools)
        self.assertIn('list_files',result['missing'])
        self.assertIn('baseline_test_run',result['missing'])

    @patch('harness.unit_tests.run_isolated', return_value=execution())
    def test_test_changes_never_reopen_editing_without_restart(self, run):
        self.assertTrue(self.prepare()['ready'])
        (self.root/'test_app.py').write_bytes(TEST+b'# changed\n')
        result=self.state.status(self.tools)
        self.assertFalse(result['ready'])
        self.assertIn('pinned_tests',result['missing'][0])

    @patch('harness.openrouter.urlopen')
    @patch('harness.unit_tests.run_isolated', return_value=execution())
    def test_edit_tools_only_advertised_after_results_arrive_and_same_batch_cannot_bypass(self, run, send):
        sha=self.tools.execute('read_file','{"path":"app.py"}')['sha256']
        args={'path':'app.py','base_sha256':sha,'edits':[{'old_text':'return a + b','new_text':'return a - b'}]}
        send.side_effect=[response(preparation_calls(query='def add')+[call('make_diff',args,'too-soon')]),
                          response([call('make_diff',args,'draft')]),
                          response([call('apply_diff',{'path':'app.py','base_sha256':sha,'proposal_id':'diff-1'},'apply')]),
                          response(content='Done')]
        approve=Mock(return_value=True)
        trace=TraceRecorder()
        result=ToolAgent(self.workspace,OpenRouterClient('fixture','test/model'),approve,trace,max_calls=4,patch_mode='proposal').run('Change the arithmetic behavior')
        self.assertEqual(result.edits_applied,1)
        payloads=[json.loads(c.args[0].data) for c in send.call_args_list]
        self.assertTrue(EDIT_TOOLS.isdisjoint(t['function']['name'] for t in payloads[0]['tools']))
        self.assertTrue(EDIT_TOOLS <= {t['function']['name'] for t in payloads[1]['tools']})
        blocked=json.loads(payloads[1]['messages'][-1]['content'])
        self.assertFalse(blocked['ok'])
        self.assertTrue(blocked['preparation']['ready'])
        self.assertNotIn('test_app.py',json.dumps(payloads[0]['messages']))
        self.assertNotIn('preparation_fixture_marker',json.dumps(payloads[0]['messages']))
        approve.assert_called_once()
        model_spans=[s for s in trace.spans if s.name=='openrouter.chat']
        self.assertFalse(model_spans[0].attributes['thor.edit_preparation']['ready'])
        self.assertTrue(model_spans[1].attributes['thor.edit_preparation']['ready'])

    @patch('harness.openrouter.urlopen')
    @patch('harness.unit_tests.run_isolated', return_value=execution())
    def test_each_new_target_read_must_reach_model_before_editing(self, run, send):
        helper=b'value = 1\n'
        (self.root/'helper.py').write_bytes(helper)
        import hashlib
        args={'path':'helper.py','base_sha256':hashlib.sha256(helper).hexdigest(),
              'diff':replacement_diff('helper.py',helper,[{'old_text':'value = 1','new_text':'value = 2'}])}
        send.side_effect=[response(preparation_calls(query='def add')),
                          response([call('read_file',{'path':'helper.py'},'read-helper'),call('apply_diff',args,'same-batch')]),
                          response([call('apply_diff',args,'later-turn')]),response(content='Done')]
        result=ToolAgent(self.workspace,OpenRouterClient('fixture','test/model'),lambda patch:True,TraceRecorder(),max_calls=4).run('Update a helper')
        self.assertEqual(result.edits_applied,1)
        previous=json.loads(send.call_args_list[2].args[0].data)['messages'][-1]
        self.assertFalse(json.loads(previous['content'])['ok'])
        self.assertEqual((self.root/'helper.py').read_bytes(),b'value = 2\n')

    @patch('harness.openrouter.urlopen')
    @patch('harness.unit_tests.run_isolated', return_value=execution())
    def test_external_change_during_model_request_cannot_use_an_old_baseline(self, run, send):
        (self.root/'helper.py').write_bytes(b'value = 1\n')
        import hashlib
        args={'path':'app.py','base_sha256':hashlib.sha256(SOURCE).hexdigest(),
              'diff':replacement_diff('app.py',SOURCE,[{'old_text':'return a + b','new_text':'return a - b'}])}
        count=0
        def reply(*a,**kw):
            nonlocal count
            count+=1
            if count==1:
                return response(preparation_calls(query='def add'))
            (self.root/'helper.py').write_bytes(b'value = 2\n')
            return response([call('apply_diff',args,'stale-baseline')])
        send.side_effect=reply
        approve=Mock(return_value=True)
        agent=ToolAgent(self.workspace,OpenRouterClient('fixture','test/model'),approve,TraceRecorder(),max_calls=2)
        result=agent.run('Change source after preparation')
        self.assertEqual(result.edits_applied,0)
        self.assertEqual(self.workspace.read(),SOURCE)
        self.assertIn('changed after',json.loads(agent.messages[-1]['content'])['error'])
        approve.assert_not_called()

    @patch('harness.unit_tests.run_isolated')
    def test_original_baseline_survives_edits_and_later_test_runs(self, run):
        run.return_value=execution(passed=0,failed=1)
        self.assertTrue(self.prepare()['ready'])
        original_hashes=dict(self.state.baseline['project_sha256'])
        patch_text=replacement_diff('app.py',SOURCE,[{'old_text':'return a + b','new_text':'return a - b'}])
        run.return_value=execution()
        sha=self.tools.snapshots['app.py']
        import hashlib
        result=self.observe('apply_diff',path='app.py',diff=patch_text,base_sha256=hashlib.sha256(sha).hexdigest())
        self.assertTrue(result['ok'])
        self.assertTrue(self.state.status(self.tools)['ready'])
        self.observe('run_tests')
        self.assertEqual(self.state.baseline['status'],'FAIL')
        self.assertEqual(self.state.baseline['project_sha256'],original_hashes)

    @patch('harness.openrouter.urlopen')
    def test_read_only_work_needs_no_baseline_or_edit_prerequisites(self, send):
        send.side_effect=[response([call('read_file',{'path':'app.py'},'read')]),response(content='Read only')]
        with patch('harness.unit_tests.run_isolated') as isolated:
            result=ToolAgent(self.workspace,OpenRouterClient('fixture','test/model'),lambda patch:True,TraceRecorder(),max_calls=2).run('Read the code')
        self.assertEqual(result.stop_reason,'model finished')
        self.assertEqual(result.edits_applied,0)
        isolated.assert_not_called()

    @patch('harness.openrouter.urlopen')
    def test_model_receives_actual_total_and_remaining_request_budget(self, send):
        send.side_effect=[response([call('read_file',{'path':'app.py'},'read')]),response(content='Read only')]
        trace=TraceRecorder()
        requests=[]
        result=ToolAgent(self.workspace,OpenRouterClient('fixture','test/model'),lambda patch:True,trace,max_calls=2,
                         on_model_request=lambda current,limit:requests.append((current,limit))).run('Read the code')
        self.assertEqual(result.model_calls,2)
        self.assertEqual(requests,[(1,2),(2,2)])
        payloads=[json.loads(c.args[0].data) for c in send.call_args_list]
        self.assertIn('request 1 of 2',payloads[0]['messages'][0]['content'])
        self.assertIn('1 model requests remain',payloads[0]['messages'][0]['content'])
        self.assertIn('request 2 of 2',payloads[1]['messages'][0]['content'])
        self.assertIn('0 model requests remain',payloads[1]['messages'][0]['content'])
        models=[s for s in trace.spans if s.name=='openrouter.chat']
        self.assertEqual([s.attributes['thor.remaining_model_calls'] for s in models],[1,0])
        self.assertIn('request 1 of 2',models[0].attributes['traceloop.entity.input'][0]['content'])
