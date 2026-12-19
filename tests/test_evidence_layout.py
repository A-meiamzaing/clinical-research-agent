"""证据布局反例：只用合成聚合表，不读UKB或调用模型。"""
from pathlib import Path
from unittest.mock import patch
import copy
import hashlib
import tempfile
import unittest

from agent.writing import evidence_layout as layout
from agent.core import lite


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name) / 'project'
        for folder in ('方案', '代码', '结果', '复核'):
            (self.p / folder).mkdir(parents=True)
        lite.write(self.p / '方案/研究简表.json', {'writing_policy_version': 2})
        (self.p / '代码/analysis.R').write_text('print(1)', encoding='utf-8')
        self.result = self.p / '结果/主要结果汇总.csv'
        self.result.write_text('model,term,n,events,hr,lower,upper,p,measure,unit,reference,population\n'
                               'M,x,100,20,1.01,.95,1.08,.7,HR,per 1 unit,Q1,synthetic\n', encoding='utf-8')
        self.value = dict(version=1, primary_claim_id='primary', claims=[dict(
            id='primary', question='Synthetic question', claim='Synthetic modest estimate',
            population='synthetic', measure='HR', unit='per 1 unit', reference='Q1', source=dict(
                path='结果/主要结果汇总.csv', sha256=hashlib.sha256(self.result.read_bytes()).hexdigest(),
                selector={'model': 'M', 'term': 'x'}))], displays=[dict(
            id='Figure_2', kind='figure', placement='main', role='primary_analysis',
            output='交付/figures/Figure_2.tiff',
            section='Results/Main analysis', caption='Synthetic effect and CI', claim_ids=['primary'])],
            abstract=dict(claim_ids=['primary'], primary_scale='per 1 unit',
                          ordering_reason='Research importance, not significance', conclusion_boundary='Association only'),
            discussion=dict(new_information='Synthetic new information', nearest_literature_comparison='Verified source comparison',
                            alternative_explanations='Potential confounding', limitations='Synthetic limitation'))
        self.save()

    def save(self):
        lite.write(self.p / layout.LAYOUT, self.value)

    def test_nonsignificant_primary_can_be_presented(self):
        self.assertEqual(layout.check(self.p)['status'], 'LAYOUT_BOUND')

    def test_legacy_project_has_no_new_gate(self):
        lite.write(self.p / '方案/研究简表.json', {})
        (self.p / layout.LAYOUT).unlink()
        self.assertEqual(layout.check(self.p)['status'], 'LEGACY_POLICY')

    def test_new_project_needs_actual_layout(self):
        (self.p / layout.LAYOUT).unlink()
        with self.assertRaisesRegex(ValueError, '来源不存在'):
            layout.check(self.p)

    def test_source_change_invalidates_layout(self):
        self.result.write_text(self.result.read_text() + '\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '版本已改变'):
            layout.check(self.p)

    def test_same_number_with_wrong_unit_rejected(self):
        self.value['claims'][0]['unit'] = 'per IQR'
        self.save()
        with self.assertRaisesRegex(ValueError, '语义字段不同'):
            layout.check(self.p)

    def test_flowchart_or_subgroup_cannot_replace_primary_display(self):
        self.value['displays'][0]['role'] = 'flowchart'
        self.save()
        with self.assertRaisesRegex(ValueError, '正文主分析'):
            layout.check(self.p)

    def test_primary_cannot_be_only_supplement(self):
        self.value['displays'][0]['placement'] = 'supplement'
        self.save()
        with self.assertRaisesRegex(ValueError, '正文主分析'):
            layout.check(self.p)

    def test_unbound_or_ambiguous_result_row_rejected(self):
        self.value['claims'][0]['source']['selector']['model'] = 'missing'
        self.save()
        with self.assertRaisesRegex(ValueError, '唯一结果行'):
            layout.check(self.p)

    def test_abstract_cannot_start_with_secondary_claim(self):
        other = copy.deepcopy(self.value['claims'][0])
        other['id'] = 'subgroup'
        self.value['claims'].append(other)
        self.value['abstract']['claim_ids'] = ['subgroup', 'primary']
        self.save()
        with self.assertRaisesRegex(ValueError, '主要论点优先'):
            layout.check(self.p)

    def test_writing_ready_actually_checks_layout(self):
        self.value['displays'][0]['placement'] = 'supplement'
        self.save()
        with patch('agent.core.lite.check_review', return_value={'recommendation': 'WRITE'}):
            with self.assertRaisesRegex(ValueError, '正文主分析'):
                lite.writing_manifest(self.p.parent, self.p)

    def test_layout_changes_do_not_invalidate_results_review(self):
        before = lite.manifest(self.p, 'results')
        self.value['discussion']['limitations'] += ' detail'
        self.save()
        self.assertEqual(before, lite.manifest(self.p, 'results'))

    def test_delivery_packet_includes_layout_and_real_review_items(self):
        target = self.p / '交付/figures/Figure_2.tiff'
        target.parent.mkdir(parents=True)
        target.write_bytes(b'SYNTHETIC not visual QA')
        lite.write(self.p / '复核/集中审阅_results.json', {})
        for name in ('最终图表检查', '干净复跑'):
            lite.write(self.p / ('复核/' + name + '.json'), {})
        result = lite.prepare_review(self.p.parent, self.p, 'delivery')
        packet = lite.read(result['packet'])
        self.assertIn(layout.LAYOUT, packet['input_sha256'])
        self.assertEqual(set(packet['writing_review']), set(layout.REVIEW_ITEMS))
        self.assertTrue((Path(result['packet']).parent / 'snapshot' / layout.LAYOUT).is_file())

    def test_machine_binding_does_not_replace_semantic_review(self):
        with self.assertRaisesRegex(ValueError, '语义复核'):
            layout.check_review({})

    def test_missing_planned_figure_blocks_delivery(self):
        with self.assertRaisesRegex(ValueError, '来源不存在'):
            layout.check(self.p, delivery=True)

    def test_wrong_abstract_scale_blocked(self):
        self.value['abstract']['primary_scale'] = 'per IQR'
        self.save()
        with self.assertRaisesRegex(ValueError, '主尺度'):
            layout.check(self.p)

    def test_layout_change_invalidates_delivery_manifest(self):
        target = self.p / '交付/figures/Figure_2.tiff'
        target.parent.mkdir(parents=True)
        target.write_bytes(b'SYNTHETIC not visual QA')
        for name in ('集中审阅_results', '最终图表检查', '干净复跑'):
            lite.write(self.p / ('复核/' + name + '.json'), {})
        before = lite.manifest(self.p, 'delivery')
        self.value['displays'][0]['caption'] += ' revised'
        self.save()
        self.assertNotEqual(before, lite.manifest(self.p, 'delivery'))

    def test_delivery_signoff_cannot_omit_writing_semantic_review(self):
        brief = lite.read(self.p / '方案/研究简表.json')
        brief['producer_context_ids'] = ['author']
        lite.write(self.p / '方案/研究简表.json', brief)
        target = self.p / '交付/figures/Figure_2.tiff'
        target.parent.mkdir(parents=True)
        target.write_bytes(b'SYNTHETIC not visual QA')
        for name in ('集中审阅_results', '最终图表检查', '干净复跑'):
            lite.write(self.p / ('复核/' + name + '.json'), {})
        packet = lite.prepare_review(self.p.parent, self.p, 'delivery')
        value = lite.read(packet['decision'])
        evidence = [{'source': layout.LAYOUT, 'location': 'primary', 'observation': 'Synthetic test'}]
        value.update(verdict='PASS', context_id='reviewer', reviewer='Synthetic reviewer',
                     harness_trace='Synthetic only', reviewed_at='2020-01-01T00:00:00+00:00')
        for item in value['checks'].values():
            item.update(status='PASS', evidence=evidence)
        lite.write(packet['decision'], value)
        with self.assertRaisesRegex(ValueError, '语义复核'):
            lite.check_review(self.p.parent, self.p, 'delivery')
        for item in value['writing_review'].values():
            item.update(status='PASS', evidence=evidence)
        lite.write(packet['decision'], value)
        self.assertEqual(lite.check_review(self.p.parent, self.p, 'delivery')['status'], 'REVIEW_RECORDED')
        value['writing_review'][layout.REVIEW_ITEMS[0]]['evidence'] = [dict(
            source='not-in-snapshot.docx', location='1', observation='Unbound')]
        lite.write(packet['decision'], value)
        with self.assertRaisesRegex(ValueError, '本次受审输入'):
            lite.check_review(self.p.parent, self.p, 'delivery')


if __name__ == '__main__':
    unittest.main()
