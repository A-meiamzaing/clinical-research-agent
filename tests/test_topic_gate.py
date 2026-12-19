"""选题关卡只使用合成证据，不能将测试签名作为真实科研审阅。"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from agent.research.topic_gate import check_topic, prepare_topic, source_manifest, DIMENSIONS


def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TopicGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name)
        self.topic_file = self.project / '方案/选题论证.json'
        source = self.project / '文献/synthetic_public.txt'
        source.parent.mkdir()
        source.write_text('SYNTHETIC FULL TEXT FOR SOFTWARE TESTS. NO REAL STUDY.', encoding='utf-8')
        self.topic = dict(schema_version=1, status='READY', producer_context_ids=['synthetic-author'],
             clinical_question='Synthetic association question, no actual research.', objective_type='association',
             mainline='single', primary_exposure=dict(id='E', definition='Synthetic measure',
                 measurement_time='Synthetic baseline', evidence_ids=['L1']),
             outcome=dict(definition='Synthetic outcome', time_zero='Synthetic baseline', horizon='Synthetic ten units'),
             gap=dict(description='Synthetic source did not answer this precise question.', evidence_ids=['L1']),
             clinical_value=dict(question_answered='Synthetic residual association',
                 decision_implication='Synthetic interpretation only; no prediction claim.',
                 prespecified_criteria='Synthetic effect and precision criterion.', evidence_ids=['L1']),
             nearest_studies=[dict(source_id='L1', existing_answer='Synthetic existing answer.', remaining_gap='Synthetic gap.')],
             extra_variables=[], joint_rationale=None,
             sources=[dict(id='L1', path='文献/synthetic_public.txt', sha256=sha(source),
                 source_type='public_literature', reading_level='full_text', url='https://example.org/synthetic')])
        dump(self.topic_file, self.topic)

    def sign(self):
        manifest = source_manifest(self.project)
        review = dict(schema_version=1, verdict='PASS', outcome_class='CONTINUE', role='independent_review',
            reviewer='SYNTHETIC software fixture', context_id='synthetic-reviewer',
            producer_context_ids=['synthetic-author'], reviewed_at='2026-01-01T00:00:00+08:00',
            input_sha256=manifest, findings=[], dimensions={k:dict(status='PASS', evidence=[dict(
                source_id='L1', location='Synthetic paragraph 1', observation='Synthetic observation')]) for k in DIMENSIONS})
        trace = dict(task_id='SYNTHETIC_TOPIC', provider_response_id='SYNTHETIC_NOT_ACTUAL_MODEL',
                     context_id=review['context_id'], producer_context_ids=review['producer_context_ids'], input_sha256=manifest)
        path = self.project / '复核/trace.json'
        dump(path, trace)
        review['harness_trace'] = dict(path='复核/trace.json', sha256=sha(path))
        self.review_file = self.project / '复核/选题论证审查.json'
        dump(self.review_file, review)
        return review

    def test_single_association_does_not_require_prediction_models(self):
        self.sign()
        result = check_topic(self.project)
        self.assertEqual(result['verdict'], 'PASS')
        self.assertEqual(result['context_isolation'], 'REQUIRES_EXTERNAL_HARNESS_TRACE')

    def test_prepare_missing_source_remains_pending(self):
        (self.project/'文献/synthetic_public.txt').unlink()
        report = prepare_topic(self.project, self.project/'prepared')
        self.assertEqual(report['verdict'], 'PENDING')
        self.assertTrue(report['input_issues'])
        self.assertFalse(report['model_called'])

    def test_self_reported_pass_without_review_is_rejected(self):
        with self.assertRaises(ValueError): check_topic(self.project)

    def test_changed_source_invalidates_even_existing_pass(self):
        self.sign()
        (self.project/'文献/synthetic_public.txt').write_text('changed', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'SHA256'): check_topic(self.project)

    def test_changed_question_invalidates_pass(self):
        self.sign()
        self.topic['clinical_question'] = 'Different synthetic question.'
        dump(self.topic_file, self.topic)
        with self.assertRaisesRegex(ValueError, '旧审查失效'): check_topic(self.project)

    def test_author_cannot_self_review(self):
        value = self.sign(); value['context_id'] = 'synthetic-author';dump(self.review_file,value)
        with self.assertRaisesRegex(ValueError, '分离'): check_topic(self.project)

    def test_trace_must_match_inputs_and_context(self):
        value = self.sign()
        trace = self.project/'复核/trace.json'; v=json.loads(trace.read_text());v['context_id']='different';dump(trace,v)
        value['harness_trace']['sha256']=sha(trace);dump(self.review_file,value)
        with self.assertRaisesRegex(ValueError, '上下文'): check_topic(self.project)

    def test_extra_variable_needs_explicit_role(self):
        self.topic['extra_variables']=[dict(id='G',definition='Synthetic grip',rationale='Synthetic rationale',evidence_ids=['L1'])]
        dump(self.topic_file,self.topic);self.sign()
        with self.assertRaisesRegex(ValueError, '角色'): check_topic(self.project)

    def test_joint_mainline_cannot_use_biology_alone(self):
        self.topic['mainline']='joint';self.topic['joint_rationale']=dict(single_marker_insufficiency='Two markers are biologically related.')
        dump(self.topic_file,self.topic);self.sign()
        with self.assertRaisesRegex(ValueError, '可证伪'): check_topic(self.project)

    def test_joint_requires_registered_partner_and_failure_condition(self):
        self.topic['mainline']='joint'
        self.topic['extra_variables']=[dict(id='G',role='effect_modifier',definition='Synthetic G',rationale='Synthetic modification',evidence_ids=['L1'])]
        self.topic['joint_rationale']=dict(single_marker_insufficiency='Synthetic conditional question not answered by E alone',
            falsifiable_hypothesis='Synthetic effect differs by G',failure_condition='Synthetic precision criterion not met',joint_variable_ids=['G'],evidence_ids=['L1'])
        dump(self.topic_file,self.topic);self.sign()
        self.assertEqual(check_topic(self.project)['verdict'],'PASS')

    def test_abstract_only_cannot_confirm_novelty(self):
        self.topic['sources'][0]['reading_level']='abstract';dump(self.topic_file,self.topic);self.sign()
        with self.assertRaisesRegex(ValueError,'全文'):check_topic(self.project)

    def test_different_failure_categories_do_not_become_continue(self):
        for category in ['INSUFFICIENT_EVIDENCE','NO_INCREMENT','NULL_RESULT','TECHNICAL_FAILURE']:
            with self.subTest(category=category):
                v=self.sign();v['outcome_class']=category;dump(self.review_file,v)
                with self.assertRaisesRegex(ValueError,'继续决定'):check_topic(self.project)

    def test_pass_with_unresolved_finding_rejected(self):
        v=self.sign();v['findings']=['Unresolved source gap'];dump(self.review_file,v)
        with self.assertRaisesRegex(ValueError,'未解决'):check_topic(self.project)

    def test_novelty_cannot_only_cite_own_topic(self):
        v=self.sign();v['dimensions']['novelty']['evidence'][0]['source_id']='topic';dump(self.review_file,v)
        with self.assertRaisesRegex(ValueError,'原始研究'):check_topic(self.project)

    def test_source_cannot_escape_to_private_data(self):
        self.topic['sources'][0]['path']='../private.txt';dump(self.topic_file,self.topic)
        with self.assertRaisesRegex(ValueError,'白名单'):source_manifest(self.project)


if __name__ == '__main__':
    unittest.main()
