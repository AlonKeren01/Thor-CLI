"""Explicit Docker checks for sibling imports and two-module native edits.

Run: python -m unittest discover -s tests -p docker_multifile_smoke.py -v
No real model requests or trace uploads.
"""

import difflib
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from harness.agent import ToolAgent
from harness.model_comparison import git_bytes
from harness.openrouter import OpenRouterClient
from harness.runner import run_program
from harness.tracing import TraceRecorder
from harness.workspace import Workspace
from test_milestone3 import call, response

ROOT = Path(__file__).resolve().parent.parent


class MultiFileDockerTests(unittest.TestCase):
    @patch('harness.openrouter.urlopen')
    def test_actual_division_task_via_generated_proposals(self, send):
        # Keep the repair fixture at its failing pre-division revision even
        # after the verified live result is promoted into the current demo.
        originals = {name:git_bytes(ROOT,'show','5584772:demo/'+name)
                     for name in ('app.py','operations.py','test_app.py')}
        division_tests = (ROOT/'tests/fixtures/division_suite.py').read_bytes()
        arithmetic = '\n\ndef compute_quotient(left: int = LEFT_OPERAND, right: int = RIGHT_OPERAND) -> int:\n    if right == 0:\n        raise ValueError("division by zero")\n    return left // right\n'
        option_anchor = '    parser.add_argument("operands", metavar="N", nargs="*", type=int)\n'
        division_branch = '    elif args.divide:\n        try:\n            result = compute_quotient(left, right)\n        except ValueError as error:\n            parser.error(str(error))\n'
        app_edits = [dict(old_text='    compute_product,\n',new_text='    compute_product,\n    compute_quotient,\n'),
                     dict(old_text=option_anchor,new_text='    operation.add_argument("--divide", action="store_true", help="integer division")\n'+option_anchor),
                     dict(old_text='    elif args.subtract:\n',new_text=division_branch+'    elif args.subtract:\n')]
        with tempfile.TemporaryDirectory() as folder:
            for name,data in {**originals,'test_division.py':division_tests}.items():
                Path(folder,name).write_bytes(data)
            hashes={name:hashlib.sha256(data).hexdigest() for name,data in originals.items()}
            send.side_effect = [response([call('list_files',{},'list')]),
                response([call('read_file',{'path':name},'read-'+name) for name in originals]
                         + [call('read_file',{'path':'test_division.py'},'spec'),call('search_text',{'query':'compute_difference'},'find'),call('run_tests',{},'before')]),
                response([call('make_diff',dict(path='operations.py',base_sha256=hashes['operations.py'],edits=[dict(old_text='    return left - right\n',new_text='    return left - right\n'+arithmetic)]),'propose-ops'),
                          call('make_diff',dict(path='app.py',base_sha256=hashes['app.py'],edits=app_edits),'propose-cli')]),
                response([call('apply_diff',dict(path='operations.py',base_sha256=hashes['operations.py'],proposal_id='diff-1'),'apply-ops'),
                          call('apply_diff',dict(path='app.py',base_sha256=hashes['app.py'],proposal_id='diff-2'),'apply-cli')]),
                response(content='All eighteen tests pass after both changes.')]
            agent = ToolAgent(Workspace(folder), OpenRouterClient('fixture-only','test/model'),lambda p:True,
                              TraceRecorder(),max_calls=5,require_search=True,patch_mode='proposal')
            result=agent.run((ROOT/'docs/requests/integer-division.txt').read_text(encoding='utf-8'))
            self.assertEqual((result.edits_applied,result.verification,result.stop_reason),(2,'PASS','model finished'),agent.dispatcher.last_tests)
            self.assertEqual(agent.dispatcher.last_tests['passed'],18)
            applied = [json.loads(message['content'])['tests'] for message in json.loads(send.call_args_list[4].args[0].data)['messages'][-2:]]
            self.assertEqual([r['status'] for r in applied], ['FAIL', 'PASS'])
            self.assertEqual([r['passed'] for r in applied], [13, 18])
            self.assertEqual(applied[0]['test_sha256'], applied[1]['test_sha256'])
            self.assertEqual(Path(folder,'test_app.py').read_bytes(), originals['test_app.py'])
            self.assertEqual(Path(folder,'test_division.py').read_bytes(),division_tests)
            self.assertNotEqual(Path(folder,'app.py').read_bytes(),originals['app.py'])
            self.assertNotEqual(Path(folder,'operations.py').read_bytes(),originals['operations.py'])
            check=run_program(Workspace(folder),['-17','5','--divide'])
            self.assertEqual((check.exit_code,check.output),(0,'-4\n'))

    def test_current_calculator_runs_with_sibling_module(self):
        workspace = Workspace(str(ROOT / 'demo'))
        for args, expected in (([], '33\n'), (['9', '4'], '13\n'),
                               (['9', '4', '--multiply'], '36\n'), (['9', '4', '--subtract'], '5\n')):
            result = run_program(workspace, args)
            self.assertEqual((result.exit_code, result.output), (0, expected))

    @patch('harness.openrouter.urlopen')
    def test_two_modules_edit_and_same_suite_reruns_after_each(self, send):
        app = 'from operations import value\ndef main():\n    return f"value={value()}"\n'
        operations = 'def value():\n    return 1\n'
        changed = {'app.py': app.replace('value={', 'result={'),
                   'operations.py': operations.replace('return 1', 'return 2')}
        originals = {'app.py': app, 'operations.py': operations}
        tests = 'import unittest\nimport app\nclass ResultTest(unittest.TestCase):\n    def test_result(self):\n        self.assertEqual(app.main(), "result=2")\n'
        with tempfile.TemporaryDirectory() as folder:
            for name, text in {**originals, 'test_app.py': tests}.items():
                Path(folder, name).write_bytes(text.encode())
            edits = [call('apply_diff', dict(path=name, base_sha256=hashlib.sha256(originals[name].encode()).hexdigest(),
                         diff=''.join(difflib.unified_diff(originals[name].splitlines(True), changed[name].splitlines(True),
                                                           fromfile='a/' + name, tofile='b/' + name))), name)
                     for name in ('operations.py', 'app.py')]
            send.side_effect = [response([call('read_file', {'path':name}, 'read-' + name) for name in originals]
                                         + [call('list_files', {}, 'list'), call('read_file', {'path':'test_app.py'}, 'spec'),
                                            call('search_text', {'query':'value'}, 'find-code'), call('run_tests', {}, 'baseline')]),
                                response(edits), response(content='Both modules updated and the full suite passed.')]
            agent = ToolAgent(Workspace(folder), OpenRouterClient('fixture-only', 'test/model'), lambda p: True, TraceRecorder(), max_calls=3, require_search=True)
            result = agent.run('Print the result label and value expected by the visible tests.')
            self.assertEqual((result.edits_applied, result.verification, result.stop_reason), (2, 'PASS', 'model finished'), agent.dispatcher.last_tests)
            results = [json.loads(message['content'])['tests'] for message in json.loads(send.call_args_list[2].args[0].data)['messages'][-2:]]
            self.assertEqual([r['status'] for r in results], ['FAIL', 'PASS'])
            self.assertEqual(results[0]['test_sha256'], results[1]['test_sha256'])
            self.assertEqual(Path(folder, 'test_app.py').read_bytes(), tests.encode())


if __name__ == '__main__':
    unittest.main()
