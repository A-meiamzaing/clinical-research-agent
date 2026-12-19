"""固定合成文献/元数据，不访问真实数据或调用模型。"""
import copy
import tempfile
import json
from io import BytesIO
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.research import topic_context as tc
from agent.core import lite


class TopicContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.materials = []
        for ident, kind, path, content in [
            ('scope', 'user_scope', '资料/选题边界/scope.md', 'Synthetic clinical boundary'),
            ('paper', 'literature', '文献/paper.md', 'Synthetic paper: uncertain clinical question'),
            ('capability', 'capability_summary', '资料/选题能力/summary.json', {
                'domains': ['synthetic domain'], 'measurement_times': ['baseline'],
                'repeat_visits': ['unknown'], 'outcome_linkage': ['unknown'], 'limitations': ['synthetic only']}),
            ('history', 'history', '配置/项目队列.csv', 'project_id,title\nX,Synthetic old question\n'),
            ('dictionary', 'field_dictionary', '资料/字段目录.csv', 'file,column\nsynthetic.csv,x\n'),
            ('template', 'r_template', '参考代码/source.R', 'print("SYNTHETIC ONLY")\n')]:
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, dict):
                lite.write(target, content)
            else:
                target.write_text(content, encoding='utf-8')
            self.materials.append(dict(id=ident, kind=kind, path=path, sha256=tc.sha(target), data_level='PUBLIC'))
        self.spec = self.root / 'spec.json'
        self.draft = dict(question='Synthetic clinical question', clinical_gap='Uncertain evidence',
            competing_explanations='A versus B', data_requirements=['follow-up'], evidence_ids=['paper'])
        self.adopted = dict(brief={k:'Synthetic '+k for k in tc.BRIEF_KEYS}, increment='Additional information',
            overlap_assessment='Compare actual scientific question', decision_reason='Synthetic adoption')

    def prepare(self, stage, **kwargs):
        kinds = tc.KINDS[stage]
        lite.write(self.spec, dict(stage=stage, materials=[m for m in self.materials if m['kind'] in kinds], **kwargs))
        return tc.prepare(self.root, self.spec, self.root / '内部运行/选题' / stage)

    def chain(self):
        first = self.prepare('discovery')
        lite.write(self.root / '内部运行/选题/draft.json', self.draft)
        second = self.prepare('comparison', previous_packet=first['packet'], draft_path='内部运行/选题/draft.json')
        lite.write(self.root / '内部运行/选题/adoption.json', self.adopted)
        third = self.prepare('implementation', previous_packet=second['packet'], adoption_path='内部运行/选题/adoption.json')
        return first, second, third

    def project(self):
        project = self.root / '内部运行/任务/project'
        lite.write(project / '方案/研究简表.json', dict(self.adopted['brief'], topic_context_version=1, producer_context_ids=['author']))
        (project / '代码').mkdir()
        (project / '代码/analysis.R').write_text('print(1)', encoding='utf-8')
        return project

    def test_actual_three_stage_inputs_are_separated(self):
        first, second, third = self.chain()
        discover = tc.read(first['packet'])
        compare = tc.read(second['packet'])
        implement = tc.read(third['packet'])
        self.assertEqual(set(discover['inputs']), {'scope','paper','capability'})
        self.assertEqual(set(compare['inputs']), {'paper','history','dictionary','frozen_draft'})
        self.assertEqual(set(implement['inputs']), {'dictionary','template','adopted_problem'})
        self.assertNotIn('Synthetic old question', str(discover['inputs']))
        self.assertEqual(tc.validate_task(self.root, third['packet'])['stage'], 'implementation')

    def test_template_history_and_dictionary_cannot_enter_discovery(self):
        for item in self.materials[3:]:
            with self.subTest(kind=item['kind']):
                lite.write(self.spec, dict(stage='discovery', materials=self.materials[:3] + [item]))
                with self.assertRaisesRegex(ValueError, '禁止'):
                    tc.prepare(self.root, self.spec, self.root / '内部运行/选题/bad')

    def test_disguised_source_and_private_data_paths_rejected(self):
        for path in ('参考代码/source.R', '../ukbdata.csv', '配置/项目队列.csv'):
            value = copy.deepcopy(self.materials[:3])
            value[1]['path'] = path
            lite.write(self.spec, dict(stage='discovery', materials=value))
            with self.assertRaises(ValueError):
                tc.prepare(self.root, self.spec, self.root / '内部运行/bad')

    def test_capability_cannot_add_old_question_or_numeric_result_fields(self):
        target = self.root / self.materials[2]['path']
        value = tc.read(target)
        value['old_questions'] = ['legacy narrative']
        lite.write(target, value)
        self.materials[2]['sha256'] = tc.sha(target)
        with self.assertRaisesRegex(ValueError, '中性'):
            self.prepare('discovery')

    def test_material_must_be_explicitly_classified_for_external_use(self):
        del self.materials[0]['data_level']
        with self.assertRaisesRegex(ValueError, '显式声明'):
            self.prepare('discovery')

    def test_later_edit_does_not_change_frozen_draft(self):
        _, second, third = self.chain()
        before = tc.read(second['packet'])['inputs']['frozen_draft']
        lite.write(self.root / '内部运行/选题/draft.json', dict(self.draft, question='changed'))
        self.assertEqual(tc.read(second['packet'])['inputs']['frozen_draft'], before)
        tc.validate_task(self.root, third['packet'])

    def test_extra_injected_input_is_rejected_before_model_call(self):
        first = self.prepare('discovery')
        task = tc.read(first['packet'])
        task['inputs']['old'] = 'PUBLIC: prior paper'
        lite.write(first['packet'], task)
        with self.assertRaisesRegex(ValueError, '额外'):
            tc.validate_task(self.root, first['packet'])
        from agent.integrations.deepseek_executor import execute
        with patch('agent.integrations.deepseek_executor.urlopen') as request:
            with self.assertRaises(ValueError):
                execute(self.root, first['packet'])
            request.assert_not_called()

    def test_changed_snapshot_and_previous_packet_are_rejected(self):
        first, _, third = self.chain()
        original = tc.read(first['packet'])
        original['instructions'] += 'inject'
        lite.write(first['packet'], original)
        with self.assertRaisesRegex(ValueError, '版本不符'):
            tc.validate_task(self.root, third['packet'])

    def test_stage_cannot_skip_comparison(self):
        first = self.prepare('discovery')
        lite.write(self.root / '内部运行/选题/adoption.json', self.adopted)
        with self.assertRaisesRegex(ValueError, '顺序'):
            self.prepare('implementation', previous_packet=first['packet'], adoption_path='内部运行/选题/adoption.json')

    def test_bind_and_execution_guard_keep_problem_fixed(self):
        _, _, third = self.chain()
        project = self.project()
        tc.bind(project, self.root, third['packet'])
        checked = tc.check(project, self.root)
        self.assertIn(tc.PROCESS, checked['sources'])
        brief = lite.read(project / '方案/研究简表.json')
        brief['outcome'] = 'Template-driven replacement'
        lite.write(project / '方案/研究简表.json', brief)
        with self.assertRaisesRegex(ValueError, '偏离'):
            lite.prepare_execution(self.root, project)

    def test_pending_and_legacy_projects_are_distinct(self):
        project = self.project()
        lite.write(project / tc.PROCESS, dict(version=1, implementation_packet='',packet_sha256=''))
        with self.assertRaisesRegex(ValueError, '未绑定'):
            tc.check(project, self.root)
        lite.write(project / '方案/研究简表.json', self.adopted['brief'])
        self.assertEqual(tc.check(project, self.root)['status'], 'LEGACY_TOPIC_POLICY')

    def test_existing_packet_and_project_binding_are_not_overwritten(self):
        _, _, third = self.chain()
        with self.assertRaises(FileExistsError):
            self.prepare('discovery')
        project = self.project()
        tc.bind(project, self.root, third['packet'])
        with self.assertRaises(FileExistsError):
            tc.bind(project, self.root, third['packet'])

    def test_actual_model_payload_uses_only_frozen_task_and_two_messages(self):
        first = self.prepare('discovery')
        lite.write(self.root / '配置/项目配置.json', dict(workflow_profile='lite'))
        lite.write(self.root / '配置/DeepSeek执行配置.json', dict(base_url='https://api.deepseek.com',
            model='deepseek-flash', api_key_file='fake-key.txt'))
        (self.root / 'fake-key.txt').write_text('SYNTHETIC_FAKE_LOCAL_TOKEN', encoding='utf-8')
        prompt = self.root / '验证/DeepSeek_harness/prompts/orchestrator.md'
        prompt.parent.mkdir(parents=True)
        prompt.write_text('SYNTHETIC_ROLE', encoding='utf-8')
        from agent.integrations.deepseek_executor import execute
        reply = dict(id='synthetic-response', choices=[dict(finish_reason='stop',
            message=dict(content=json.dumps(dict(status='PENDING', files=[]))))])
        with patch('agent.integrations.deepseek_executor.urlopen', return_value=BytesIO(json.dumps(reply).encode())) as network:
            execute(self.root, first['packet'])
            sent = json.loads(network.call_args.args[0].data)
        self.assertEqual(len(sent['messages']), 2)
        self.assertNotIn('Synthetic old question', sent['messages'][1]['content'])
        self.assertNotIn('SYNTHETIC_FAKE_LOCAL_TOKEN', str(sent['messages']))
        self.assertIn('Synthetic paper', sent['messages'][1]['content'])

