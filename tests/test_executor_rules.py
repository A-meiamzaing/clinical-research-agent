"""模拟API验证真实发送规则；不联网不使用私钥。"""
import json
import tempfile
import unittest
import shutil
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from agent.integrations.deepseek_executor import execute
from agent.writing import writing_templates as wt

ROOT=Path(__file__).resolve().parents[1]

class ExecutorRuleTests(unittest.TestCase):
    def make_task(self, root, role, phase=None, model=None):
        (root/'配置').mkdir()
        (root/'fake_key.txt').write_text('SYNTHETIC_LOCAL_TOKEN',encoding='utf-8')
        (root/'配置/DeepSeek执行配置.json').write_text(json.dumps(dict(base_url='https://api.deepseek.com',model='deepseek-flash',api_key_file='fake_key.txt')),encoding='utf-8')
        prompt=root/'验证/DeepSeek_harness/prompts'/f'{role}.md'
        prompt.parent.mkdir(parents=True);prompt.write_text('CURRENT_ROLE_RULE',encoding='utf-8')
        for name in [wt.ARGUMENT_RULES,wt.FIGURE_LIBRARY]:
            p=root/name;p.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/name,p)
        catalog=root/'模板/学术写作风格/模板目录.json'
        catalog.write_text('{}',encoding='utf-8')
        task=dict(role=role,evidence_level='SYNTHETIC_SYSTEM_TEST_ONLY',instructions='Synthetic protocol test',inputs={'x':'SYNTHETIC: No clinical data'})
        if phase:task['phase']=phase
        if model:task['model']=model
        path=root/'task.json';path.write_text(json.dumps(task),encoding='utf-8');return path

    def test_figure_final_sends_actual_figure_library_and_current_rules(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);task=self.make_task(root,'executor','figure_final')
            response=dict(choices=[dict(finish_reason='stop',message={'content':'{"status":"PENDING","files":[]}'})])
            with patch('agent.integrations.deepseek_executor.urlopen',return_value=BytesIO(json.dumps(response).encode())) as network:
                execute(root,task)
            payload=json.loads(network.call_args.args[0].data)
            self.assertEqual(payload['model'],'deepseek-flash')
            self.assertIn((ROOT/wt.FIGURE_LIBRARY).read_text(encoding='utf-8'),payload['messages'][0]['content'])
            self.assertIn((ROOT/wt.ARGUMENT_RULES).read_text(encoding='utf-8'),payload['messages'][0]['content'])
            receipt=json.loads((root/'task_调用凭据.json').read_text(encoding='utf-8'))
            self.assertIn(wt.FIGURE_LIBRARY,receipt['rule_sha256'])
            self.assertIn(wt.ARGUMENT_RULES,receipt['rule_sha256'])

    def test_writing_language_and_delivery_send_formal_libraries(self):
        actual_style=wt.load(ROOT,{'main_contribution':'cohort'})
        for role,phase in [('executor','writing'),('language_review',None),('independent_review','delivery')]:
            with self.subTest(role=role,phase=phase),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);task=self.make_task(root,role,phase)
                response=dict(choices=[dict(finish_reason='stop',message={'content':'{"status":"PENDING","files":[]}'})])
                with patch('agent.review.language_audit.load_writing_skills',return_value=[]),patch('agent.writing.writing_templates.load',return_value=actual_style),patch('agent.integrations.deepseek_executor.urlopen',return_value=BytesIO(json.dumps(response).encode())) as network:
                    execute(root,task)
                system=json.loads(network.call_args.args[0].data)['messages'][0]['content']
                for name in [wt.ARGUMENT_LIBRARY,wt.FIGURE_LIBRARY]:
                    self.assertIn((ROOT/name).read_text(encoding='utf-8'),system)
                receipt=json.loads((root/'task_调用凭据.json').read_text(encoding='utf-8'))
                self.assertIn(wt.ARGUMENT_LIBRARY,receipt['rule_sha256'])
                self.assertIn(wt.FIGURE_LIBRARY,receipt['rule_sha256'])

    def test_old_pro_task_cannot_override_current_flash_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);task=self.make_task(root,'executor','figure_final',model='deepseek-v4-pro')
            with patch('agent.integrations.deepseek_executor.urlopen') as network:
                with self.assertRaisesRegex(ValueError,'当前用户配置'):execute(root,task)
            network.assert_not_called()
            self.assertFalse((root/'task_调用凭据.json').exists())

    def test_matrix_writer_actually_receives_reasoning_and_trace_instructions(self):
        from agent.writing.writing_matrix import BUNDLE
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);task=self.make_task(root,'executor','writing')
            shutil.copy2(ROOT/wt.WRITING_REASONING,root/wt.WRITING_REASONING)
            value=json.loads(task.read_text(encoding='utf-8'))
            value['input_files']={'x':dict(path=BUNDLE,data_level='SYNTHETIC')}
            task.write_text(json.dumps(value),encoding='utf-8')
            response=dict(choices=[dict(finish_reason='stop',message={'content':'{"status":"PENDING","files":[]}'})])
            with patch('agent.review.language_audit.load_writing_skills',return_value=[]), \
                    patch('agent.writing.writing_templates.load',return_value={'content':'STYLE','hashes':{}}), \
                    patch('agent.integrations.deepseek_executor.urlopen',return_value=BytesIO(json.dumps(response).encode())) as network:
                execute(root,task)
            system=json.loads(network.call_args.args[0].data)['messages'][0]['content']
            self.assertIn((ROOT/wt.WRITING_REASONING).read_text(encoding='utf-8'),system)
            self.assertIn('方案/稿件证据映射.json',system)
            receipt=json.loads((root/'task_调用凭据.json').read_text(encoding='utf-8'))
            self.assertIn(wt.WRITING_REASONING,receipt['rule_sha256'])

    def test_writer_sends_role_and_verified_skills(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '配置').mkdir()
            (root / 'fake_key.txt').write_text('SYNTHETIC_LOCAL_TOKEN', encoding='utf-8')
            (root / '配置/DeepSeek执行配置.json').write_text(json.dumps({
                'base_url': 'https://api.deepseek.com', 'model': 'deepseek-flash',
                'api_key_file': 'fake_key.txt'}), encoding='utf-8')
            prompt = root / '验证/DeepSeek_harness/prompts/manuscript_writing.md'
            prompt.parent.mkdir(parents=True)
            prompt.write_text('CURRENT_ROLE_RULE', encoding='utf-8')
            extra = root / '规范/选题上下文与意见协商.md'
            extra.parent.mkdir()
            extra.write_text('CURRENT_TOPIC_AND_DISCUSSION_RULE', encoding='utf-8')
            (extra.parent / '科学主线与机制推理.md').write_text('CURRENT_SCIENTIFIC_REASONING_RULE', encoding='utf-8')
            (extra.parent / '审阅重要性与停止条件.md').write_text('CURRENT_REVIEW_FOCUS_RULE',encoding='utf-8')
            (extra.parent / '期刊定位与贡献判断.md').write_text('CURRENT_JOURNAL_CONTRIBUTION_RULE',encoding='utf-8')
            style=root/'模板/学术写作风格/模板目录.json'
            style.parent.mkdir(parents=True);style.write_text('{}',encoding='utf-8')
            task = root / 'task.json'
            task.write_text(json.dumps(dict(role='manuscript_writing',
                evidence_level='SYNTHETIC_SYSTEM_TEST_ONLY', instructions='protocol test',
                inputs={'x': 'SYNTHETIC: no clinical data'})), encoding='utf-8')
            response = dict(id='synthetic-response', choices=[dict(finish_reason='stop',
                message={'content': json.dumps({'status':'PENDING','files':[]})})])
            with patch('agent.review.language_audit.load_writing_skills', return_value=[{
                    'path':'参考代码/写作Skill/mock/SKILL.md','sha256':'synthetic-hash',
                    'content':'VERIFIED_SKILL_TEXT'}]), \
                 patch('agent.writing.writing_templates.load', return_value={'content':'VERIFIED_100_PAPER_STYLE',
                     'hashes':{'模板/学术写作风格/共同写作风格.md':'synthetic-style-hash'}}), \
                 patch('agent.integrations.deepseek_executor.urlopen', return_value=BytesIO(json.dumps(response).encode())) as network:
                execute(root, task)
                payload = json.loads(network.call_args.args[0].data)
                system = payload['messages'][0]['content']
                self.assertIn('CURRENT_ROLE_RULE', system)
                self.assertIn('CURRENT_TOPIC_AND_DISCUSSION_RULE', system)
                self.assertIn('CURRENT_SCIENTIFIC_REASONING_RULE', system)
                self.assertIn('CURRENT_REVIEW_FOCUS_RULE', system)
                self.assertIn('CURRENT_JOURNAL_CONTRIBUTION_RULE',system)
                self.assertIn('VERIFIED_SKILL_TEXT', system)
                self.assertIn('VERIFIED_100_PAPER_STYLE',system)
                self.assertIn('不能事后换主要目标', system)
                self.assertNotIn('SYNTHETIC_LOCAL_TOKEN', system)
                receipt = json.loads((root / 'task_调用凭据.json').read_text(encoding='utf-8'))
                self.assertIn('参考代码/写作Skill/mock/SKILL.md', receipt['rule_sha256'])
                self.assertIn('规范/选题上下文与意见协商.md', receipt['rule_sha256'])
                self.assertIn('规范/科学主线与机制推理.md', receipt['rule_sha256'])
                self.assertIn('规范/审阅重要性与停止条件.md',receipt['rule_sha256'])
                self.assertIn('规范/期刊定位与贡献判断.md',receipt['rule_sha256'])
                self.assertIn('模板/学术写作风格/共同写作风格.md',receipt['rule_sha256'])
