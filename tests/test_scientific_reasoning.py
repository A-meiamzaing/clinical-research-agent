"""科学主线的真实来源绑定及统计误用反例，均为合成材料。"""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.core import lite
from agent.research import scientific_reasoning as sr
from tests.test_peer_reference import make_peer_project
from tests.test_evidence_sufficiency import make_sufficiency


class ScientificReasoningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = Path(self.tmp.name)
        make_peer_project(self.p)
        brief = lite.read(self.p / '方案/研究简表.json')
        brief.update(scientific_reasoning_version=1, producer_context_ids=['author'])
        lite.write(self.p / '方案/研究简表.json', brief)
        assessment = make_sufficiency(self.p)
        for dimension in assessment['dimensions'].values():
            dimension['peer_card_ids'] = ['peer_card']
        lite.write(self.p / '方案/证据充分性.json', assessment)
        self.plan = dict(version=1, core_question='Synthetic clinical question', contribution=assessment['contribution'],
            target_reader='Clinical readers', alternative_explanation='Geographic confounding',
            discriminating_observation='Contrast across settings', scope_decision='One coherent association story',
            peer_learning=[dict(card_id='peer_card', transferable_strategy='Question to evidence',
                validation_requirement='Heldout where applicable', limitation='Observational evidence', local_adaptation='Respect local timing')],
            routes=[dict(id='main', module='association', purpose='CORE', question='Synthetic association question',
                scientific_gain='Clarify uncertainty', reason='Main aim', stopping_rule='Report regardless of p',
                peer_card_ids=['peer_card'], decision='ADOPT', required_fields=['x','y'], compute_budget_minutes=1,
                feasibility_evidence='Synthetic metadata', validation_plan='Targeted bias checks', requirements={})])
        self.result = dict(version=1, contribution=self.plan['contribution'], evidence=assessment['evidence'],
            effect_meaning={k:dict(status='NOT_ESTIMATED', interpretation='Not estimated; no claim', evidence_ids=[])
                           for k in ('relative','absolute','population')},
            mechanism_applicability='Mechanism remains hypothetical', mechanism_edges=[],
            discussion_strategy='Contribution then comparison and interpretation', unresolved_alternative='Residual confounding',
            discussion_tasks={k:'Synthetic concrete task '+k for k in ('contribution','peer_comparison','mechanism','implication','limitations')})
        self.result['effect_meaning']['relative'].update(status='SUPPORTED', evidence_ids=['primary'])
        self.save()

    def save(self):
        lite.write(self.p / sr.PLAN, self.plan)
        lite.write(self.p / sr.INTERPRETATION, self.result)

    def extra(self, module, requirements):
        item = copy.deepcopy(self.plan['routes'][0])
        item.update(id='extra', module=module, purpose='STRATEGIC', requirements=requirements)
        self.plan['routes'].append(item)
        self.save()
        return item

    def test_single_small_nonsignificant_association_needs_no_omics_or_PAF(self):
        checked = sr.check(self.p, results=True)
        self.assertEqual(checked['adopted_routes'], ['main'])
        self.assertFalse(checked['scientific_acceptance'])

    def test_legacy_has_no_new_requirement(self):
        lite.write(self.p / '方案/研究简表.json', {})
        self.assertEqual(sr.check(self.p)['sources'], {})

    def test_declined_expansion_requires_no_new_fields_or_models(self):
        item = self.extra('mediation', {})
        item.update(decision='DECLINE', required_fields=[])
        self.save()
        sr.check(self.p)

    def test_multiple_core_stories_rejected(self):
        item = self.extra('association', {})
        item['purpose'] = 'CORE'
        self.save()
        with self.assertRaisesRegex(ValueError, '一条'):
            sr.check(self.p)

    def test_mediation_rejects_same_visit_and_reverse_causal_order(self):
        item = self.extra('mediation', dict(interpretation='causal', exposure_window='2010', mediator_window='baseline',
            outcome_window='after 2011', confounding_assumptions='Explicit assumptions',
            exposure_end='2010-12-31', mediator_start='2008-01-01', outcome_start='2011-01-01'))
        for when in ('2008-01-01', '2010-12-31'):
            item['requirements']['mediator_start'] = when
            self.save()
            with self.assertRaisesRegex(ValueError, '时序'):
                sr.check(self.p)
        item['requirements']['interpretation'] = 'statistical'
        self.save()
        sr.check(self.p)

    def test_scoring_requires_split_and_exposure_target(self):
        item = self.extra('metabolic_signature', dict(split_before_preprocessing=False, heldout_or_oof=True,
            selection_target='outcome', batch_plan='Control technical variation', multiplicity='FDR'))
        with self.assertRaisesRegex(ValueError, '样本外'):
            sr.check(self.p)
        item['requirements']['split_before_preprocessing'] = True
        self.save()
        with self.assertRaisesRegex(ValueError, '结局筛选'):
            sr.check(self.p)
        item['requirements']['selection_target'] = 'exposure'
        self.save()
        sr.check(self.p)

    def test_burden_needs_supported_scenario_not_large_HR(self):
        item = self.extra('burden', {k:'Synthetic explicit '+k for k in
            ('target_population','horizon','scenario','support','causal_assumptions','competing_risks')})
        with self.assertRaisesRegex(ValueError, '无数据支持'):
            sr.check(self.p)
        item['requirements']['scenario_supported'] = True
        self.save()
        sr.check(self.p)

    def test_cluster_must_be_baseline_and_outcome_blind(self):
        item = self.extra('clustering', dict(outcome_blinded=False, baseline_only=True,
            stability_validation='Bootstrap stability', clinical_interpretability='Clinical comparison', formal_comparison='Formal interaction'))
        with self.assertRaisesRegex(ValueError, '未来结局'):
            sr.check(self.p)
        item['requirements']['outcome_blinded'] = True
        self.save()
        sr.check(self.p)

    def test_effect_modification_requires_formal_comparison_and_causal_boundary(self):
        self.extra('effect_modification', {})
        with self.assertRaisesRegex(ValueError, '效应修饰'):
            sr.check(self.p)

    def test_infection_spectrum_requires_progression_boundary(self):
        self.extra('infection_spectrum', dict(endpoint_hierarchy='Primary and secondary', multiplicity='FDR'))
        with self.assertRaisesRegex(ValueError, '感染谱'):
            sr.check(self.p)

    def test_external_mechanism_cannot_be_called_local_proof(self):
        self.result['mechanism_edges'] = [dict(claim='Synthetic macrophage mechanism', prediction='A distinguishable observation',
            alternative='Another explanation', boundary='Animal evidence only', evidence_type='animal',
            evidence_ids=[], peer_card_ids=['peer_card'], peer_anchors=[dict(card_id='peer_card',anchor_id='methods')],
            cohort_proves_pathway=True)]
        self.save()
        with self.assertRaisesRegex(ValueError, '证实通路'):
            sr.check(self.p, results=True)
        self.result['mechanism_edges'][0]['cohort_proves_pathway'] = False
        self.save()
        sr.check(self.p, results=True)

    def test_nonexistent_mechanism_anchor_rejected(self):
        self.result['mechanism_edges'] = [dict(claim='Synthetic mechanism', prediction='Observation',alternative='Other',boundary='Unknown',
            evidence_type='review', evidence_ids=[],peer_card_ids=['peer_card'],
            peer_anchors=[dict(card_id='peer_card',anchor_id='invented')], cohort_proves_pathway=False)]
        self.save()
        with self.assertRaisesRegex(ValueError, '原文'):
            sr.check(self.p, results=True)

    def test_unestimated_population_effect_needs_no_fabricated_numbers(self):
        sr.check(self.p, results=True)
        self.result['effect_meaning']['population']['status'] = 'SUPPORTED'
        self.save()
        with self.assertRaisesRegex(ValueError, '效应证据'):
            sr.check(self.p, results=True)

    def test_interpretation_changes_do_not_change_execution_plan(self):
        before = sr.check(self.p)['sources']
        self.result['discussion_strategy'] = 'Revised prose reasoning'
        self.save()
        self.assertEqual(sr.check(self.p)['sources'], before)
        self.assertNotIn(sr.INTERPRETATION, before)

    def test_contribution_drift_and_result_hash_drift_block_interpretation(self):
        self.result['contribution'] = 'A new unsupported story'
        self.save()
        with self.assertRaisesRegex(ValueError, '贡献'):
            sr.check(self.p, results=True)
        self.result['contribution'] = self.plan['contribution']
        self.result['evidence']['primary']['sha256'] = 'stale'
        self.save()
        with self.assertRaisesRegex(ValueError, '版本改变'):
            sr.check(self.p, results=True)

    def test_independent_semantic_review_is_required_and_delivery_reads_docx(self):
        expected = sr.check(self.p, results=True)['sources']
        with self.assertRaisesRegex(ValueError, '独立科学论证'):
            sr.check_review(self.p, 'results', {}, expected)
        review = dict(scientific_reasoning_review={k:dict(status='PASS',evidence=[dict(source=s,location='Synthetic',
            observation='Synthetic independent assessment') for s in (sr.PLAN,sr.INTERPRETATION,'方案/同行对照.json','结果/主要结果汇总.csv')]) for k in sr.REVIEW_ITEMS['results']})
        sr.check_review(self.p,'results',review,expected)
        review['scientific_reasoning_review']['discussion_evidence_depth'] = copy.deepcopy(next(iter(review['scientific_reasoning_review'].values())))
        with self.assertRaisesRegex(ValueError, '实际文稿'):
            sr.check_review(self.p,'delivery',review,expected)

    def test_actual_result_review_freezes_reasoning_and_requires_semantic_signoff(self):
        script = self.p / '代码/analysis.R'
        script.parent.mkdir()
        script.write_text('print("SYNTHETIC ONLY")', encoding='utf-8')
        made = lite.prepare_review(self.p, self.p, 'results')
        packet = lite.read(made['packet'])
        self.assertIn(sr.INTERPRETATION, packet['input_sha256'])
        self.assertIn('mechanism_and_effect_meaning', packet['scientific_reasoning_review'])
        value = lite.read(made['decision'])
        value.update(verdict='PASS',context_id='reviewer',reviewer='Synthetic independent reviewer',
            harness_trace='SYNTHETIC ONLY',reviewed_at='2020-01-01T00:00:00+00:00')
        lite.write(made['decision'], value)
        with self.assertRaisesRegex(ValueError, '独立科学论证'):
            lite.check_review(self.p, self.p, 'results')

    def test_cli_checks_are_readonly_and_never_launch_R(self):
        from tests.test_lite import control
        import io,json
        (self.p / '状态').mkdir()
        before = {p.relative_to(self.p).as_posix():lite.sha(p) for p in self.p.rglob('*') if p.is_file()}
        for command in ('science-plan-check','interpretation-check'):
            with patch.object(control,'ROOT',self.p), patch.object(control,'project_root',return_value=self.p), \
                 patch.object(control,'run_r',side_effect=AssertionError('No real models')), \
                 patch('sys.argv',['python -m agent',command,'UKB999']), patch('sys.stdout',new_callable=io.StringIO) as output:
                self.assertEqual(control.main(),0)
                self.assertFalse(json.loads(output.getvalue())['models_run'])
        after = {p.relative_to(self.p).as_posix():lite.sha(p) for p in self.p.rglob('*') if p.is_file()}
        self.assertEqual(before, after)

