import json
import hashlib
import tempfile
import struct
import unittest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.visualization.figure_plan import prepare, check_plan, manifest, issues


class FigurePlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name)
        (self.p / '方案').mkdir()
        (self.p / '结果').mkdir()
        (self.p / '结果/a.csv').write_text('x,y\n1,2', encoding='utf-8')
        self.item = dict(id='Figure_1', kind='figure', placement='main', question='主要估计是什么',
                         claim='保留全区间', sources=['结果/a.csv'], panels=['a:主效应及区间'],
                         placement_reason='中心问题', legend_statistics='n、单位、95%CI、模型与参照',
                         export_contract='R，183mm，600dpi TIFF', redundancy_reason='唯一主效应图')
        self.plan = dict(backend='R', items=[self.item])
        self.save()

    def save(self, phase="pre"):
        path = self.p / ("方案/图表计划.json" if phase == "pre" else "复核/图表计划_post.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        if phase == "post":
            self.plan['pre_plan_sha256'] = hashlib.sha256((self.p / '方案/图表计划.json').read_bytes()).hexdigest()
        path.write_text(json.dumps(self.plan), encoding='utf-8')

    def approve(self, phase):
        r = prepare(self.p, self.p, self.p / phase, phase)
        path = Path(r['decision_file'])
        v = json.loads(path.read_text(encoding='utf-8'))
        v.update(verdict='PASS', reviewer='independent-test-reviewer', reviewed_at='2026-10-31', evidence=['test evidence'])
        v['content_review'] = {k: 'independent test evidence' for k in ('main_vs_supplement', 'panel_claims', 'source_consistency', 'numbering', 'legend_statistics', 'final_size_visual', 'tables_three_line')}
        path.write_text(json.dumps(v), encoding='utf-8')

    def test_main_and_supplement_are_planned(self):
        self.plan['items'].append(dict(self.item, id='Table_S1', kind='table', placement='supplement', table_style='three_line'))
        self.save()
        self.assertEqual(issues(self.p, 'pre'), [])
        self.approve('pre')
        self.assertEqual(check_plan(self.p, 'pre')['verdict'], 'PASS')

    def test_missing_source_cannot_pass(self):
        (self.p / '结果/a.csv').unlink()
        self.approve('pre')
        with self.assertRaises(ValueError):
            check_plan(self.p, 'pre')

    def test_pre_cannot_be_final_pass(self):
        self.approve('pre')
        with self.assertRaises(ValueError):
            check_plan(self.p)

    def test_changed_evidence_invalidates_review(self):
        self.approve('pre')
        (self.p / '结果/a.csv').write_text('changed', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '版本改变'):
            check_plan(self.p, 'pre')

    def test_post_requires_results_outputs_and_manuscript_version(self):
        from docx import Document
        (self.p / 'figures').mkdir()
        # File integrity is bound here; real TIFF visual QA remains an independent R task.
        (self.p / 'figures/Figure_1.tiff').write_bytes(b'II'+struct.pack('<HIH',42,8,2)+struct.pack('<HHII',256,4,1,1)+struct.pack('<HHII',257,4,1,1)+struct.pack('<I',0))
        Document().save(self.p / 'manuscript.docx')
        self.approve('pre')
        self.item.update(result_sources=['结果/a.csv'], outputs=['figures/Figure_1.tiff'])
        self.plan['manuscripts'] = ['manuscript.docx']
        self.save('post')
        self.approve('post')
        self.assertEqual(check_plan(self.p)['verdict'], 'PASS')
        Document().save(self.p / 'changed.docx')
        with (self.p / 'manuscript.docx').open('ab') as stream:
            stream.write(b'changed')
        with self.assertRaises(ValueError):
            check_plan(self.p)

    def test_wrong_number_and_unplanned_tiff_rejected(self):
        (self.p / 'Figure_2.tiff').write_bytes(b'x')
        (self.p / 'Figure_3.tiff').write_bytes(b'x')
        self.item.update(result_sources=['结果/a.csv'], outputs=['Figure_2.tiff'])
        self.save('post')
        self.assertTrue(any('编号' in x for x in issues(self.p)))
        self.assertTrue(any('未规划' in x for x in issues(self.p)))

    def test_post_plan_does_not_mutate_pre_review(self):
        self.approve('pre')
        before = manifest(self.p, 'pre')
        self.plan['items'][0]['claim'] = '后审内容改变但预规划原件保持'
        self.save('post')
        self.assertEqual(before, manifest(self.p, 'pre'))
        self.assertEqual(check_plan(self.p, 'pre')['verdict'], 'PASS')

    def test_post_plan_must_bind_frozen_pre_version(self):
        self.save('post')
        p = self.p / '复核/图表计划_post.json'
        value = json.loads(p.read_text(encoding='utf-8'))
        value['pre_plan_sha256'] = 'wrong'
        p.write_text(json.dumps(value), encoding='utf-8')
        self.assertTrue(any('pre_plan_sha256' in x for x in issues(self.p)))


if __name__ == '__main__':
    unittest.main()
