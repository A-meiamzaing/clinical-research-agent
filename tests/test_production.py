"""执行/写作入口及阶段复用的合成反例，不运行R或调用模型。"""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import ExitStack

from agent.core.workspace import stage_task
from agent.delivery.production import authorize_model_task, check_writing

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('production_control', ROOT / "agent" / "cli.py")
control = importlib.util.module_from_spec(spec)
spec.loader.exec_module(control)


class ProductionTests(unittest.TestCase):
    def setUp(self):
        self.legacy = patch('agent.core.lite.enabled', return_value=False)
        self.legacy.start()
        self.addCleanup(self.legacy.stop)

    def test_renaming_r_script_cannot_bypass_pre_review(self):
        with patch.object(control, 'require_research_mode'), patch.object(control.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'analyze'):
                control.run_r(Path('renamed_model.R'))
            run.assert_not_called()

    def test_no_retroactive_first_analysis_receipt(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            p = Path(directory)
            for folder in ['代码', '方案', '结果']:
                (p / folder).mkdir()
            (p / '代码/analysis.R').write_text('stop("SYNTHETIC")', encoding='utf-8')
            (p / '结果/主要结果汇总.csv').write_text('metric,value\nn,10\n', encoding='utf-8')
            stack.enter_context(patch.object(control, 'require_research_mode'))
            stack.enter_context(patch.object(control, 'project_root', return_value=p))
            for name in ['agent.research.topic_gate.check_topic', 'agent.research.research_design.check_design',
                         'agent.review.methodology_review.check_review', 'agent.visualization.figure_plan.check_plan',
                         'agent.review.r_review_gate.check_code_review']:
                stack.enter_context(patch(name, return_value={'verdict': 'PASS'}))
            stack.enter_context(patch('agent.review.result_value.policy_issues', return_value=[]))
            run = stack.enter_context(patch.object(control, 'run_r'))
            with self.assertRaisesRegex(ValueError, '不能补写'):
                control.analyze_project('UKB999')
            self.assertFalse((p / '复核/首次分析执行记录.json').exists())
            run.assert_not_called()

    def test_writing_requires_real_ledger_before_method_verdict(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch('agent.research.topic_gate.check_topic', return_value={}), \
             patch('agent.research.research_design.check_design', return_value={}), \
             patch('agent.review.methodology_review.check_review') as review:
            with self.assertRaises((ValueError, OSError)):
                check_writing(Path(directory))
            review.assert_not_called()

    def test_model_writer_cannot_skip_project_or_audit_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '配置').mkdir()
            (root / '配置/项目配置.json').write_text(json.dumps({'active_work_mode': 'audit',
                'scientific_execution_enabled': False}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, '仅优化系统'):
                authorize_model_task(root, {'role': 'manuscript_writing', 'inputs': {'x': 'PUBLIC: 文献'}})
            authorize_model_task(root, {'role': 'manuscript_writing',
                'evidence_level': 'SYNTHETIC_SYSTEM_TEST_ONLY', 'inputs': {'x': 'SYNTHETIC: 协议测试'}})

    def test_model_inputs_must_match_current_admitted_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '配置').mkdir()
            (root / '配置/项目配置.json').write_text(json.dumps({
                'active_work_mode': 'research', 'scientific_execution_enabled': True}), encoding='utf-8')
            p = root / 'project'
            (p / '结果').mkdir(parents=True)
            source = p / '结果/summary.csv'
            source.write_text('metric,value\nn,100\n', encoding='utf-8')
            import hashlib
            manifest = {'结果/summary.csv': hashlib.sha256(source.read_bytes()).hexdigest()}
            task = dict(role='manuscript_writing', project_id='UKB999',
                production_input_sha256=manifest,
                input_files={'summary': {'path': '结果/summary.csv', 'data_level': 'AGGREGATE'}},
                inputs={'summary': 'AGGREGATE: ' + source.read_text(encoding='utf-8')})
            with patch('agent.core.paths.project_path', return_value=p), \
                 patch('agent.delivery.production.check_writing', return_value={'input_sha256': manifest}):
                authorize_model_task(root, task)
                task['inputs']['summary'] = 'AGGREGATE: metric,value\nn,999999'
                with self.assertRaisesRegex(ValueError, '源文件不同'):
                    authorize_model_task(root, task)
                task['production_input_sha256'] = {}
                with self.assertRaisesRegex(ValueError, '准入版本'):
                    authorize_model_task(root, task)

    def test_private_input_mapping_never_becomes_model_material(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '配置').mkdir()
            (root / '配置/项目配置.json').write_text(json.dumps({
                'active_work_mode': 'research', 'scientific_execution_enabled': True}), encoding='utf-8')
            p = root / 'project'
            (p / '方案').mkdir(parents=True)
            source = p / '方案/R输入文件映射.json'
            source.write_text('{}', encoding='utf-8')
            manifest = {'方案/R输入文件映射.json': 'synthetic'}
            task = dict(role='manuscript_writing', project_id='UKB999',
                production_input_sha256=manifest,
                input_files={'x': {'path': '方案/R输入文件映射.json', 'data_level': 'PUBLIC'}},
                inputs={'x': 'PUBLIC: {}'})
            with patch('agent.core.paths.project_path', return_value=p), \
                 patch('agent.delivery.production.check_writing', return_value={'input_sha256': manifest}):
                with self.assertRaisesRegex(ValueError, '私有输入映射'):
                    authorize_model_task(root, task)

    def test_same_input_reuses_task_and_new_post_report_does_not_invalidate_pre(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)
            (p / '方案').mkdir()
            (p / '方案/研究方案.md').write_text('SYNTHETIC 初版', encoding='utf-8')
            calls = []
            def prepare(out):
                calls.append(out)
                (p / '复核').mkdir(exist_ok=True)
                (p / '复核/独立研究设计审查.json').write_text('{"verdict":"PENDING"}', encoding='utf-8')
                (out / 'input.json').write_text('{}', encoding='utf-8')
                return {'verdict': 'PENDING'}
            first = stage_task(p, 'design', prepare)
            (p / '复核/普通后审.json').write_text('{}', encoding='utf-8')
            second = stage_task(p, 'design', prepare)
            self.assertTrue(second['reused_task'])
            self.assertEqual(first['output_dir'], second['output_dir'])
            self.assertEqual(len(calls), 1)
            (p / '方案/研究方案.md').write_text('SYNTHETIC 实质修订', encoding='utf-8')
            third = stage_task(p, 'design', prepare)
            self.assertNotEqual(first['output_dir'], third['output_dir'])
            self.assertEqual(len(calls), 2)

    def test_modified_cached_packet_is_not_silently_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)
            def prepare(out):
                (out / 'input.json').write_text('{}', encoding='utf-8')
                return {'verdict': 'PENDING'}
            first = stage_task(p, 'design', prepare)
            (Path(first['output_dir']) / 'input.json').write_text('changed', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, '改变'):
                stage_task(p, 'design', prepare)


if __name__ == '__main__':
    unittest.main()
