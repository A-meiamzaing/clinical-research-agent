from pathlib import Path
import json
import shutil
import subprocess
import tempfile
import unittest

from agent.analysis import r_preflight as pre

ROOT = Path(__file__).resolve().parents[1]
RSCRIPT = Path('C:/Program Files/R/R-4.6.1/bin/Rscript.exe')
TEMPLATES = ROOT / '模板/轻量版/R技术预检'


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name)
        (self.p / '方案').mkdir()
        (self.p / '代码').mkdir()
        self.contract = {'version': 1, 'files': [{'name': 'synthetic.csv', 'format': 'csv',
            'encoding': 'UTF-8', 'record_unit': 'participant', 'measurement_time': 'baseline',
            'primary_key': ['id'], 'fields': [{'name': 'id', 'type': 'integer',
            'unit': 'identifier', 'coding': 'positive integer', 'missing_values': []}]}]}
        self.save()
        self.block = {'id': 'fg', 'kind': 'finegray', 'preflight': '代码/pilot.R'}
        shutil.copy2(TEMPLATES / '行政删失_FineGray.R', self.p / '代码/pilot.R')

    def save(self):
        (self.p / pre.CONTRACT).write_text(json.dumps(self.contract), encoding='utf-8')

    def test_contract_is_metadata_only(self):
        checked = pre.validate_contract(self.p)
        self.assertFalse(checked['data_values_checked'])
        self.assertFalse(checked['scientific_acceptance'])

    def test_unknown_primary_key_and_missing_date_format_fail(self):
        self.contract['files'][0]['primary_key'] = ['absent']
        self.save()
        with self.assertRaisesRegex(ValueError, '主键'):
            pre.validate_contract(self.p)
        self.contract['files'][0]['primary_key'] = ['id']
        self.contract['files'][0]['fields'][0]['type'] = 'date'
        self.save()
        with self.assertRaisesRegex(ValueError, 'date_format'):
            pre.validate_contract(self.p)

    def test_expensive_block_needs_actual_script(self):
        with self.assertRaisesRegex(ValueError, '实际R预检'):
            pre.validate_project(self.p, {'blocks': [{'id': 'fg', 'kind': 'finegray'}]})

    def test_model_label_cannot_skip_detected_finegray(self):
        for call in ('survival::finegray(x)', 'cmprsk::crr(x)', 'riskRegression::FGR(x)'):
            with self.subTest(call=call), self.assertRaisesRegex(ValueError, '实际R预检'):
                pre.validate_project(self.p, {'blocks': [{'id': 'fg', 'kind': 'model'}]},
                                     codes={'fg': call})
        checked = pre.validate_project(self.p, {'blocks': [{'id': 'fg', 'kind': 'model'}]},
                                      codes={'fg': '# finegray(x)\nprint("crr(x)")'})
        self.assertEqual(checked['expensive_blocks'], [])

    def test_sources_bind_contract_script_and_block_code(self):
        a = pre.prepare_check(self.p, self.block, 'main code')
        b = pre.prepare_check(self.p, self.block, 'changed code')
        self.assertNotEqual(a['sources']['block_code'], b['sources']['block_code'])
        self.assertIn(pre.CONTRACT, a['sources'])
        self.assertLess(a['script'].index('diagnostic_rank <-'),
                        a['script'].index('diagnostic_fg <-'))

    def test_json_pass_is_not_a_diagnostic(self):
        (self.p / '代码/pilot.R').write_text('print("PASS")', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '唯一'):
            pre.prepare_check(self.p, self.block, '')

    def test_fit_cannot_precede_rank_check(self):
        path = self.p / '代码/pilot.R'
        text = path.read_text(encoding='utf-8')
        path.write_text('bad <- crr(x)\n' + text, encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '矩阵秩'):
            pre.prepare_check(self.p, self.block, '')

    def test_path_escape_fails(self):
        with self.assertRaisesRegex(ValueError, '缺失或越界'):
            pre.prepare_check(self.p, {**self.block, 'preflight': '../outside.R'}, '')

    @unittest.skipUnless(RSCRIPT.is_file(), 'local R unavailable')
    def test_real_synthetic_models_and_rank_counterexample(self):
        for template in ('行政删失_FineGray.R', '提前删失_FineGray.R'):
            with self.subTest(template=template):
                shutil.copy2(TEMPLATES / template, self.p / '代码/pilot.R')
                prepared = pre.prepare_check(self.p, self.block, 'SYNTHETIC')
                script = self.p / 'generated.R'
                script.write_text(prepared['script'], encoding='utf-8')
                result = subprocess.run([str(RSCRIPT), '--vanilla', str(script)],
                    capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
                self.assertIn(b'TECHNICAL_PREFLIGHT_COMPLETED', result.stdout)
        # 与本题未知类别共线对应的技术反例，须在拟合前中止。
        path = self.p / '代码/pilot.R'
        text = path.read_text(encoding='utf-8').replace('diagnostic_formula <- ~ x + group',
            'diagnostic_data$x_copy <- diagnostic_data$x\ndiagnostic_formula <- ~ x + x_copy + group')
        path.write_text(text, encoding='utf-8')
        script.write_text(pre.prepare_check(self.p, self.block, 'SYNTHETIC')['script'], encoding='utf-8')
        result = subprocess.run([str(RSCRIPT), '--vanilla', str(script)],
                                capture_output=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(b'TECHNICAL_PREFLIGHT_COMPLETED', result.stdout)


if __name__ == '__main__':
    unittest.main()
