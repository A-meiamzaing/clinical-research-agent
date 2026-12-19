"""Claude Code执行适配器边界；全部离线，不构成真实模型验证。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.integrations import claude_code_executor as cc


class FakeRun:
    def __init__(self, payload, returncode=0):
        self.payload = payload
        self.returncode = returncode
        self.stdout = json.dumps(payload, ensure_ascii=False) if not isinstance(payload, str) else payload
        self.stderr = ''

    def __call__(self, *args, **kwargs):
        FakeRun.last = (args, kwargs)
        return self


def task(inputs=None, frozen=None):
    return {
        'task_id': 'T1', 'role': 'independent_review', 'phase': 'results',
        'instructions': 'review the frozen materials',
        'inputs': inputs or {'结果/a.csv': 'AGGREGATE: a,b\n1,2'},
        'input_text_sha256': frozen or {},
    }


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / '内部运行').mkdir()
        (self.root / '配置').mkdir()
        (self.root / '配置/项目配置.json').write_text(json.dumps({
            'workflow_profile': 'lite', 'active_work_mode': 'audit',
            'scientific_execution_enabled': False}), encoding='utf-8')
        self.pkt = self.root / '内部运行/task.json'
        self.pkt.write_text(json.dumps(task(), ensure_ascii=False), encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def _valid_cli(self):
        return {
            'type': 'result', 'is_error': False, 'stop_reason': 'end_turn',
            'session_id': 'sess-1', 'num_turns': 1, 'total_cost_usd': 0.01,
            'usage': {'input_tokens': 10, 'output_tokens': 20},
            'modelUsage': {'deepseek-v4-flash': {'inputTokens': 10, 'outputTokens': 20}},
            'result': json.dumps({'verdict': 'REVISE', 'summary': 'x',
                                  'checks': {'code': {'status': 'REVISE', 'evidence': []}},
                                  'blocking_findings': [], 'recommendation': 'HOLD',
                                  'advisory_notes': []}),
        }

    def test_rejects_private_input(self):
        p = self.root / '内部运行/private.json'
        p.write_text(json.dumps(task({'x': 'PRIVATE: eid 1'})))
        with self.assertRaises(ValueError):
            cc.execute(self.root, p)

    def test_rejects_changed_frozen_input(self):
        t = task(frozen={'结果/a.csv': '0' * 64})
        p = self.root / '内部运行/changed.json'
        p.write_text(json.dumps(t, ensure_ascii=False), encoding='utf-8')
        with patch('agent.delivery.production.authorize_model_task'):
            with self.assertRaisesRegex(ValueError, '冻结后改变'):
                cc.execute(self.root, p)

    def test_no_tool_fresh_context_flags_and_usage(self):
        run = FakeRun(self._valid_cli())
        with patch('agent.delivery.production.authorize_model_task'), \
                patch('agent.integrations.claude_code_executor.shutil.which', return_value='/fake/claude'), \
                patch('agent.integrations.claude_code_executor.subprocess.run', run):
            out = cc.execute(self.root, self.pkt)
        command = FakeRun.last[0][0]
        self.assertIn('--bare', command)
        self.assertIn('--no-session-persistence', command)
        self.assertIn('--disallowedTools', command)
        self.assertIn('-p', command)
        env = FakeRun.last[1]['env']
        self.assertNotIn('CLAUDECODE', env)
        self.assertTrue(out['valid_output_received'])
        receipt = json.loads((self.pkt.parent / '任务_调用凭据.json').read_text(encoding='utf-8'))
        self.assertEqual(receipt['model_actual'], ['deepseek-v4-flash'])
        self.assertEqual(receipt['usage']['output_tokens'], 20)
        self.assertEqual(receipt['provider_response_id'], 'unknown')

    def test_structured_output_accepted(self):
        payload = self._valid_cli()
        payload['stop_reason'] = 'tool_use'
        payload['structured_output'] = {'verdict': 'PASS', 'summary': 'ok',
                                        'blocking_findings': [], 'recommendation': 'WRITE'}
        with patch('agent.delivery.production.authorize_model_task'),                 patch('agent.integrations.claude_code_executor.shutil.which', return_value='/fake/claude'),                 patch('agent.integrations.claude_code_executor.subprocess.run', FakeRun(payload)):
            out = cc.execute(self.root, self.pkt)
        self.assertTrue(out['valid_output_received'])
        receipt = json.loads((self.pkt.parent / '任务_调用凭据.json').read_text(encoding='utf-8'))
        self.assertTrue(receipt['structured_output_used'])

    def test_tool_use_without_structured_rejected(self):
        payload = self._valid_cli()
        payload['stop_reason'] = 'tool_use'
        with patch('agent.delivery.production.authorize_model_task'),                 patch('agent.integrations.claude_code_executor.shutil.which', return_value='/fake/claude'),                 patch('agent.integrations.claude_code_executor.subprocess.run', FakeRun(payload)):
            with self.assertRaises(RuntimeError):
                cc.execute(self.root, self.pkt)

    def test_truncated_output_not_accepted(self):
        payload = self._valid_cli()
        payload['stop_reason'] = 'max_tokens'
        with patch('agent.delivery.production.authorize_model_task'), \
                patch('agent.integrations.claude_code_executor.shutil.which', return_value='/fake/claude'), \
                patch('agent.integrations.claude_code_executor.subprocess.run', FakeRun(payload)):
            with self.assertRaises(RuntimeError):
                cc.execute(self.root, self.pkt)
        self.assertFalse((self.pkt.parent / '任务_回包.json').read_text(encoding='utf-8').find('VALID_OUTPUT') >= 0)

    def test_illegal_candidate_path_rejected(self):
        payload = self._valid_cli()
        result = json.loads(payload['result'])
        result['files'] = [{'path': '../outside.txt', 'content': 'x'}]
        payload['result'] = json.dumps(result)
        with patch('agent.delivery.production.authorize_model_task'), \
                patch('agent.integrations.claude_code_executor.shutil.which', return_value='/fake/claude'), \
                patch('agent.integrations.claude_code_executor.subprocess.run', FakeRun(payload)):
            with self.assertRaises(ValueError):
                cc.execute(self.root, self.pkt)

    def test_apply_review_does_not_self_sign(self):
        project = self.root / 'proj'
        (project / '复核').mkdir(parents=True)
        (project / '复核/集中审阅_results.json').write_text(json.dumps({'phase': 'results'}), encoding='utf-8')
        t = task()
        t['project_path'] = str(project)
        p = self.root / '内部运行/review.json'
        p.write_text(json.dumps(t, ensure_ascii=False), encoding='utf-8')
        receipt = {'session_id': 'sess-1', 'model_actual': ['deepseek-v4-flash'],
                   'usage': {}, 'modelUsage': {}}
        result = {'verdict': 'REVISE', 'summary': 'x',
                  'checks': {'code': {'status': 'REVISE', 'evidence': []}},
                  'blocking_findings': [{'id': 'F1'}], 'recommendation': 'HOLD',
                  'advisory_notes': [], 'scientific_acceptance': True}
        cc._apply_review(self.root, p, receipt, result)
        saved = json.loads((project / '复核/集中审阅_results.json').read_text(encoding='utf-8'))
        self.assertFalse(saved['scientific_acceptance'])
        self.assertEqual(saved['verdict'], 'REVISE')
        self.assertTrue(saved['reviewer'].startswith('claude-code:'))


if __name__ == '__main__':
    unittest.main()
