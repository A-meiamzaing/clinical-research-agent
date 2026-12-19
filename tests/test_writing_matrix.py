"""合成聚合结果核对、失效传播和作者输入隔离；不调用模型。"""
import json
import unittest
from unittest.mock import patch
from agent.writing import writing_matrix as matrix
from agent.core import lite
from tests import test_evidence_layout as fixtures


class WritingMatrixTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.LayoutTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.p = fixture.p
        lite.write(self.p/'方案/研究简表.json', dict(writing_policy_version=2, writing_matrix_version=1))
        matrix.prepare(self.p)
        self.value = matrix.read(self.p/matrix.MATRIX)
        self.value.update(status='READY', scope='Synthetic scoped comparison',
                          context={k:'synthetic '+k for k in matrix.CONTEXT},
                          arguments=[dict(id='A1', question='Synthetic question', answer='Modest association',
                              function='main_result', boundary='Not causal', evidence_ids=['primary'])],
                          gaps=[dict(dimension='mechanism', reason='No measured pathway', handling='exclude'),
                                dict(dimension='nearest_literature', reason='Not collected in synthetic test', handling='exclude')])
        self.save()

    def save(self):
        lite.write(self.p/matrix.MATRIX, self.value)

    def add_literature(self):
        path = self.p/'文献/paper.md'
        path.parent.mkdir()
        path.write_text('PAGE 2\nSynthetic pathway observation.\nREVIEWER_ONLY_ARCHITECTURE', encoding='utf-8')
        self.value['literature'] = [dict(id='P1', citation='Synthetic paper; not a real citation', roles=['nearest', 'mechanism'],
            finding='Synthetic observation', comparability='Different cohort', limits='Observational',
            source=dict(path='文献/paper.md', sha256=matrix.sha(path), location='p2',
                        excerpt='Synthetic pathway observation.', reading_level='full_text', url='https://example.org'))]
        self.save()
        return path

    def test_candidate_is_seeded_from_actual_aggregate_and_never_approved(self):
        row = self.value['results'][0]['values']
        self.assertEqual(row['hr'], '1.01')
        self.assertEqual(row['p'], '.7')
        result = matrix.build(self.p)
        self.assertFalse(result['scientific_acceptance'])
        self.assertEqual(matrix.check(self.p)['status'], 'WRITING_MATRIX_BOUND')
        with self.assertRaises(FileExistsError): matrix.prepare(self.p)

    def test_unfinished_or_core_time_missing_cannot_be_used(self):
        self.value['status'] = 'CANDIDATE'; self.save()
        with self.assertRaisesRegex(ValueError, 'READY'): matrix.build(self.p)
        self.value['status'] = 'READY'; self.value['context']['time_window'] = ''; self.save()
        with self.assertRaisesRegex(ValueError, '时间窗'): matrix.build(self.p)

    def test_result_edit_and_silent_omission_are_rejected(self):
        self.value['results'][0]['values']['hr'] = '2.00'; self.save()
        with self.assertRaisesRegex(ValueError, '聚合结果'): matrix.build(self.p)
        self.value['results'][0]['values']['hr'] = '1.01'
        self.value['arguments'][0]['evidence_ids'] = []; self.save()
        with self.assertRaises(ValueError): matrix.build(self.p)

    def test_excluded_mechanism_needs_explicit_reason(self):
        self.value['gaps'] = []; self.save()
        with self.assertRaisesRegex(ValueError, '缺口'): matrix.build(self.p)

    def test_literature_is_anchored_but_fulltext_and_review_notes_stay_private(self):
        self.add_literature()
        self.value['arguments'][0]['reviewer_only'] = 'PRIVATE_ORIGINAL_ORDER'; self.save()
        binding = matrix.build(self.p)
        self.assertIn('文献/paper.md', binding['sources'])
        bundle = (self.p/matrix.BUNDLE).read_text(encoding='utf-8')
        self.assertIn('Synthetic observation', bundle)
        for marker in ['REVIEWER_ONLY_ARCHITECTURE', 'PRIVATE_ORIGINAL_ORDER', 'excerpt', '文献/paper.md']:
            self.assertNotIn(marker, bundle)

    def test_fabricated_excerpt_and_changed_source_rejected(self):
        path = self.add_literature()
        self.value['literature'][0]['source']['excerpt'] = 'invented evidence'; self.save()
        with self.assertRaisesRegex(ValueError, '锚点'): matrix.build(self.p)
        self.value['literature'][0]['source']['excerpt'] = 'Synthetic pathway observation.'; self.save()
        matrix.build(self.p)
        path.write_text('changed', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '版本'): matrix.check(self.p)

    def test_background_paper_does_not_satisfy_nearest_comparison(self):
        self.add_literature()
        self.value['literature'][0]['roles'] = ['background']
        self.value['gaps'] = [g for g in self.value['gaps'] if g['dimension'] != 'nearest_literature']
        self.save()
        with self.assertRaisesRegex(ValueError, 'nearest_literature'): matrix.build(self.p)

    def test_mechanism_refs_and_evidence_types_checked(self):
        self.add_literature()
        self.value['mechanisms'] = [dict(claim_id='primary', unmeasured='Not measured in study',
            steps=[{'from':'X', 'to':'Y', 'reason':'External hypothesis', 'level':'external_human', 'evidence_ids':['P1']}],
            alternatives=[dict(explanation='Confounding', discriminating_observation='Earlier repeated measurement',
                               limits='Future proposal', evidence_ids=[])])]
        self.save(); matrix.build(self.p)
        self.value['mechanisms'][0]['steps'][0]['level'] = 'study_measured'; self.save()
        with self.assertRaisesRegex(ValueError, '类型'): matrix.build(self.p)

    def test_writer_bundle_is_invalidated_by_matrix_edit(self):
        matrix.build(self.p)
        self.value['scope'] = 'changed scope'; self.save()
        with self.assertRaisesRegex(ValueError, '失效'): matrix.check(self.p)

    def test_writing_entry_requires_matrix_and_returns_nested_source_hashes(self):
        self.add_literature()
        with patch('agent.core.lite.check_review', return_value={'recommendation':'WRITE'}):
            with self.assertRaisesRegex(ValueError, '不存在'): lite.writing_manifest(self.p.parent, self.p)
            matrix.build(self.p)
            manifest = lite.writing_manifest(self.p.parent, self.p)
        for name in [matrix.MATRIX, matrix.BUNDLE, '文献/paper.md']:
            self.assertEqual(manifest[name], matrix.sha(self.p/name))

    def test_old_projects_have_no_new_requirement(self):
        lite.write(self.p/'方案/研究简表.json', {'writing_policy_version':2})
        self.assertEqual(matrix.check(self.p)['sources'], {})

    def test_production_writer_cannot_replace_bundle_with_fulltext(self):
        from agent.delivery.production import authorize_model_task
        self.add_literature(); binding = matrix.build(self.p)
        (self.p/'配置').mkdir()
        lite.write(self.p/'配置/项目配置.json', dict(active_work_mode='research', scientific_execution_enabled=True))
        task = dict(role='executor', phase='writing', project_id='SYNTHETIC',
                    production_input_sha256=binding['sources'],
                    inputs={'evidence':'AGGREGATE: '+(self.p/matrix.BUNDLE).read_text(encoding='utf-8')},
                    input_files={'evidence':dict(path=matrix.BUNDLE, data_level='AGGREGATE')})
        with patch('agent.core.lite.enabled', return_value=True), patch('agent.core.paths.project_path', return_value=self.p), \
                patch('agent.delivery.production.check_writing', return_value={'input_sha256':binding['sources']}):
            authorize_model_task(self.p, task)
            task['input_files']['evidence']['path'] = '文献/paper.md'
            with self.assertRaisesRegex(ValueError, '仅接收'): authorize_model_task(self.p, task)


if __name__ == '__main__': unittest.main()
