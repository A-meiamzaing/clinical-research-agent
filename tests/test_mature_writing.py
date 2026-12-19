"""成熟写作的来源与结构反例，只使用合成聚合结果。"""
import unittest
from unittest.mock import patch

from agent.writing import evidence_layout as layout
from agent.core import lite
from tests import test_evidence_layout as base_layout


class MatureWritingTests(unittest.TestCase):
    def setUp(self):
        base_layout.LayoutTests.setUp(self)
        lite.write(self.p / '方案/研究简表.json', dict(writing_policy_version=2, research_quality_version=1))
        self.value['narrative'] = dict(contribution='A modest synthetic association is estimated precisely.',
            peer_increment='This synthetic study tests another population.', peer_card_ids=['peer1'])
        self.value['sections'] = [dict(id=name, task=task) for name, task in (
            ('introduction', 'Explain the established evidence, gap and question.'),
            ('results', 'Answer the primary question.'),
            ('discussion', 'Compare the estimate and explain alternatives.'))]
        self.value['paragraphs'] = [
            dict(id='intro1', section='introduction', functions=['context', 'gap', 'objective'],
                 question='Which uncertainty remains?', topic_sentence='Existing evidence concerns another population.',
                 claim_ids=[], peer_card_ids=['peer1'], interpretation='The synthetic population comparison is useful.',
                 transition='Next explain the methods and estimates.'),
            dict(id='result1', section='results', functions=['main_result'],
                 question='What association was estimated?', topic_sentence='The estimate is modest and uncertain.',
                 claim_ids=['primary'], peer_card_ids=[], interpretation='The interval includes the null.',
                 transition='Next compare this estimate with prior evidence.'),
            dict(id='discussion1', section='discussion', functions=['contribution', 'comparison', 'limitations'],
                 question='What does this add?', topic_sentence='This extends the population studied.',
                 claim_ids=['primary'], peer_card_ids=['peer1'], interpretation='Residual bias remains possible.',
                 transition='Conclude within these boundaries.')]
        self.value['writing_process'] = dict(sequence=['structure', 'language', 'abstract', 'fact_check'],
            fact_check_targets=sorted(layout.FACT_CHECK_TARGETS))
        self.save()
        self.peers = patch.object(layout, '_peer_check', return_value={
            'card_ids': ['peer1'], 'sources': {'方案/同行对照.json': 'SYNTHETIC_HASH'}})
        self.peers.start()
        self.addCleanup(self.peers.stop)

    def save(self):
        lite.write(self.p / layout.LAYOUT, self.value)

    def test_nonsignificant_primary_and_flexible_paragraph_counts(self):
        checked = layout.check(self.p)
        self.assertIn('方案/同行对照.json', checked['sources'])
        self.assertIn(layout.LAYOUT, checked['sources'])
        self.assertEqual(checked['primary_source'], self.value['claims'][0]['source'])
        self.assertFalse(checked['scientific_acceptance'])
        self.assertEqual(len(checked['semantic_review_required']), 6)

    def test_unknown_peer_card_cannot_support_increment(self):
        self.value['narrative']['peer_card_ids'] = ['invented']
        self.save()
        with self.assertRaisesRegex(ValueError, '同行卡片'):
            layout.check(self.p)

    def test_missing_contribution_or_placeholder_is_not_mature(self):
        self.value['narrative']['contribution'] = '待填写贡献'
        self.save()
        with self.assertRaisesRegex(ValueError, '一句贡献'):
            layout.check(self.p)

    def test_orphan_paragraph_cannot_pass(self):
        self.value['paragraphs'][1]['claim_ids'] = []
        self.save()
        with self.assertRaisesRegex(ValueError, '绑定实际结果'):
            layout.check(self.p)

    def test_result_paragraph_cannot_use_literature_as_own_result(self):
        self.value['paragraphs'][1].update(claim_ids=[], peer_card_ids=['peer1'])
        self.save()
        with self.assertRaisesRegex(ValueError, '本研究结果'):
            layout.check(self.p)

    def test_unknown_claim_or_missing_main_result_is_blocked(self):
        self.value['paragraphs'][1]['claim_ids'] = ['invented']
        self.save()
        with self.assertRaisesRegex(ValueError, '无来源'):
            layout.check(self.p)
        self.value['paragraphs'][1]['claim_ids'] = ['primary']
        self.value['paragraphs'][1]['functions'] = ['subgroup']
        self.save()
        with self.assertRaisesRegex(ValueError, '任务有缺口'):
            layout.check(self.p)

    def test_comparison_needs_peer_and_sections_need_paragraphs(self):
        self.value['paragraphs'][2]['peer_card_ids'] = []
        self.save()
        with self.assertRaisesRegex(ValueError, '比较段'):
            layout.check(self.p)
        self.value['paragraphs'][2]['peer_card_ids'] = ['peer1']
        self.value['sections'].append(dict(id='methods', task='Explain the methods.'))
        self.save()
        with self.assertRaisesRegex(ValueError, '任务有缺口'):
            layout.check(self.p)

    def test_language_first_or_missing_fact_check_is_blocked(self):
        self.value['writing_process']['sequence'] = ['language', 'structure', 'abstract', 'fact_check']
        self.save()
        with self.assertRaisesRegex(ValueError, '先结构后语言'):
            layout.check(self.p)
        self.value['writing_process']['sequence'] = ['structure', 'language', 'abstract', 'fact_check']
        self.value['writing_process']['fact_check_targets'].remove('uncertainty')
        self.save()
        with self.assertRaisesRegex(ValueError, '事实回核须覆盖'):
            layout.check(self.p)

    def test_new_semantic_items_cannot_be_replaced_by_old_pass(self):
        evidence = [dict(source=layout.LAYOUT, location='narrative', observation='Synthetic check only')]
        value = dict(writing_review={key: dict(status='PASS', evidence=evidence) for key in layout.REVIEW_ITEMS})
        with self.assertRaisesRegex(ValueError, 'contribution_and_peer_increment'):
            layout.check_review(value, project=self.p)
        for key in layout.MATURE_REVIEW_ITEMS:
            value['writing_review'][key] = dict(status='PASS', evidence=evidence)
        layout.check_review(value, project=self.p)
        self.assertIn('结构先于语言', layout.review_instructions(self.p))

    def test_delivery_packet_requests_new_semantic_checks(self):
        target = self.p / '交付/figures/Figure_2.tiff'
        target.parent.mkdir(parents=True)
        target.write_bytes(b'SYNTHETIC ONLY')
        for name in ('集中审阅_results', '最终图表检查', '干净复跑'):
            lite.write(self.p / ('复核/' + name + '.json'), {})
        with patch('agent.review.evidence_sufficiency.check', return_value={'sources': {}, 'verdict': 'SUFFICIENT'}), \
                patch('agent.review.evidence_sufficiency.check_writing'):
            packet = lite.prepare_review(self.p.parent, self.p, 'delivery')
        value = lite.read(packet['packet'])
        self.assertEqual(set(value['writing_review']), set(layout.review_items(self.p)))
        self.assertIn('段落是否围绕问题推进', value['instructions'])
        self.assertTrue(all(item['status'] == 'PENDING' for item in value['writing_review'].values()))

    def test_gap_paragraph_needs_real_peer_evidence(self):
        self.value['paragraphs'][0].update(claim_ids=['primary'], peer_card_ids=[])
        self.save()
        with self.assertRaisesRegex(ValueError, '缺口段'):
            layout.check(self.p)

    def test_unused_claim_and_duplicate_paragraph_id_are_blocked(self):
        other = dict(self.value['claims'][0], id='secondary')
        self.value['claims'].append(other)
        self.save()
        with self.assertRaisesRegex(ValueError, '任务有缺口'):
            layout.check(self.p)
        self.value['claims'].pop()
        self.value['paragraphs'][2]['id'] = 'intro1'
        self.save()
        with self.assertRaisesRegex(ValueError, '段落ID重复'):
            layout.check(self.p)

    def test_legacy_v2_layout_does_not_require_new_material(self):
        lite.write(self.p / '方案/研究简表.json', dict(writing_policy_version=2))
        for field in ('narrative', 'sections', 'paragraphs', 'writing_process'):
            self.value.pop(field)
        self.save()
        self.assertEqual(layout.check(self.p)['semantic_review_required'], list(layout.REVIEW_ITEMS))

    def test_new_quality_policy_cannot_downgrade_writing_policy(self):
        for brief in ({'research_quality_version': 1},
                      {'research_quality_version': 1, 'writing_policy_version': 1}):
            with self.subTest(brief=brief):
                lite.write(self.p / '方案/研究简表.json', brief)
                with self.assertRaisesRegex(ValueError, '同时采用'):
                    layout.check(self.p)


if __name__ == '__main__':
    unittest.main()
