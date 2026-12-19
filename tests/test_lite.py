"""纯合成数据验证轻量流程，不执行科研R或联网。"""
from pathlib import Path
from unittest.mock import patch
import importlib.util
import json
import tempfile
import unittest

from agent.core import lite

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('lite_control', ROOT / "agent" / "cli.py")
control = importlib.util.module_from_spec(spec)
spec.loader.exec_module(control)


class LiteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.p = self.root / 'project'
        for folder in ('代码', '方案', '结果', '复核'):
            (self.p / folder).mkdir(parents=True)
        lite.write(self.root / '配置/项目配置.json', {'workflow_profile': 'lite',
                   'active_work_mode': 'research', 'scientific_execution_enabled': True, 'input_files': []})
        self.script = self.p / '代码/analysis.R'
        self.script.write_text('x <- 1\nprint(x)\n', encoding='utf-8')
        lite.write(self.p / '方案/研究简表.json', dict(title='SYNTHETIC', exposure='x', outcome='y',
                   time_zero='baseline', eligibility='synthetic only', main_model='example',
                   producer_context_ids=['author']))
        self.results('1.01', '.95', '1.08', '.7')

    def results(self, estimate, lower, upper, p):
        (self.p / '结果/主要结果汇总.csv').write_text(
            'model,term,n,events,hr,lower,upper,p\nM,x,100,20,' +
            ','.join((estimate, lower, upper, p)) + '\n', encoding='utf-8')

    def sign(self):
        lite.prepare_review(self.root, self.p, 'results')
        decision = self.p / '复核/集中审阅_results.json'
        value = lite.read(decision)
        value.update(verdict='PASS', context_id='reviewer', reviewer='synthetic reviewer',
                     harness_trace='SYNTHETIC TEST ONLY', reviewed_at='2020-01-01T00:00:00+00:00',
                     recommendation='WRITE')
        for item in value['checks'].values():
            item.update(status='PASS', evidence=[{'source': '结果/主要结果汇总.csv',
                                                 'location': 'M,x', 'observation': 'Synthetic test'}])
        lite.write(decision, value)
        return value

    def test_run_without_any_manual_pre_approvals(self):
        with patch.object(control, 'ROOT', self.root), \
             patch.object(control, 'project_root', return_value=self.p), \
             patch.object(control, 'run_r') as run, \
             patch('agent.research.research_design.check_design', side_effect=AssertionError('old gate')):
            value = control.analyze_project('UKB999')
            run.assert_called_once_with(self.script)
            self.assertFalse(value['counts_as_completed_paper'])
            start = lite.read(Path(value['run_dir']) / '开始.json')
            self.assertFalse(start['manual_pre_reviews_required'])
            self.assertTrue((Path(value['run_dir']) / '运行前结果/主要结果汇总.csv').is_file())

    def test_running_pid_console_and_receipt_without_real_R(self):
        config = lite.read(self.root / '配置/项目配置.json')
        config['rscript'] = 'SYNTHETIC_NOT_EXECUTED'
        lite.write(self.root / '配置/项目配置.json', config)
        permit = lite.prepare_execution(self.root, self.p)
        token = control._R_PERMIT.set(permit)
        try:
            with patch.object(control, 'ROOT', self.root), patch.object(control.subprocess, 'Popen') as launch:
                launch.return_value.pid = 12345
                launch.return_value.wait.return_value = 0
                control.run_r(self.script)
                self.assertIn('--vanilla', launch.call_args.args[0])
            result = lite.read(permit['run_dir'] / '执行结果.json')
            self.assertEqual(result['exit_code'], 0)
            self.assertFalse(result['scientific_acceptance'])
            self.assertEqual(lite.read(self.root / '状态/轻量运行状态.json')[str(self.p)]['status'], 'R_FINISHED')
        finally:
            control._R_PERMIT.reset(token)

    def test_small_or_nonsignificant_effect_not_rejected(self):
        result = lite.result_checks(self.p)
        self.assertFalse(result['significance_required'])
        self.assertIsNone(result['effect_size_threshold'])

    def test_wrong_p_and_interval_still_block(self):
        self.results('1.01', '.95', '1.08', '428185')
        with self.assertRaises(ValueError):
            lite.result_checks(self.p)
        self.results('1.01', '1.1', '1.2', '.1')
        with self.assertRaises(ValueError):
            lite.result_checks(self.p)

    def test_result_review_reuses_snapshot_and_does_not_include_other_review_files(self):
        first = lite.prepare_review(self.root, self.p, 'results')
        lite.write(self.p / '复核/旧前审.json', {'verdict': 'REVISE'})
        second = lite.prepare_review(self.root, self.p, 'results')
        self.assertTrue(second['reused'])
        self.assertEqual(first['packet'], second['packet'])
        frozen = Path(first['packet']).parent / 'snapshot/代码/analysis.R'
        before = frozen.read_bytes()
        self.script.write_text('x <- 2\nprint(x)\n', encoding='utf-8')
        self.assertEqual(frozen.read_bytes(), before)
        third = lite.prepare_review(self.root, self.p, 'results')
        self.assertEqual(lite.read(third['packet'])['changed_inputs'], ['代码/analysis.R#analysis'])

    def test_self_review_cannot_pass(self):
        value = self.sign()
        value['context_id'] = 'author'
        lite.write(self.p / '复核/集中审阅_results.json', value)
        with self.assertRaisesRegex(ValueError, '独立上下文'):
            lite.check_review(self.root, self.p, 'results')

    def test_old_result_review_invalid_after_scientific_change(self):
        self.sign()
        self.results('1.02', '.96', '1.09', '.6')
        with self.assertRaisesRegex(ValueError, '输入改变'):
            lite.check_review(self.root, self.p, 'results')

    def test_no_script_change_hidden_by_plotting_area(self):
        self.script.write_text('x <- 1\n# 绘图开始\nprint("blue")\n# 绘图结束\n', encoding='utf-8')
        before = lite.scientific_sha(self.script)
        self.script.write_text('x <- 1\n# 绘图开始\nprint("red")\n# 绘图结束\n', encoding='utf-8')
        self.assertEqual(before, lite.scientific_sha(self.script))
        self.script.write_text('x <- 2\n# 绘图开始\nprint("red")\n# 绘图结束\n', encoding='utf-8')
        self.assertNotEqual(before, lite.scientific_sha(self.script))

    def test_stop_decision_prevents_manuscript_production(self):
        with patch('agent.core.lite.check_review', return_value={'recommendation': 'STOP'}):
            with self.assertRaisesRegex(ValueError, '停止'):
                lite.writing_manifest(self.root, self.p)

    def test_audit_mode_still_prevents_new_analysis(self):
        lite.write(self.root / '配置/项目配置.json', {'workflow_profile': 'lite',
                   'active_work_mode': 'audit', 'scientific_execution_enabled': False})
        with patch.object(control, 'ROOT', self.root), patch.object(control, 'run_r') as run:
            with self.assertRaisesRegex(ValueError, '系统优化'):
                control.analyze_project('UKB999')
            run.assert_not_called()

    def test_replay_cannot_reference_same_execution_twice(self):
        lite.write(self.p / '复核/干净复跑.json', {'original_run': 'x', 'replay_run': 'x'})
        with self.assertRaisesRegex(ValueError, '同一次'):
            lite.check_replay(self.p)

    def test_shifted_baseline_table_rejected_before_publication(self):
        from docx import Document
        from agent.writing.template_contracts import add_named_table
        (self.p / '结果/基线特征汇总.csv').write_text('characteristic,All,Q1\nn,100,50\n', encoding='utf-8')
        delivery = self.p / '交付'
        delivery.mkdir()
        for name in ('cover_letter', 'manuscript'):
            doc = Document()
            doc.add_paragraph('SYNTHETIC verification text. ' * 20)
            if name == 'manuscript':
                add_named_table(doc, [{'characteristic': '100', 'All': '50', 'Q1': 'NA'}],
                                ['characteristic', 'All', 'Q1'])
            doc.save(delivery / (name + '.docx'))
        with patch('agent.core.lite.writing_manifest'), patch('agent.core.lite.check_replay'), patch('agent.core.lite.check_review'):
            with self.assertRaisesRegex(ValueError, '变量标签缺失或数值列错位'):
                lite.validate_delivery(self.root, self.p)

    def test_reference_list_without_actual_citations_cannot_pass(self):
        from docx import Document
        delivery = self.p / '交付'
        (delivery / 'code').mkdir(parents=True)
        (delivery / 'code/analysis.R').write_bytes(self.script.read_bytes())
        for name in ('cover_letter', 'manuscript', '中文稿', 'supplementary_material', '拟投期刊推荐'):
            doc = Document()
            doc.add_paragraph('SYNTHETIC verification text. ' * 20)
            if name == 'manuscript':
                doc.add_paragraph('Synthetic supported claims [1-27].')
                doc.add_paragraph('References')
                for i in range(1, 39):
                    doc.add_paragraph(f'{i}. Synthetic reference, no real publication claimed.')
            doc.save(delivery / (name + '.docx'))
        with patch('agent.core.lite.writing_manifest'), patch('agent.core.lite.check_replay'), patch('agent.core.lite.check_review'):
            with self.assertRaisesRegex(ValueError, '实际引用'):
                lite.validate_delivery(self.root, self.p)


if __name__ == '__main__':
    unittest.main()
