"""充分性反例均为合成结果，不按P值判断工作量。"""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import tempfile
import unittest

from agent.core import lite
from agent.review import evidence_sufficiency as suff


def make_sufficiency(project):
    project = Path(project)
    path = project / '结果/主要结果汇总.csv'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('model,term,n,events,hr,lower,upper,p\nM,x,100,20,1.01,.95,1.08,.7\n', encoding='utf-8')
    value = dict(version=1, study_type='association', positioning='Synthetic association paper',
        primary_question='Synthetic fixed question', contribution='Synthetic replication',
        decision_reason='Evidence supports a precise modest association statement', verdict='SUFFICIENT',
        primary_evidence_id='primary', evidence={'primary': dict(path='结果/主要结果汇总.csv',
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(), location='M,x', selector={'model': 'M', 'term': 'x'})},
        dimensions={name: dict(status='SUPPORTED', reason='Synthetic reason', evidence_ids=['primary'],
            peer_card_ids=['peer'], gap_ids=[]) for name in suff.DIMENSIONS}, gaps=[])
    lite.write(project / suff.SOURCE, value)
    return value


class SufficiencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name)
        lite.write(self.p / '方案/研究简表.json', {'research_quality_version': 1})
        self.value = make_sufficiency(self.p)
        lite.write(self.p / '方案/同行对照.json', {'SYNTHETIC': 'mock peer evidence'})
        self.peer_mock = patch.dict('sys.modules', {'agent.literature.peer_reference': SimpleNamespace(check=lambda p: dict(
            sources={'方案/同行对照.json': 'SYNTHETIC_HASH'}, card_ids=['peer'], paper_ids=['paper']))})
        self.peer_mock.start()
        self.addCleanup(self.peer_mock.stop)

    def save(self):
        lite.write(self.p / suff.SOURCE, self.value)

    def gap(self):
        self.value['verdict'] = 'TARGETED_ADDITION'
        self.value['dimensions']['key_bias'].update(status='GAP', gap_ids=['bias'])
        self.value['gaps'] = [dict(id='bias', question='Can confounding explain the result?',
            minimum_action='Check the prespecified confounder', distinguishes_explanations='Confounding versus exposure',
            stopping_rule='Stop after the specified model and report regardless of significance',
            if_unresolved='Association remains uncertain', data_available=True, required_fields=['region'],
            disposition='ADD_ANALYSIS', status='OPEN', compute_budget_minutes=5)]

    def test_small_nonsignificant_result_can_be_sufficient(self):
        result = suff.check(self.p)
        self.assertEqual(result['verdict'], 'SUFFICIENT')
        self.assertFalse(result['scientific_acceptance'])

    def test_legacy_no_new_artifacts(self):
        lite.write(self.p / '方案/研究简表.json', {})
        (self.p / suff.SOURCE).unlink()
        self.assertEqual(suff.check(self.p)['status'], 'LEGACY_POLICY')

    def test_counter_or_word_count_cannot_replace_dimensions(self):
        self.value['dimensions'] = {'models': 20, 'words': 5000}
        self.save()
        with self.assertRaisesRegex(ValueError, '维度缺少'):
            suff.check(self.p)

    def test_targeted_addition_requires_realistic_minimal_plan(self):
        self.gap()
        self.save()
        self.assertEqual(suff.check(self.p)['open_gaps'], ['bias'])
        self.value['gaps'][0]['data_available'] = False
        self.save()
        with self.assertRaisesRegex(ValueError, '不能安排缺少'):
            suff.check(self.p)

    def test_gap_cannot_be_called_sufficient(self):
        self.gap()
        self.value['verdict'] = 'SUFFICIENT'
        self.save()
        with self.assertRaisesRegex(ValueError, '不能将工作量判为足够'):
            suff.check(self.p)

    def test_extensions_can_be_inapplicable_but_primary_cannot(self):
        self.value['dimensions']['necessary_extensions'].update(status='NOT_APPLICABLE', evidence_ids=[])
        self.save()
        suff.check(self.p)
        self.value['dimensions']['primary_question']['status'] = 'NOT_APPLICABLE'
        self.save()
        with self.assertRaisesRegex(ValueError, '核心证据维度'):
            suff.check(self.p)

    def test_stale_result_and_nonunique_row_fail(self):
        path = self.p / '结果/主要结果汇总.csv'
        path.write_text(path.read_text(encoding='utf-8') + 'M,x,100,20,1.01,.95,1.08,.7\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '版本改变'):
            suff.check(self.p)
        self.value['evidence']['primary']['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.save()
        with self.assertRaisesRegex(ValueError, '唯一结果行'):
            suff.check(self.p)

    def test_unknown_peer_or_orphan_gap_fail(self):
        self.value['dimensions']['increment']['peer_card_ids'] = ['unknown']
        self.save()
        with self.assertRaisesRegex(ValueError, '同行卡片'):
            suff.check(self.p)
        self.value = make_sufficiency(self.p)
        self.value['gaps'] = [{'id': 'orphan'}]
        self.save()
        with self.assertRaisesRegex(ValueError, '孤立'):
            suff.check(self.p)

    def test_resolved_gap_needs_evidence_not_label_only(self):
        self.gap()
        self.value['gaps'][0]['status'] = 'RESOLVED'
        self.save()
        with self.assertRaisesRegex(ValueError, '已解决缺口'):
            suff.check(self.p)

    def test_narrowing_requires_explicit_claim_and_no_unbounded_analysis(self):
        self.gap()
        self.value['gaps'][0].update(disposition='NARROW_CLAIM', compute_budget_minutes=0)
        self.save()
        with self.assertRaisesRegex(ValueError, '收窄主张'):
            suff.check(self.p)
        self.value['gaps'][0]['revised_claim'] = 'Descriptive association only'
        self.save()
        suff.check(self.p)

    def test_independent_review_needs_locatable_sources(self):
        checked = suff.check(self.p)
        with self.assertRaisesRegex(ValueError, '语义证据'):
            suff.check_review({'recommendation': 'WRITE'}, checked, checked['sources'])
        evidence = [dict(source=path, location='Synthetic location', observation='Synthetic review')
                    for path in (suff.SOURCE, '方案/同行对照.json', '结果/主要结果汇总.csv')]
        review = dict(recommendation='WRITE', research_quality_review={name: dict(status='PASS', evidence=evidence)
                                                                 for name in suff.REVIEW_ITEMS})
        review['research_quality_review']['evidence_sufficiency']['decision'] = 'SUFFICIENT'
        suff.check_review(review, checked, checked['sources'])
        review['research_quality_review']['evidence_sufficiency']['decision'] = 'TARGETED_ADDITION'
        with self.assertRaisesRegex(ValueError, '关键证据尚不足'):
            suff.check_review(review, checked, checked['sources'])

    def test_generic_code_or_result_evidence_cannot_replace_peer_review(self):
        checked = suff.check(self.p)
        evidence = [dict(source=suff.SOURCE, location='verdict', observation='Synthetic only')]
        review = dict(recommendation='WRITE', research_quality_review={name: dict(status='PASS', evidence=evidence)
                                                                 for name in suff.REVIEW_ITEMS})
        review['research_quality_review']['evidence_sufficiency']['decision'] = 'SUFFICIENT'
        with self.assertRaisesRegex(ValueError, '定位同行卡片'):
            suff.check_review(review, checked, checked['sources'])


if __name__ == '__main__':
    unittest.main()
