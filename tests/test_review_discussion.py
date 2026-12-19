"""意见有界协商的合成反例，不运行R、不调用模型。"""
import copy
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.core import lite
from agent.review import review_discussion as rd
from tests import test_lite as lite_fixture


class ReviewDiscussionTests(unittest.TestCase):
    results = lite_fixture.LiteTests.results

    def setUp(self):
        lite_fixture.LiteTests.setUp(self)
        brief = lite.read(self.p / '方案/研究简表.json')
        brief['review_policy_version'] = 1
        lite.write(self.p / '方案/研究简表.json', brief)

    def evidence(self):
        return [dict(source='结果/主要结果汇总.csv', location='M,x', observation='Synthetic evidence only')]

    def initial(self, blocking=True):
        made = lite.prepare_review(self.root, self.p, 'results')
        review = lite.read(made['decision'])
        finding = dict(id='F1', category='scientific_error' if blocking else 'suggestion',
            severity='blocking' if blocking else 'nonblocking', source='结果/主要结果汇总.csv',
            location='M,x', observation='Synthetic possible issue', impact='May affect interpretation',
            requested_action='Check current result against definition')
        review.update(verdict='REVISE', context_id='reviewer', reviewer='Synthetic reviewer',
            harness_trace='SYNTHETIC TEST ONLY', reviewed_at='2020-01-01T00:00:00+00:00',
            recommendation='HOLD', findings=[finding], blocking_findings=['F1'] if blocking else [])
        lite.write(made['decision'], review)
        self.decision = Path(made['decision'])
        return review

    def respond(self, action='DECLINE', blocking=True):
        self.initial(blocking)
        made = rd.prepare(self.p, 'results')
        self.response_path = Path(made['response'])
        response = lite.read(self.response_path)
        response['responses'][0].update(action=action, reason='Existing evidence addresses the concern',
            evidence=self.evidence(), rerun=dict(required=False, affected_blocks=[], estimated_minutes=0,
                                                reason='Existing evidence is sufficient; no computation'))
        lite.write(self.response_path, response)
        return response

    def final(self, resolution='CLARIFIED'):
        original, response = rd.paths(self.p, 'results')
        review = lite.read(self.decision)
        review.update(verdict='PASS', findings=[], blocking_findings=[], recommendation='WRITE',
            input_sha256=lite.manifest(self.p), discussion_review=dict(
                initial_review_sha256=lite.sha(original), response_sha256=lite.sha(response),
                findings=[dict(finding_id='F1', resolution=resolution,
                    reason='Independent verification of current evidence', evidence=self.evidence())]))
        for item in review['checks'].values():
            item.update(status='PASS', evidence=self.evidence())
        lite.write(self.decision, review)
        return review

    def check(self):
        with patch('agent.review.r_review_gate._static', return_value=({}, ['author'])):
            return lite.check_review(self.root, self.p, 'results')

    def test_declined_false_alarm_can_close_by_independent_clarification(self):
        self.respond()
        self.final('CLARIFIED')
        self.assertEqual(self.check()['recommendation'], 'WRITE')

    def test_accepted_actual_error_can_close_after_fix(self):
        self.respond('ACCEPT')
        self.results('1.02', '.95', '1.09', '.7')
        self.final('FIXED')
        self.assertEqual(self.check()['status'], 'REVIEW_RECORDED')

    def test_partial_response_is_allowed_with_independent_resolution(self):
        self.respond('PARTIAL')
        self.final('CLARIFIED')
        self.check()

    def test_optional_prediction_expansion_can_be_deferred(self):
        self.respond(blocking=False)
        self.final('DEFERRED')
        self.check()

    def test_decline_does_not_close_its_own_blocker(self):
        self.respond()
        self.final()
        value = lite.read(self.decision)
        value['discussion_review'] = {}
        lite.write(self.decision, value)
        with self.assertRaisesRegex(ValueError, '未绑定'):
            self.check()

    def test_author_cannot_sign_independent_resolution(self):
        self.respond()
        value = self.final()
        value['context_id'] = 'author'
        lite.write(self.decision, value)
        with self.assertRaisesRegex(ValueError, '独立上下文'):
            self.check()

    def test_unresolved_or_deferred_blocker_cannot_pass_by_consensus(self):
        self.respond()
        for status in ('UNRESOLVED', 'DEFERRED'):
            self.final(status)
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, '实质问题未解决'):
                self.check()

    def test_decline_cannot_be_called_fixed(self):
        self.respond()
        self.final('FIXED')
        with self.assertRaisesRegex(ValueError, '不采纳'):
            self.check()

    def test_all_findings_need_exactly_one_response(self):
        response = self.respond()
        for replies in ([], response['responses'] * 2):
            lite.write(self.response_path, dict(response, responses=replies))
            with self.assertRaisesRegex(ValueError, '每条意见'):
                rd.response_check(self.p, 'results', lite.manifest(self.p))

    def test_response_change_invalidates_previous_independent_review(self):
        response = self.respond()
        self.final()
        response['responses'][0]['reason'] = 'A newly changed response'
        lite.write(self.response_path, response)
        with self.assertRaisesRegex(ValueError, '未绑定'):
            self.check()

    def test_unchanged_science_still_supplies_frozen_response_for_recheck(self):
        response = self.respond()
        made = lite.prepare_review(self.root, self.p, 'results')
        self.assertTrue(made['reused'])
        self.assertEqual(made['discussion_status'], 'AWAITING_INDEPENDENT_RECHECK')
        packet = lite.read(made['discussion_packet'])
        self.assertEqual(packet['author_response'], response)
        frozen = Path(made['discussion_packet']).read_bytes()
        response['responses'][0]['reason'] = 'Changed explanation'
        lite.write(self.response_path, response)
        self.assertEqual(Path(made['discussion_packet']).read_bytes(), frozen)
        changed = lite.prepare_review(self.root, self.p, 'results')
        self.assertNotEqual(made['discussion_packet'], changed['discussion_packet'])

    def test_unfinished_author_response_does_not_start_another_review(self):
        self.initial()
        rd.prepare(self.p, 'results')
        made = lite.prepare_review(self.root, self.p, 'results')
        self.assertEqual(made['discussion_status'], 'AWAITING_AUTHOR_RESPONSE')
        self.assertNotIn('discussion_packet', made)

    def test_original_opinion_is_frozen_and_tampering_rejected(self):
        self.respond()
        original, _ = rd.paths(self.p, 'results')
        initial = lite.read(original)
        initial['findings'][0]['severity'] = 'nonblocking'
        initial['blocking_findings'] = []
        lite.write(original, initial)
        with self.assertRaisesRegex(ValueError, '冻结版本'):
            rd.prepare(self.p, 'results')

    def test_no_automatic_second_round_or_R_call(self):
        response = self.respond()
        response['round'] = 2
        lite.write(self.response_path, response)
        with patch('agent.analysis.r_execution.run_script') as execute:
            with self.assertRaisesRegex(ValueError, '唯一一轮'):
                rd.response_check(self.p, 'results', lite.manifest(self.p))
            execute.assert_not_called()

    def test_evidence_cannot_point_to_unknown_or_stale_files(self):
        response = self.respond()
        response['responses'][0]['evidence'][0]['source'] = '不存在.csv'
        lite.write(self.response_path, response)
        with self.assertRaisesRegex(ValueError, '受审版本'):
            rd.response_check(self.p, 'results', lite.manifest(self.p))

    def test_expensive_rerun_requires_real_block_and_budget(self):
        response = self.respond()
        response['responses'][0]['rerun'] = dict(required=True, affected_blocks=['fg'], estimated_minutes=40, reason='Needed for a specific bias')
        lite.write(self.response_path, response)
        with self.assertRaisesRegex(ValueError, '现有R执行计划'):
            rd.response_check(self.p, 'results', lite.manifest(self.p))
        lite.write(self.p / '方案/R执行计划.json', dict(blocks=[dict(id='fg')]))
        rd.response_check(self.p, 'results', {'结果/主要结果汇总.csv': lite.sha(self.p / '结果/主要结果汇总.csv')})

    def test_new_review_archives_initial_opinion_before_working_copy_changes(self):
        self.initial()
        self.results('1.02', '.95', '1.09', '.7')
        made = lite.prepare_review(self.root, self.p, 'results')
        original, response = rd.paths(self.p, 'results')
        self.assertTrue(original.is_file())
        self.assertTrue(response.is_file())
        self.assertIn('discussion_inputs', lite.read(made['packet']))
        self.assertEqual(lite.read(original)['findings'][0]['id'], 'F1')

    def test_unstructured_generic_pass_not_accepted_for_new_projects(self):
        made = lite.prepare_review(self.root, self.p, 'results')
        value = lite.read(made['decision'])
        value.update(verdict='PASS', context_id='reviewer', reviewer='Synthetic reviewer', harness_trace='SYNTHETIC',
                     reviewed_at='2020-01-01T00:00:00+00:00', recommendation='WRITE')
        del value['findings']
        lite.write(made['decision'], value)
        with self.assertRaisesRegex(ValueError, 'findings'):
            self.check()

    def test_no_findings_requires_no_extra_conversation(self):
        self.initial()
        review = lite.read(self.decision)
        review.update(findings=[], blocking_findings=[], verdict='PASS', recommendation='WRITE')
        for item in review['checks'].values():
            item.update(status='PASS', evidence=self.evidence())
        lite.write(self.decision, review)
        self.check()
        self.assertEqual(rd.prepare(self.p, 'results')['status'], 'NO_FINDINGS')

    def test_legacy_project_needs_no_new_reply_files(self):
        brief = lite.read(self.p / '方案/研究简表.json')
        del brief['review_policy_version']
        lite.write(self.p / '方案/研究简表.json', brief)
        self.assertEqual(rd.prepare(self.p, 'results')['status'], 'LEGACY_REVIEW_POLICY')

