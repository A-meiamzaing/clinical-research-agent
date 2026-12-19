"""合成文件只验证图表证据关卡，不生成图像或科研PASS。"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.visualization.figure_evidence import TOOLS, check_figure_evidence


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')


class FigureEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.skill = self.root / 'fake_skill'
        (self.skill / 'scripts').mkdir(parents=True)
        for name in TOOLS.values():
            (self.skill / 'scripts' / name).write_text('# SYNTHETIC TOOL IDENTITY ONLY', encoding='utf-8')
        self.script = self.put('交付/code/analysis.R', 'tiff("Figure_1.tiff")\nplot(c(1, 2))\ndev.off()\npdf("Figure_1.pdf")\nplot(c(1, 2))\ndev.off()\n')
        self.put('代码/analysis.R', self.script.read_text(encoding='utf-8'))
        self.put('复核/skill应用说明.md', 'SYNTHETIC TEST ONLY. This is not actual plotting, visual inspection or clinical evidence. ' * 2)
        self.put('结果/value.csv', 'x\n1\n')
        self.put('交付/figures/Figure_1.tiff', 'SYNTHETIC NOT AN IMAGE')
        self.put('内部审查/Figure_1.pdf', '%PDF-SYNTHETIC NOT ACTUAL PDF')
        dump(self.root / '复核/图表计划_post.json', {'items': [{'id': 'Figure_1', 'kind': 'figure', 'placement': 'main', 'outputs': ['交付/figures/Figure_1.tiff']}]})
        self.execution = {'script_sha256': sha(self.script), 'exit_code': 0,
            'started_at': '2026-10-30T00:00:00+00:00', 'finished_at': '2026-10-30T00:01:00+00:00',
            'artifact_sha256': {p: sha(self.root/p) for p in ['结果/value.csv', '交付/figures/Figure_1.tiff', '内部审查/Figure_1.pdf']}}
        dump(self.root / '复核/图表运行.json', self.execution)
        self.figure = {'id': 'Figure_1', 'placement': 'main', 'panel_count': 1,
            'plotting_lines': [1, 6], 'pdf': self.bind('内部审查/Figure_1.pdf'),
            'tiff': self.bind('交付/figures/Figure_1.tiff'), 'result_sources': [self.bind('结果/value.csv')],
            'reports': {kind: self.report(kind) for kind in TOOLS},
            'visual_review': {'verdict': 'PASS', 'context_id': 'SYNTHETIC_REVIEWER',
                'reviewer': 'TEST ONLY', 'harness_trace': 'SYNTHETIC NOT ACTUAL TRACE',
                'observation': 'SYNTHETIC STRUCTURE TEST ONLY', 'inspected_panels': [1],
                'reviewed_at': '2026-10-30T00:03:00+00:00',
                'pdf_sha256': sha(self.root/'内部审查/Figure_1.pdf'),
                'tiff_sha256': sha(self.root/'交付/figures/Figure_1.tiff')}}
        self.manifest = {'version': 1, 'skill': 'nature-figure', 'backend': 'R',
            'producer_context_ids': ['SYNTHETIC_AUTHOR'], 'application_note': self.bind('复核/skill应用说明.md'),
            'script': self.bind('交付/code/analysis.R'), 'execution': self.bind('复核/图表运行.json'),
            'figures': [self.figure]}
        self.save()

    def put(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def bind(self, relative):
        return {'path': relative, 'sha256': sha(self.root / relative)}

    def report(self, kind):
        report = {'auditable': True, 'verdict': 'PASS', 'summary': {'ready': True, 'fail': 0, 'warn': 0, 'comparisons': 1},
                  'backend': 'r', 'below_minimum_count': 0, 'minimum_found_pt': 6, 'minimum_required_pt': 5,
                  'warnings': [], 'tolerances': {'alignment_pt': 1.5, 'gutter_pt': 1.5}}
        relative = '内部审查/' + kind + '.json'
        dump(self.root / relative, report)
        receipt = {'tool': TOOLS[kind], 'tool_sha256': sha(self.skill / 'scripts' / TOOLS[kind]),
            'exit_code': 0, 'input_sha256': sha(self.script if kind == 'source' else self.root/'内部审查/Figure_1.pdf'),
            'started_at': '2026-10-30T00:01:00+00:00', 'finished_at': '2026-10-30T00:02:00+00:00',
            'report': self.bind(relative)}
        rel = '内部审查/' + kind + '_receipt.json'
        dump(self.root / rel, receipt)
        return self.bind(rel)

    def save(self):
        dump(self.root/'复核/图表执行证据.json', self.manifest)

    def check(self):
        return check_figure_evidence(self.root, self.skill)

    def test_bound_structure_never_claims_real_execution_or_science(self):
        result = self.check()
        self.assertEqual(result['status'], 'EVIDENCE_BOUND')
        self.assertFalse(result['scientific_acceptance'])
        self.assertFalse(result['actual_execution_authenticated'])

    def test_missing_machine_report_rejected(self):
        (self.root/'内部审查/collision.json').unlink()
        with self.assertRaises(ValueError): self.check()

    def test_revised_pdf_invalidates_binding(self):
        self.put('内部审查/Figure_1.pdf', '%PDF-CHANGED')
        with self.assertRaisesRegex(ValueError, '版本不一致'): self.check()

    def test_official_tool_replaced_rejected(self):
        (self.skill/'scripts/audit_panel_alignment.py').write_text('changed', encoding='utf-8')
        self.figure['panel_count'] = 2
        self.figure['visual_review']['inspected_panels'] = [1, 2]
        self.save()
        with self.assertRaisesRegex(ValueError, '官方工具'): self.check()

    def test_multiplot_needs_alignment(self):
        self.figure['panel_count'] = 2
        self.figure['reports'].pop('alignment')
        self.save()
        with self.assertRaises(ValueError): self.check()

    def test_own_visual_review_rejected(self):
        self.figure['visual_review']['context_id'] = 'SYNTHETIC_AUTHOR'
        self.save()
        with self.assertRaisesRegex(ValueError, '独立视觉'): self.check()

    def test_delivery_different_from_actual_analysis_rejected(self):
        self.put('代码/analysis.R', 'different')
        with self.assertRaisesRegex(ValueError, '同一份'): self.check()

    def test_local_wrapper_functions_are_not_exempt(self):
        self.script.write_text('foo <- function(x) x\n', encoding='utf-8')
        self.put('代码/analysis.R', self.script.read_text())
        self.manifest['script'] = self.bind('交付/code/analysis.R');self.save()
        with self.assertRaisesRegex(ValueError, '禁用构造'): self.check()

    def test_current_official_import_is_accepted_without_authenticating_execution(self):
        old_skill = self.skill
        self.skill = self.root / '.agents/skills/nature-figure'
        (self.skill/'scripts').mkdir(parents=True)
        for name in TOOLS.values():
            (self.skill/'scripts'/name).write_bytes((old_skill/'scripts'/name).read_bytes())
        helper = self.skill/'scripts/panel_alignment.R'
        helper.write_text('# SYNTHETIC ONLY', encoding='utf-8')
        self.script.write_text('source(' + json.dumps(helper.as_posix()) + ')\n' + self.script.read_text(), encoding='utf-8')
        self.put('代码/analysis.R', self.script.read_text())
        self.manifest['script'] = self.bind('交付/code/analysis.R')
        self.execution['script_sha256'] = sha(self.script)
        dump(self.root/'复核/图表运行.json', self.execution)
        self.manifest['execution'] = self.bind('复核/图表运行.json')
        self.figure['plotting_lines'] = [2, 7]
        self.figure['reports']['source'] = self.report('source')
        self.save()
        with patch('agent.review.r_code_review.Path.home', return_value=self.root):
            self.assertEqual(self.check()['status'], 'EVIDENCE_BOUND')
            helper.write_text('# CHANGED SYNTHETIC TOOL', encoding='utf-8')
            # Tool changes must invalidate frozen pre-review fingerprints; this
            # structure check only registers the currently installed helper.
            self.assertEqual(self.check()['status'], 'EVIDENCE_BOUND')

    def test_nonofficial_helper_path_cannot_be_allowed_by_skill_root_override(self):
        helper = self.skill/'scripts/panel_alignment.R'
        helper.write_text('# SYNTHETIC LOCAL REPLACEMENT', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '官方nature-figure'):
            self.check()

    def test_supplement_cannot_be_declared_main(self):
        self.figure['placement'] = 'supplement';self.save()
        with self.assertRaisesRegex(ValueError, '正文与补图'): self.check()

    def test_unreviewed_actual_tiff_rejected(self):
        self.put('交付/figures/Figure_S1.tiff', 'SYNTHETIC')
        with self.assertRaisesRegex(ValueError, '未验收'): self.check()
