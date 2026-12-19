import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError,URLError
from io import BytesIO
from agent.core import lite
from agent.integrations.deepseek_executor import execute


class RequestFailureTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.p=Path(self.tmp.name)
        lite.write(self.p/'配置/项目配置.json',dict(workflow_profile='lite'))
        lite.write(self.p/'配置/DeepSeek执行配置.json',dict(base_url='https://api.deepseek.com',model='deepseek-flash',api_key_file='key.txt'))
        (self.p/'key.txt').write_text('SYNTHETIC_PRIVATE_TOKEN',encoding='utf-8')
        prompt=self.p/'验证/DeepSeek_harness/prompts/orchestrator.md';prompt.parent.mkdir(parents=True)
        prompt.write_text('Synthetic rules',encoding='utf-8')
        self.task=self.p/'task.json';lite.write(self.task,dict(role='orchestrator',instructions='Synthetic only',inputs={'x':'SYNTHETIC: test'}))

    def receipt(self):return lite.read(self.p/'task_调用凭据.json')

    def test_402_recorded_once_and_not_automatically_retried(self):
        with patch('agent.integrations.deepseek_executor.urlopen',side_effect=HTTPError('x',402,'private error',{},None)) as net:
            with self.assertRaises(RuntimeError):execute(self.p,self.task)
            with self.assertRaises(FileExistsError):execute(self.p,self.task)
            self.assertEqual(net.call_count,1)
        value=self.receipt();self.assertEqual(value['status'],'REQUEST_FAILED');self.assertEqual(value['http_status'],402)
        self.assertFalse(value['valid_output_received']);self.assertNotIn('private error',str(value))

    def test_network_failure_records_uncertain_billing(self):
        with patch('agent.integrations.deepseek_executor.urlopen',side_effect=URLError('secret detail')):
            with self.assertRaises(RuntimeError):execute(self.p,self.task)
        self.assertEqual(self.receipt()['failure_kind'],'NETWORK_OR_TIMEOUT')

    def test_truncated_and_invalid_response_have_terminal_status(self):
        response=dict(id='synthetic',choices=[dict(finish_reason='length',message={'content':'{}'})])
        with patch('agent.integrations.deepseek_executor.urlopen',return_value=BytesIO(json.dumps(response).encode())):
            with self.assertRaises(RuntimeError):execute(self.p,self.task)
        self.assertEqual(self.receipt()['status'],'OUTPUT_INCOMPLETE')

    def test_invalid_json_preserves_response(self):
        response=dict(id='synthetic',choices=[dict(finish_reason='stop',message={'content':'broken'})])
        with patch('agent.integrations.deepseek_executor.urlopen',return_value=BytesIO(json.dumps(response).encode())):
            with self.assertRaises(ValueError):execute(self.p,self.task)
        self.assertEqual(self.receipt()['status'],'OUTPUT_INVALID')
        self.assertTrue((self.p/'task_回包.json').exists())

    def test_malformed_envelope_gets_terminal_record(self):
        with patch('agent.integrations.deepseek_executor.urlopen',return_value=BytesIO(b'{}')):
            with self.assertRaises(ValueError):execute(self.p,self.task)
        self.assertEqual(self.receipt()['failure_kind'],'INVALID_RESPONSE_STRUCTURE')

    def test_invalid_artifact_preserves_candidate_and_terminal_record(self):
        response=dict(id='synthetic',choices=[dict(finish_reason='stop',message={'content':'{"status":"PASS","files":[]}'})])
        with patch('agent.integrations.deepseek_executor.urlopen',return_value=BytesIO(json.dumps(response).encode())):
            with self.assertRaises(ValueError):execute(self.p,self.task)
        self.assertEqual(self.receipt()['failure_kind'],'INVALID_ARTIFACT')
        self.assertTrue((self.p/'task_回包.json').exists())
