"""合成文件与独立进程测试，不读取UKB原始数据。"""
import json
import tempfile
import unittest
import shutil
from pathlib import Path
from unittest.mock import patch

from agent.analysis import r_execution as rx


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name)
        for directory in ('代码', '方案', '结果', '内部数据'):
            (self.p / directory).mkdir()
        self.script = self.p / '代码/analysis.R'
        self.script.write_text('# @block data\nx <- 1\n# @endblock\n'
                               '# @block model\nx <- 2\n# @endblock\n', encoding='utf-8')
        self.plan = {'version': 1, 'blocks': [
            dict(id='data', depends_on=[], inputs=[], outputs=['内部数据/data.rds'], kind='data', timeout_seconds=30),
            dict(id='model', depends_on=['data'], inputs=['内部数据/data.rds'], outputs=['结果/main.csv'], kind='model', timeout_seconds=30)]}
        self.config = dict(data_root=str(self.p), input_files=[], rscript='SYNTHETIC')
        self.calls = []
        self.validation = patch('agent.analysis.r_preflight.validate_project', return_value={'sources': {}})
        self.validation.start()
        self.addCleanup(self.validation.stop)
        self.runtime = patch.object(rx, 'runtime_identity', return_value='SYNTHETIC_ENV')
        self.runtime.start()
        self.addCleanup(self.runtime.stop)
        self.save()

    def save(self):
        rx.write(self.p / rx.PLAN, self.plan)

    def test_complete_plan_without_human_pre_approval(self):
        plan, code = rx.load_plan(self.p, self.config)
        self.assertEqual(list(code), ['data', 'model'])
        self.assertEqual(len(plan['blocks']), 2)

    def test_no_unmarked_code_or_nested_blocks(self):
        self.script.write_text('x <- 3\n# @block data\nx <- 1\n# @endblock', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '标记外'):
            rx.load_plan(self.p, self.config)

    def test_missing_dependency_rejected(self):
        self.plan['blocks'][1]['depends_on'] = []
        self.save()
        with self.assertRaisesRegex(ValueError, '声明依赖'):
            rx.load_plan(self.p, self.config)

    def test_output_escape_and_repeated_output_rejected(self):
        self.plan['blocks'][0]['outputs'] = ['../escape.csv']
        self.save()
        with self.assertRaises(ValueError):
            rx.load_plan(self.p, self.config)
        self.plan['blocks'][0]['outputs'] = ['结果/main.csv']
        self.plan['blocks'][1]['inputs'] = []
        self.save()
        with self.assertRaises(ValueError):
            rx.load_plan(self.p, self.config)

    def test_missing_budget_rejected(self):
        self.plan['blocks'][0].pop('timeout_seconds')
        self.save()
        with self.assertRaisesRegex(ValueError, '运行预算'):
            rx.load_plan(self.p, self.config)

    def execute(self, fresh=False):
        directory = self.p / '内部运行/执行' / str(len(list((self.p / '内部运行/执行').glob('*'))) if (self.p / '内部运行/执行').exists() else 0)
        directory.mkdir(parents=True)
        return rx.execute_plan(self.p, self.config, directory, fresh=fresh)

    def fake_run(self, rscript, script, project, console, timeout, environment):
        Path(console).write_text('SYNTHETIC ONLY', encoding='utf-8')
        if script.name != 'parse.R':
            name = script.parent.name
            self.calls.append(name)
            block = next(b for b in self.plan['blocks'] if b['id'] == name)
            for output in block['outputs']:
                (self.p / output).write_text(script.read_text(encoding='utf-8'), encoding='utf-8')
        return dict(status='PASS', exit_code=0, elapsed_seconds=0)

    def test_resume_and_fresh_replay(self):
        with patch.object(rx, 'run_script', side_effect=self.fake_run):
            first = self.execute()
            self.assertTrue(first['all_blocks_executed'])
            second = self.execute()
            self.assertEqual(self.calls, ['data', 'model'])
            self.assertFalse(second['all_blocks_executed'])
            self.assertEqual([b['status'] for b in second['blocks']], ['CACHED', 'CACHED'])
            third = self.execute(fresh=True)
            self.assertTrue(third['all_blocks_executed'])
            self.assertEqual(self.calls, ['data', 'model', 'data', 'model'])
            rx.check_result(self.p)

    def test_change_one_branch_does_not_rerun_unchanged_data(self):
        with patch.object(rx, 'run_script', side_effect=self.fake_run):
            self.execute()
            self.script.write_text(self.script.read_text(encoding='utf-8').replace('x <- 2', 'x <- 3'), encoding='utf-8')
            self.execute()
        self.assertEqual(self.calls, ['data', 'model', 'model'])

    def test_failed_block_does_not_lose_successful_upstream(self):
        def fail(*args):
            if args[1].parent.name == 'model':
                return dict(status='TIMEOUT', exit_code=1, elapsed_seconds=0)
            return self.fake_run(*args)
        with patch.object(rx, 'run_script', side_effect=fail):
            with self.assertRaisesRegex(RuntimeError, '超时'):
                self.execute()
        with self.assertRaises(ValueError):
            rx.check_result(self.p)
        with patch.object(rx, 'run_script', side_effect=self.fake_run):
            self.execute()
        self.assertEqual(self.calls, ['data', 'model'])

    def test_tampered_output_invalidates_its_branch(self):
        with patch.object(rx, 'run_script', side_effect=self.fake_run):
            self.execute()
            (self.p / '结果/main.csv').write_text('tampered', encoding='utf-8')
            with self.assertRaises(ValueError):
                rx.check_result(self.p)
            self.execute()
        self.assertEqual(self.calls, ['data', 'model', 'model'])

    def test_exit_zero_without_new_output_does_not_use_old_file(self):
        with patch.object(rx, 'run_script', side_effect=self.fake_run):
            self.execute()
        with patch.object(rx, 'run_script', return_value=dict(status='PASS', exit_code=0)):
            with self.assertRaisesRegex(RuntimeError, '缺少声明产物'):
                self.execute(fresh=True)
        self.assertFalse((self.p / '内部数据/data.rds').exists())
        self.assertTrue(list((self.p / '内部运行/执行').rglob('previous/内部数据/data.rds')))

    def test_syntax_failure_precedes_all_analysis(self):
        with patch.object(rx, 'run_script', return_value=dict(status='FAILED', exit_code=1)) as run:
            with self.assertRaisesRegex(RuntimeError, '语法预检'):
                self.execute()
        self.assertEqual(run.call_count, 1)
        self.assertEqual(self.calls, [])

    def test_initialization_failure_overwrites_old_pass(self):
        with patch.object(rx, 'run_script', side_effect=self.fake_run):
            self.execute()
        self.plan['blocks'][0]['timeout_seconds'] = 0
        self.save()
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(rx.read(self.p / '复核/R分块执行结果.json')['status'], 'FAILED')

    def test_input_change_blocks_review_before_rerun(self):
        source = self.p / '方案/static.txt'
        source.write_text('version1', encoding='utf-8')
        self.plan['blocks'][0]['inputs'] = ['方案/static.txt']
        self.save()
        with patch.object(rx, 'run_script', side_effect=self.fake_run):
            self.execute()
        source.write_text('version2', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '输入内容已改变'):
            rx.check_result(self.p)

    def test_failed_output_validation_never_marks_block_pass(self):
        with patch.object(rx, 'run_script', return_value=dict(status='PASS', exit_code=0)):
            with self.assertRaises(RuntimeError):
                self.execute()
        result = rx.read(self.p / '复核/R分块执行结果.json')
        self.assertEqual(result['blocks'][0]['status'], 'FAILED')

    def test_control_analyze_then_result_review_uses_real_plan_receipt(self):
        from agent.core import lite
        from tests.test_lite import control
        rx.write(self.p / '配置/项目配置.json', dict(self.config, workflow_profile='lite',
                 active_work_mode='research', scientific_execution_enabled=True))
        self.validation.stop()
        rx.write(self.p / '方案/R输入合同.json', {'version': 1, 'files': [{
            'name': 'synthetic', 'format': 'generated', 'encoding': 'UTF-8', 'record_unit': 'test',
            'measurement_time': 'test', 'primary_key': ['id'], 'fields': [dict(
                name='id', type='integer', unit='identifier', coding='synthetic', missing_values=[])]}]})
        rx.write(self.p / '方案/研究简表.json', dict(title='SYNTHETIC', exposure='x', outcome='y',
                 time_zero='test', eligibility='synthetic', main_model='test', producer_context_ids=['author']))
        self.plan['blocks'][1]['outputs'] = ['结果/主要结果汇总.csv']
        self.save()

        def valid_run(*args):
            actual = self.fake_run(*args)
            if args[1].parent.name == 'model':
                (self.p / '结果/主要结果汇总.csv').write_text(
                    'model,term,n,events,hr,lower,upper,p\nM,x,100,20,1.01,0.95,1.08,0.7\n', encoding='utf-8')
            return actual

        with patch.object(control, 'ROOT', self.p), patch.object(control, 'project_root', return_value=self.p), \
                patch.object(rx, 'run_script', side_effect=valid_run):
            original = control.analyze_project('SYNTHETIC')
            packet = lite.prepare_review(self.p, self.p, 'results')
            self.assertIn('复核/R科学执行凭据.json', lite.read(packet['packet'])['input_sha256'])
            self.assertNotIn('复核/R分块执行结果.json', lite.read(packet['packet'])['input_sha256'])
            cached = control.analyze_project('SYNTHETIC')
            self.assertEqual(self.calls, ['data', 'model'])
            rx.write(self.p / '复核/干净复跑.json', dict(
                original_run=Path(original['run_dir']).relative_to(self.p).as_posix(),
                replay_run=Path(cached['run_dir']).relative_to(self.p).as_posix()))
            with self.assertRaisesRegex(ValueError, '缓存复用不是全量干净复跑'):
                lite.check_replay(self.p)
            replay = control.analyze_project('SYNTHETIC', fresh=True)
            value = rx.read(self.p / '复核/干净复跑.json')
            value['replay_run'] = Path(replay['run_dir']).relative_to(self.p).as_posix()
            rx.write(self.p / '复核/干净复跑.json', value)
            self.assertEqual(lite.check_replay(self.p)['status'], 'REPLAY_BOUND')
            (self.p / '内部数据/data.rds').write_text('tampered', encoding='utf-8')
            with self.assertRaises(ValueError):
                lite.prepare_review(self.p, self.p, 'results')

    def test_new_project_initializes_both_new_policies(self):
        from tests.test_lite import control, ROOT
        templates = self.p / '模板/轻量版'
        shutil.copytree(ROOT / '模板/轻量版', templates)
        rx.write(self.p / '配置/项目配置.json', dict(self.config, workflow_profile='lite',
                 active_work_mode='research', scientific_execution_enabled=True))
        (self.p / '配置/项目队列.csv').write_text('project_id,title\nUKB999,SYNTHETIC\n', encoding='utf-8')
        new = self.p / 'new_project'

        def create(*args):
            new.mkdir()
            return new

        with patch.object(control, 'ROOT', self.p), patch.object(control, 'project_root', return_value=new), \
                patch('agent.core.paths.make_output', side_effect=create), patch('agent.core.paths.register_project'):
            control.init_project('UKB999')
        brief = rx.read(new / '方案/研究简表.json')
        self.assertEqual(brief['execution_policy_version'], 2)
        self.assertEqual(brief['writing_policy_version'], 2)
        self.assertEqual(brief['research_quality_version'], 1)
        self.assertEqual(brief['topic_context_version'], 1)
        self.assertEqual(brief['review_policy_version'], 2)
        self.assertEqual(brief['reproduction_policy_version'], 2)
        self.assertEqual(brief['scientific_reasoning_version'], 1)
        self.assertEqual(brief['assembly_policy_version'], 1)
        self.assertTrue((new / '交付/装配清单.json').is_file())
        self.assertTrue((new / '方案/文稿事实.json').is_file())
        self.assertTrue((new / '方案/科学论证.json').is_file())
        self.assertTrue((new / '方案/结果解释.json').is_file())
        self.assertTrue((new / '方案/选题过程.json').is_file())
        self.assertTrue((new / '方案/同行对照.json').is_file())
        self.assertTrue((new / '方案/证据充分性.json').is_file())
        self.assertTrue((new / '方案/证据布局.json').is_file())
        rx.load_plan(new, self.config)

    def test_new_template_and_definition_keep_basic_R_style(self):
        from agent.review.r_code_review import audit_source
        from agent.research.definition_source import compile_definition
        root = Path(__file__).resolve().parents[1]
        source = (root / '模板/轻量版/analysis_分块框架.R').read_text(encoding='utf-8')
        self.assertEqual(audit_source(source)['status'], 'STATIC_OK')
        fragment = compile_definition(dict(version=1, coding_system='ICD-10',
            dot_policy='remove_for_constants_only', primary_codes=['A419'], broad_codes=['A419', 'B377']))
        self.assertEqual(audit_source(fragment)['status'], 'STATIC_OK')

    def test_failed_preflight_never_launches_full_model(self):
        (self.p / '代码/pilot.R').write_text('synthetic', encoding='utf-8')
        self.plan['blocks'][1]['preflight'] = '代码/pilot.R'
        self.save()

        def pilot_fails(*args):
            if args[1].name == 'preflight.R':
                return dict(status='FAILED', exit_code=1)
            return self.fake_run(*args)

        with patch('agent.analysis.r_preflight.prepare_check', return_value=dict(script='stop("synthetic")', sources={}, checks=[])), \
                patch.object(rx, 'run_script', side_effect=pilot_fails):
            with self.assertRaisesRegex(RuntimeError, '未运行该全量模型'):
                self.execute()
        self.assertEqual(self.calls, ['data'])
        self.assertEqual(rx.read(self.p / '复核/R分块执行结果.json')['blocks'][1]['status'], 'PREFLIGHT_FAILED')

    def test_plot_change_does_not_invalidate_scientific_review(self):
        from agent.core import lite
        rx.write(self.p / '配置/项目配置.json', self.config)
        rx.write(self.p / '方案/研究简表.json', {'writing_policy_version': 1})
        rx.write(self.p / '方案/R输入合同.json', {'SYNTHETIC': True})
        self.plan['blocks'].append(dict(id='plot', kind='plot', depends_on=['model'],
            inputs=['结果/main.csv'], outputs=['交付/figures/Figure_1.tiff'], timeout_seconds=30))
        self.script.write_text(self.script.read_text(encoding='utf-8') +
                               '# @block plot\nprint("blue")\n# @endblock\n', encoding='utf-8')
        self.save()
        with patch.object(rx, 'run_script', side_effect=self.fake_run):
            self.execute()
            before = lite.manifest(self.p, root=self.p)
            self.script.write_text(self.script.read_text(encoding='utf-8').replace('blue', 'red'), encoding='utf-8')
            self.execute()
            after = lite.manifest(self.p, root=self.p)
        self.assertEqual(before, after)
        self.assertEqual(self.calls, ['data', 'model', 'plot', 'plot'])

    def test_plot_cannot_hide_models_or_write_scientific_outputs(self):
        self.plan['blocks'][1]['kind'] = 'plot'
        self.save()
        with self.assertRaisesRegex(ValueError, '不能修改科学结果目录'):
            rx.load_plan(self.p, self.config)
        self.plan['blocks'][1]['outputs'] = ['交付/Figure_1.tiff']
        self.script.write_text(self.script.read_text(encoding='utf-8').replace('x <- 2', 'fit <- survival::coxph(x)'), encoding='utf-8')
        self.save()
        with self.assertRaisesRegex(ValueError, '不能拟合统计模型'):
            rx.load_plan(self.p, self.config)


RSCRIPT = Path('C:/Program Files/R/R-4.6.1/bin/Rscript.exe')


@unittest.skipUnless(RSCRIPT.is_file(), 'local R unavailable')
class RealSyntheticExecutionTests(unittest.TestCase):
    def test_timeout_kills_only_the_started_R_process(self):
        import os
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / 'sleep.R'
            script.write_text('Sys.sleep(10)\n', encoding='utf-8')
            result = rx.run_script(RSCRIPT, script, folder, Path(folder) / 'console.txt', 0.1, os.environ.copy())
            self.assertEqual(result['status'], 'TIMEOUT')
            self.assertNotEqual(result['exit_code'], 0)

    def test_real_R_blocks_preflight_resume_and_fresh(self):
        from agent.analysis.r_preflight import CONTRACT
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            (project / '代码').mkdir()
            (project / '方案').mkdir()
            template = Path(__file__).resolve().parents[1] / '模板/轻量版/R技术预检/行政删失_FineGray.R'
            shutil.copy2(template, project / '代码/pilot.R')
            rx.write(project / CONTRACT, {'version': 1, 'files': [{
                'name': 'synthetic-only', 'format': 'generated', 'encoding': 'UTF-8',
                'record_unit': 'synthetic participant', 'measurement_time': 'test', 'primary_key': ['id'],
                'fields': [{'name': 'id', 'type': 'integer', 'unit': 'identifier',
                            'coding': 'synthetic only', 'missing_values': []}]}]})
            source = ('# @block data\nsaveRDS(1:5, "内部数据/data.rds")\n# @endblock\n'
                      '# @block main\nx <- readRDS("内部数据/data.rds")\n'
                      'writeLines(as.character(sum(x)), "结果/main.csv")\n# @endblock\n'
                      '# @block fg\n' + template.read_text(encoding='utf-8') +
                      '\nsaveRDS(coef(diagnostic_fit), "结果/fg.rds")\n# @endblock\n')
            (project / '代码/analysis.R').write_text(source, encoding='utf-8')
            rx.write(project / rx.PLAN, {'version': 1, 'blocks': [
                dict(id='data', kind='data', depends_on=[], inputs=[], outputs=['内部数据/data.rds'], timeout_seconds=30),
                dict(id='main', kind='model', depends_on=['data'], inputs=['内部数据/data.rds'], outputs=['结果/main.csv'], timeout_seconds=30),
                dict(id='fg', kind='finegray', depends_on=['main'], inputs=['结果/main.csv'],
                     outputs=['结果/fg.rds'], timeout_seconds=30, preflight='代码/pilot.R')]})
            config = dict(data_root=folder, input_files=[], rscript=str(RSCRIPT))
            results = []
            for number, fresh in enumerate((False, False, True)):
                directory = project / '内部运行/执行' / str(number)
                directory.mkdir(parents=True)
                results.append(rx.execute_plan(project, config, directory, fresh=fresh))
            self.assertEqual((project / '结果/main.csv').read_text().strip(), '15')
            self.assertTrue(results[0]['all_blocks_executed'])
            self.assertTrue(all(b['status'] == 'CACHED' for b in results[1]['blocks']))
            self.assertFalse(results[1]['all_blocks_executed'])
            self.assertTrue(results[2]['all_blocks_executed'])
            self.assertEqual(results[0]['output_sha256'], results[2]['output_sha256'])
            rx.check_result(project, config)


if __name__ == '__main__':
    unittest.main()
