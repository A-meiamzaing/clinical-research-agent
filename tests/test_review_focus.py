import copy
import unittest
from agent.core import lite
from agent.review import review_focus as rf
from agent.review import review_discussion as rd
from tests import test_review_discussion as fixture


class ReviewFocusTests(unittest.TestCase):
    results=fixture.ReviewDiscussionTests.results
    evidence=fixture.ReviewDiscussionTests.evidence
    initial=fixture.ReviewDiscussionTests.initial

    def setUp(self):
        fixture.ReviewDiscussionTests.setUp(self)
        brief=lite.read(self.p/'方案/研究简表.json');brief['review_policy_version']=2
        lite.write(self.p/'方案/研究简表.json',brief)

    def review(self,blocking=False):
        value=self.initial(blocking=True)
        value.update(review_focus=dict(main_judgment='Main claim has a coherent basis',
            remaining_material_risk='A specific concern' if blocking else 'No unresolved material issue',
            decision_reason='One necessary correction' if blocking else 'Ready; further polish optional'),
            advisory_notes=[dict(topic='Reference pagination',suggestion='Move orphan line if convenient',why_nonblocking='Content remains readable')])
        if blocking:
            value['findings'][0].update(impact_domain='validity',if_unchanged='Incorrect outcome coding biases the primary result',
                minimum_fix='Correct the affected outcome code',verification='Verify revised event counts and primary estimate',root_cause='outcome code mismatch')
        else:value.update(findings=[],blocking_findings=[],verdict='PASS',recommendation='WRITE')
        for item in value['checks'].values():item.update(status='PASS',evidence=self.evidence())
        lite.write(self.decision,value)
        return value

    def test_optional_polish_passes_without_author_response(self):
        from unittest.mock import patch
        self.review()
        with patch('agent.review.r_review_gate._static',return_value=({},['author'])):
            self.assertEqual(lite.check_review(self.root,self.p,'results')['recommendation'],'WRITE')
        self.assertEqual(rd.prepare(self.p,'results')['status'],'NO_FINDINGS')
        self.assertFalse(rd.paths(self.p,'results')[1].exists())

    def test_optional_notes_cannot_force_revision(self):
        value=self.review();value['verdict']='REVISE'
        with self.assertRaisesRegex(ValueError,'可选建议不能'):rf.check(self.p,value)

    def test_new_science_review_skips_style_gate_but_not_numeric_errors(self):
        from unittest.mock import patch
        brief=lite.read(self.p/'方案/研究简表.json');brief['manuscript_review_version']=1
        lite.write(self.p/'方案/研究简表.json',brief);value=self.review()
        self.assertEqual(set(value['checks']),{'key_definitions_and_results','contribution_and_meaning','evidence_story'})
        self.assertIn('不要求该刊已发表相同具体问题',value['instructions'])
        with patch('agent.review.r_review_gate._static',side_effect=AssertionError('Style audit must not block')):
            lite.check_review(self.root,self.p,'results')
            self.results('1.02','.95','1.09','428185')
            value['input_sha256']=lite.manifest(self.p);lite.write(self.decision,value)
            with self.assertRaisesRegex(ValueError,'P值错误'):lite.check_review(self.root,self.p,'results')

    def test_new_review_still_rejects_wrong_code_author(self):
        brief=lite.read(self.p/'方案/研究简表.json');brief['manuscript_review_version']=1
        lite.write(self.p/'方案/研究简表.json',brief)
        lite.write(self.p/'方案/R代码改写映射.json',dict(producer_context_ids=['different-author']))
        self.review()
        with self.assertRaisesRegex(ValueError,'代码作者'):lite.check_review(self.root,self.p,'results')

    def test_blocker_must_explain_consequence_and_minimum_fix(self):
        value=self.review(True)
        for keys in (('if_unchanged','impact'),('minimum_fix','requested_action')):
            changed=copy.deepcopy(value)
            for key in keys:changed['findings'][0].pop(key)
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,'后果'):rf.check(self.p,changed)

    def test_no_duplicate_forms_required_for_material_issue(self):
        value=self.review(True)
        for key in ('if_unchanged','minimum_fix','verification','root_cause','impact_domain'):value['findings'][0].pop(key)
        value['review_focus']={'main_judgment':'Specific material issue in primary evidence'}
        rf.check(self.p,value)

    def test_material_problem_still_creates_required_response(self):
        self.review(True)
        created=rd.prepare(self.p,'results')
        self.assertEqual(lite.read(created['response'])['responses'][0]['finding_id'],'F1')

    def test_same_root_cause_cannot_inflate_issue_count(self):
        value=self.review(True);other=copy.deepcopy(value['findings'][0]);other['id']='F2'
        value['findings'].append(other);value['blocking_findings'].append('F2')
        with self.assertRaisesRegex(ValueError,'同一根因'):rf.check(self.p,value)

    def test_nonblocking_findings_move_out_of_mandatory_responses(self):
        value=self.review(True);value['findings'][0]['severity']='nonblocking'
        with self.assertRaisesRegex(ValueError,'advisory_notes'):rf.check(self.p,value)

    def test_new_blocker_during_recheck_needs_new_evidence(self):
        self.review(True);rd.prepare(self.p,'results')
        value=lite.read(self.decision);value['findings'][0]['id']='NEW';value['blocking_findings']=['NEW']
        with self.assertRaisesRegex(ValueError,'新增阻断'):rf.check(self.p,value)
        value['findings'][0]['new_evidence_reason']='Revision changed the event definition and introduced a new error'
        rf.check(self.p,value)

    def test_no_arbitrary_cap_hides_multiple_real_errors(self):
        value=self.review(True)
        for i in range(2,9):
            item=copy.deepcopy(value['findings'][0]);item.update(id='F'+str(i),root_cause='distinct root '+str(i))
            value['findings'].append(item);value['blocking_findings'].append(item['id'])
        rf.check(self.p,value)

    def test_high_level_judgment_required_even_when_no_issues(self):
        value=self.review();value['review_focus']['main_judgment']=''
        with self.assertRaisesRegex(ValueError,'整体判断'):rf.check(self.p,value)

    def test_existing_policy_remains_compatible(self):
        value=self.review(True)
        lite.write(self.p/'方案/研究简表.json',dict(review_policy_version=1))
        value.pop('review_focus');rf.check(self.p,value)

    def test_reviewed_acceptable_dimension_can_pass_with_evidence_and_reason(self):
        from unittest.mock import patch
        value=self.review()
        value['checks']['claims_and_value'].update(status='REVIEWED_ACCEPTABLE',reason='Observational limits are disclosed; claim stays associative')
        lite.write(self.decision,value)
        with patch('agent.review.r_review_gate._static',return_value=({},['author'])):
            lite.check_review(self.root,self.p,'results')

    def test_acceptable_without_reason_is_not_a_skip(self):
        self.assertFalse(rf.accepted(dict(status='REVIEWED_ACCEPTABLE')))
        self.assertFalse(rf.accepted(dict(status='NOT_RUN',reason='No time')))

    def limitation_final(self,category):
        value=self.review(True);value['findings'][0]['category']=category;lite.write(self.decision,value)
        made=rd.prepare(self.p,'results');reply=lite.read(made['response'])
        reply['responses'][0].update(action='DECLINE',reason='Question is bounded to association',evidence=self.evidence(),
            rerun=dict(required=False,affected_blocks=[],estimated_minutes=0,reason='No new causal claim'))
        lite.write(made['response'],reply)
        value=self.review()
        original,response=rd.paths(self.p,'results')
        value['discussion_review']=dict(initial_review_sha256=lite.sha(original),response_sha256=lite.sha(response),
            findings=[dict(finding_id='F1',resolution='ACCEPTED_LIMITATION',reason='Existing evidence supports bounded claim',evidence=self.evidence())])
        return value

    def test_independent_reviewer_can_accept_bounded_evidence_limitation(self):
        value=self.limitation_final('evidence_gap')
        rd.check_final(self.p,'results',value,lite.manifest(self.p))

    def test_scientific_error_cannot_be_called_acceptable_limitation(self):
        value=self.limitation_final('scientific_error')
        with self.assertRaisesRegex(ValueError,'科学错误'):rd.check_final(self.p,'results',value,lite.manifest(self.p))

