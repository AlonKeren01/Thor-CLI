"""Local UI protocol, subprocess boundaries and cancellation; no inference."""

from http.client import HTTPConnection
from io import StringIO
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from harness.agent import ToolAgent
from harness.errors import ThorError
from harness.openrouter import OpenRouterClient
from harness.ui import LocalServer, RunManager, TAIL_CHARS, command_for, validate_run, update_summary
from harness.ui_worker import run as worker_run
from harness.tracing import TraceRecorder
from harness.workspace import Workspace
from test_milestone3 import call, response

VALUES = {"OPENROUTER_API_KEY":"private-ui-key-fixture", "RESPAN_API_KEY":"private-respan-key-fixture"}


class Process:
    def __init__(self, output='ready\n', code=0):
        self.stdout, self.code = StringIO(output), code

    def wait(self):
        return self.code


class UIFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root/'workspace'
        self.workspace.mkdir()
        (self.workspace/'app.py').write_text('def result():\n return 1\n')
        (self.workspace/'test_app.py').write_text('import unittest\n')
        self.config_patch = patch('harness.ui.settings', return_value=dict(VALUES))
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)

    def spec(self, **changes):
        return {"action":"agent", "workspace":str(self.workspace), "model":"qwen/test", "request":"Change the result",
                "allow_edits":True, **changes}

    def wait_for(self, manager, job):
        until=time.monotonic()+3
        while time.monotonic()<until:
            result=manager.snapshot(job['id'])
            if result['state'] not in ('queued','running','stopping'):
                return result
            time.sleep(.01)
        self.fail('UI worker did not finish')


class RunTests(UIFixture):
    def test_validation_and_fixed_argument_vector(self):
        spec=validate_run(self.spec(request='Text with "quotes"; $(not-a-command)'), VALUES)
        cmd=command_for(spec,self.root/'run')
        self.assertIn('harness.ui_worker',cmd)
        self.assertEqual(cmd[cmd.index('--request')+1],spec['request'])
        self.assertIn('--yes',cmd)
        self.assertIn('--no-respan',cmd)
        self.assertNotIn('--require-search',cmd)
        self.assertEqual(cmd[cmd.index('--max-calls')+1],'20')
        for body in (self.spec(allow_edits=False),self.spec(model='invalid'),self.spec(max_calls=51),self.spec(max_calls=True),
                     self.spec(file='../.env'),self.spec(command='arbitrary shell'),self.spec(request='x'*16385)):
            with self.subTest(body=list(body)),self.assertRaises(ThorError):
                validate_run(body,VALUES)
        with self.assertRaises(ThorError):
            validate_run(self.spec(),{})

    def test_agent_needs_a_visible_suite_but_tests_and_doctor_need_no_keys(self):
        self.assertEqual(validate_run({'action':'doctor'},{})['action'],'doctor')
        self.assertEqual(validate_run({'action':'test','workspace':str(self.workspace)},{})['action'],'test')
        (self.workspace/'test_app.py').unlink()
        with self.assertRaisesRegex(ThorError,'visible'):
            validate_run(self.spec(),VALUES)

    def test_streamed_output_redaction_usage_and_limit_status(self):
        summary={}
        update_summary(summary,'Model request: 3/20')
        self.assertEqual(summary['calls'],'3/20')
        output='private-ui-key-fixture private-respan-key-fixture\nModel calls: 20/20; stopped: model-call limit reached\nEdits applied: 2; unit-test verification: PASS\nTotal output tokens: 123; reported cost: $0.01\n'
        factory=Mock(return_value=Process(output,1))
        manager=RunManager(self.root/'runs',factory)
        job=manager.start(self.spec())
        result=self.wait_for(manager,job)
        self.assertEqual(result['state'],'limit')
        self.assertEqual(result['summary']['verification'],'PASS')
        self.assertEqual(result['summary']['calls'],'20/20')
        self.assertEqual(result['summary']['cost'],'$0.01')
        log=Path(result['log_path']).read_text()
        self.assertNotIn('private-ui-key-fixture',log)
        self.assertNotIn('private-respan-key-fixture',json.dumps(result))
        self.assertIn('[REDACTED]',log)
        self.assertFalse(factory.call_args.kwargs['shell'])
        self.assertNotIn('OPENROUTER_API_KEY',factory.call_args.args[0])
        self.assertEqual(manager.snapshot(job['id'],result['cursor'])['events'],[])
        metadata=(self.root/'runs'/job['id']/'run.json').read_text()
        self.assertNotIn('Change the result',metadata)

    def test_concurrent_run_rejected_and_stop_is_cooperative(self):
        entered,release=threading.Event(),threading.Event()
        self.addCleanup(release.set)
        class BlockingOutput:
            def __iter__(self):
                entered.set()
                release.wait(3)
                yield 'operation complete\n'
            def close(self): pass
        process=Process()
        process.stdout=BlockingOutput()
        manager=RunManager(self.root/'runs',lambda *a,**kw:process)
        job=manager.start({'action':'doctor'})
        self.assertTrue(entered.wait(2))
        with self.assertRaises(RuntimeError): manager.start({'action':'doctor'})
        self.assertEqual(manager.stop(job['id'])['state'],'stopping')
        self.assertTrue((self.root/'runs'/job['id']/'stop').exists())
        release.set()
        self.assertEqual(self.wait_for(manager,job)['state'],'stopped')

    def test_plain_model_answer_is_not_classified_as_failed_tests(self):
        output='Model response:\nA plain answer\nModel calls: 1/20; stopped: model finished\nEdits applied: 0; unit-test verification: NOT RUN\n'
        manager=RunManager(self.root/'runs',lambda *a,**kw:Process(output))
        result=self.wait_for(manager,manager.start(self.spec(request='Tell me a joke')))
        self.assertEqual(result['state'],'answered')
        self.assertEqual(result['summary']['verification'],'NOT RUN')
        self.assertNotIn('tests',result['summary'])

    def test_output_tail_bounded_and_spawn_error_saved(self):
        manager=RunManager(self.root/'runs',lambda *a,**kw:Process('x'*(TAIL_CHARS+100)+'\n'))
        job=manager.start({'action':'doctor'})
        result=self.wait_for(manager,job)
        self.assertLessEqual(sum(len(e['text']) for e in result['events']),TAIL_CHARS)
        manager=RunManager(self.root/'errors',Mock(side_effect=OSError('could not launch')))
        failed=self.wait_for(manager,manager.start({'action':'doctor'}))
        self.assertEqual(failed['state'],'failed')
        self.assertIn('could not launch',Path(failed['log_path']).read_text())


class HTTPTests(UIFixture):
    def setUp(self):
        super().setUp()
        self.factory=Mock(return_value=Process('setup complete\n'))
        self.manager=RunManager(self.root/'runs',self.factory)
        self.server=LocalServer(self.manager,str(self.workspace),0)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.manager.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def request(self,path,method='GET',data=None,headers=None):
        connection=HTTPConnection('127.0.0.1',self.server.server_port,timeout=3)
        body=json.dumps(data) if data is not None else None
        sent={'Content-Type':'application/json',**(headers or {})}
        connection.request(method,path,body,sent)
        result=connection.getresponse()
        payload=result.read()
        info=(result.status,dict(result.getheaders()),payload)
        connection.close()
        return info

    def test_assets_configuration_and_startup_make_no_process_or_key_disclosure(self):
        self.assertEqual(self.server.server_address[0],'127.0.0.1')
        code,headers,html=self.request('/')
        self.assertEqual(code,200)
        self.assertIn(b'run-form',html)
        self.assertIn("frame-ancestors 'none'",headers['Content-Security-Policy'])
        code,_,body=self.request('/api/config')
        config=json.loads(body)
        self.assertEqual(code,200)
        self.assertTrue(config['api_key_configured'])
        self.assertNotIn(VALUES['OPENROUTER_API_KEY'].encode(),body)
        self.assertNotIn(VALUES['RESPAN_API_KEY'].encode(),body)
        self.factory.assert_not_called()
        self.assertEqual(self.request('/app.js')[0],200)

    def test_cross_origin_bad_host_and_missing_token_cannot_run(self):
        self.assertEqual(self.request('/api/config',headers={'Origin':'https://evil.invalid'})[0],403)
        self.assertEqual(self.request('/api/config',headers={'Host':'evil.invalid'})[0],403)
        self.assertEqual(self.request('/api/runs','POST',{'action':'doctor'})[0],403)
        self.assertEqual(self.request('/api/runs','POST',{'action':'doctor'},{'X-Thor-Token':'\u00ff'})[0],403)
        token={'X-Thor-Token':self.server.token,'Origin':'https://evil.invalid'}
        self.assertEqual(self.request('/api/runs','POST',{'action':'doctor'},token)[0],403)
        self.factory.assert_not_called()

    def test_whitelisted_assets_paths_and_json_only(self):
        for path in ('/.env','/../.env','/harness/config.py','/api/runs/invalid'):
            self.assertEqual(self.request(path)[0],404)
        headers={'X-Thor-Token':self.server.token,'Content-Type':'text/plain'}
        self.assertEqual(self.request('/api/runs','POST',{'action':'doctor'},headers)[0],415)

    def test_job_start_poll_and_recent_runs(self):
        headers={'X-Thor-Token':self.server.token}
        code,_,body=self.request('/api/runs','POST',{'action':'doctor'},headers)
        self.assertEqual(code,202)
        job=json.loads(body)
        self.wait_for(self.manager,job)
        code,_,body=self.request('/api/runs/'+job['id'],headers=headers)
        self.assertEqual(code,200)
        self.assertIn('setup complete',json.dumps(json.loads(body)['events']))
        self.assertEqual(json.loads(self.request('/api/runs',headers=headers)[2])['runs'][0]['id'],job['id'])


class CancellationTests(UIFixture):
    @patch('harness.openrouter.urlopen')
    def test_plain_answer_without_tools_is_allowed_when_search_not_forced(self,send):
        send.return_value=response(content='A simple answer')
        result=ToolAgent(Workspace(str(self.workspace)),OpenRouterClient('fixture','test/model'),lambda p:True,
                         TraceRecorder()).run('Tell me a joke')
        self.assertEqual((result.stop_reason,result.verification,result.edits_applied),('model finished','NOT RUN',0))
        self.assertEqual(send.call_count,1)

    @patch('harness.openrouter.urlopen')
    def test_stop_before_first_request_spends_no_calls(self,send):
        result=ToolAgent(Workspace(str(self.workspace)),OpenRouterClient('fixture','test/model'),lambda p:True,
                         TraceRecorder(),cancel_requested=lambda:True).run('Read code')
        self.assertEqual(result.model_calls,0)
        self.assertEqual(result.stop_reason,'interrupted by user')
        send.assert_not_called()

    @patch('harness.openrouter.urlopen')
    def test_stop_after_inflight_reply_executes_no_tools_or_more_requests(self,send):
        cancelled=[False]
        def reply(*a,**kw):
            cancelled[0]=True
            return response([call('list_files',{},'list')])
        send.side_effect=reply
        result=ToolAgent(Workspace(str(self.workspace)),OpenRouterClient('fixture','test/model'),lambda p:True,
                         TraceRecorder(),cancel_requested=lambda:cancelled[0]).run('Read code')
        self.assertEqual((result.model_calls,result.tool_calls),(1,0))
        self.assertEqual(result.stop_reason,'interrupted by user')
        self.assertEqual(send.call_count,1)

    @patch('harness.ui_worker.main')
    def test_worker_cancel_file_prevents_start(self,main):
        stop=self.root/'stop'
        stop.touch()
        with patch('sys.argv',['worker','--cancel-file',str(stop),'--','agent']):
            self.assertEqual(worker_run(),130)
        main.assert_not_called()

    @patch('harness.ui_worker.main')
    @patch('harness.ui_worker.subprocess.run',side_effect=OSError('Docker unavailable'))
    def test_worker_checks_docker_before_any_inference(self,docker,main):
        with patch('sys.argv',['worker','--cancel-file',str(self.root/'stop'),'--','agent']):
            self.assertEqual(worker_run(),1)
        main.assert_not_called()
