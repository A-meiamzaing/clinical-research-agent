"""同行、充分性和成熟写作在现有两次集中审阅中的集成反例。"""
from pathlib import Path
from unittest.mock import patch
import hashlib
import unittest
import io
import json

from agent.core import lite
from agent.writing import evidence_layout as layout
from agent.review import evidence_sufficiency as suff
from tests.test_peer_reference import make_peer_project
from tests.test_evidence_sufficiency import make_sufficiency
from tests import test_evidence_layout as layout_fixture
from tests import test_mature_writing as writing_fixture


class ResearchQualityIntegrationTests(unittest.TestCase):
    def setUp(self):
        # 复用已有合成布局，实际同行来源校验保持开启。
        writing_fixture.MatureWritingTests.setUp(self)
        self.peers.stop()
        make_peer_project(self.p)
        brief = lite.read(self.p / '方案/研究简表.json')
        brief['producer_context_ids'] = ['author']
        lite.write(self.p / '方案/研究简表.json', brief)
        self.assessment = make_sufficiency(self.p)
        for item in self.assessment['dimensions'].values():
            item['peer_card_ids'] = ['peer_card']
        lite.write(self.p / suff.SOURCE, self.assessment)
        self.value['claims'][0]['source']['sha256'] = hashlib.sha256(self.result.read_bytes()).hexdigest()
        self.value['narrative'].update(contribution=self.assessment['contribution'], peer_card_ids=['peer_card'])
        for paragraph in self.value['paragraphs']:
            paragraph['peer_card_ids'] = ['peer_card' if p == 'peer1' else p for p in paragraph['peer_card_ids']]
        self.save()

    def save(self):
        lite.write(self.p / layout.LAYOUT, self.value)

    def result_review(self, sign_quality=True):
        created = lite.prepare_review(self.p.parent, self.p, 'results')
        review = lite.read(created['decision'])
        review.update(verdict='PASS', reviewer='Synthetic reviewer', context_id='independent',
            harness_trace='SYNTHETIC ONLY', reviewed_at='2020-01-01T00:00:00+00:00', recommendation='WRITE')
        for item in review['checks'].values():
            item.update(status='PASS', evidence=[dict(source='结果/主要结果汇总.csv', location='M,x',
                                                       observation='Synthetic source check')])
        if sign_quality:
            for key, item in review['research_quality_review'].items():
                paths = ['方案/同行对照.json'] if key == 'peer_comparison' else [suff.SOURCE, '结果/主要结果汇总.csv']
                item.update(status='PASS', evidence=[dict(source=source, location='Synthetic location',
                                                          observation='Synthetic semantic fixture') for source in paths])
            review['research_quality_review']['evidence_sufficiency']['decision'] = 'SUFFICIENT'
        lite.write(created['decision'], review)
        return created, review

    def test_snapshot_contains_actual_fulltext_and_quality_sources(self):
        result = lite.prepare_review(self.p.parent, self.p, 'results')
        value = lite.read(result['packet'])
        snapshot = Path(result['packet']).parent / 'snapshot'
        for source in ('方案/同行对照.json', suff.SOURCE, '文献/synthetic_fulltext.md', '文献/synthetic_search.json'):
            self.assertIn(source, value['input_sha256'])
            self.assertEqual((snapshot / source).read_bytes(), (self.p / source).read_bytes())
        self.assertEqual(value['research_quality_review']['evidence_sufficiency']['decision'], 'PENDING')

    def test_generic_pass_cannot_replace_quality_signoff(self):
        self.result_review(sign_quality=False)
        with patch('agent.review.r_review_gate._static', return_value=({}, ['author'])):
            with self.assertRaisesRegex(ValueError, '充分性语义证据'):
                lite.check_review(self.p.parent, self.p, 'results')

    def test_actual_result_review_and_writing_ready(self):
        self.result_review()
        with patch('agent.review.r_review_gate._static', return_value=({}, ['author'])):
            checked = lite.check_review(self.p.parent, self.p, 'results')
            self.assertEqual(checked['status'], 'REVIEW_RECORDED')
            approved = lite.writing_manifest(self.p.parent, self.p)
            self.assertIn(suff.SOURCE, approved)
            self.assertIn('方案/同行对照.json', approved)

    def test_rewriting_paragraphs_preserves_unchanged_scientific_review(self):
        before = lite.manifest(self.p, 'results')
        self.value['paragraphs'][1]['topic_sentence'] += ' Revised wording.'
        self.save()
        self.assertEqual(before, lite.manifest(self.p, 'results'))

    def test_fulltext_edit_invalidates_existing_signoff(self):
        self.result_review()
        (self.p / '文献/synthetic_fulltext.md').write_text('changed source', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '版本不一致'):
            lite.check_review(self.p.parent, self.p, 'results')

    def test_unresolved_gap_blocks_write_even_with_generic_pass(self):
        self.assessment['verdict'] = 'UNSUPPORTED'
        lite.write(self.p / suff.SOURCE, self.assessment)
        self.result_review()
        with patch('agent.review.r_review_gate._static', return_value=({}, ['author'])):
            with self.assertRaisesRegex(ValueError, '关键证据尚不足'):
                lite.writing_manifest(self.p.parent, self.p)

    def test_more_attractive_primary_or_new_story_cannot_replace_reviewed_one(self):
        self.result_review()
        self.value['narrative']['contribution'] = 'A completely different clinical prediction claim'
        self.save()
        with patch('agent.review.r_review_gate._static', return_value=({}, ['author'])):
            with self.assertRaisesRegex(ValueError, '贡献定位'):
                lite.writing_manifest(self.p.parent, self.p)
        self.value['narrative']['contribution'] = self.assessment['contribution']
        self.value['claims'][0]['source']['selector'] = {'term': 'x'}
        self.save()
        with patch('agent.review.r_review_gate._static', return_value=({}, ['author'])):
            with self.assertRaisesRegex(ValueError, '主要证据不同'):
                lite.writing_manifest(self.p.parent, self.p)

    def test_legacy_result_review_still_uses_original_dimensions(self):
        lite.write(self.p / '方案/研究简表.json', {'producer_context_ids': ['author']})
        result = lite.prepare_review(self.p.parent, self.p, 'results')
        packet = lite.read(result['packet'])
        self.assertNotIn('research_quality_review', packet)
        self.assertNotIn(suff.SOURCE, packet['input_sha256'])

    def test_quality_cli_checks_never_execute_models_or_modify_project(self):
        from tests.test_lite import control
        (self.p.parent / '状态').mkdir(exist_ok=True)
        before = {p.relative_to(self.p).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in self.p.rglob('*') if p.is_file()}
        for command in ('peer-check', 'sufficiency-check', 'writing-plan-check'):
            with self.subTest(command=command), patch.object(control, 'ROOT', self.p.parent), \
                    patch.object(control, 'project_root', return_value=self.p), \
                    patch.object(control, 'run_r', side_effect=AssertionError('No R models')), \
                    patch('sys.argv', ['python -m agent', command, 'UKB999']), patch('sys.stdout', new_callable=io.StringIO) as output:
                self.assertEqual(control.main(), 0)
                self.assertFalse(json.loads(output.getvalue())['models_run'])
        after = {p.relative_to(self.p).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in self.p.rglob('*') if p.is_file()}
        self.assertEqual(before, after)

    def test_targeted_report_can_be_reviewed_without_being_allowed_to_write(self):
        self.assessment.update(verdict='TARGETED_ADDITION', decision_reason='Synthetic critical gap')
        self.assessment['dimensions']['key_bias'].update(status='GAP', gap_ids=['bias'])
        self.assessment['gaps'] = [dict(id='bias', question='Synthetic bias question', minimum_action='One targeted check',
            distinguishes_explanations='Bias versus association', stopping_rule='Stop after this check',
            if_unresolved='Remain uncertain', data_available=True, required_fields=['region'],
            compute_budget_minutes=3, disposition='ADD_ANALYSIS', status='OPEN')]
        lite.write(self.p / suff.SOURCE, self.assessment)
        created = lite.prepare_review(self.p.parent, self.p, 'results')
        self.assertEqual(lite.read(created['packet'])['verdict'], 'PENDING')
        self.result_review()
        with patch('agent.review.r_review_gate._static', return_value=({}, ['author'])):
            with self.assertRaisesRegex(ValueError, '关键证据尚不足'):
                lite.writing_manifest(self.p.parent, self.p)

    def test_delivery_also_rejects_a_changed_primary_story(self):
        target = self.p / '交付/figures/Figure_2.tiff'
        target.parent.mkdir(parents=True)
        target.write_bytes(b'SYNTHETIC not figure QA')
        for name in ('集中审阅_results', '最终图表检查', '干净复跑'):
            lite.write(self.p / ('复核/' + name + '.json'), {})
        self.value['narrative']['contribution'] = 'Different unsupported story'
        self.save()
        with self.assertRaisesRegex(ValueError, '贡献定位'):
            lite.prepare_review(self.p.parent, self.p, 'delivery')

    def test_fulltext_and_sufficiency_are_frozen_against_later_edits(self):
        created = lite.prepare_review(self.p.parent, self.p, 'results')
        frozen = Path(created['packet']).parent / 'snapshot' / suff.SOURCE
        before = frozen.read_bytes()
        self.assessment['decision_reason'] += ' Revised author explanation'
        lite.write(self.p / suff.SOURCE, self.assessment)
        self.assertEqual(frozen.read_bytes(), before)
        updated = lite.prepare_review(self.p.parent, self.p, 'results')
        self.assertNotEqual(created['packet'], updated['packet'])
        self.assertIn(suff.SOURCE, lite.read(updated['packet'])['changed_inputs'])


if __name__ == '__main__':
    unittest.main()
