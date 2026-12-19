import json
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.writing import writing_templates as wt

ROOT=Path(__file__).resolve().parents[1]


class WritingTemplateTests(unittest.TestCase):
    def test_user_introduction_structure_has_precedence_and_reaches_all_drafts(self):
        loaded=wt.load(ROOT,dict(main_contribution='cohort'))
        path=ROOT/wt.INTRODUCTION_TEMPLATE
        self.assertTrue(loaded['content'].endswith(path.read_text(encoding='utf-8')))
        self.assertEqual(loaded['hashes'][wt.INTRODUCTION_TEMPLATE],hashlib.sha256(path.read_bytes()).hexdigest())
        for item in wt.load(ROOT)['templates']:
            body=(ROOT/wt.BASE/item['file']).read_text(encoding='utf-8').split('## Introduction',1)[1].split('## Methods',1)[0]
            self.assertIn('{{overall_research_idea}}',body)
            self.assertIn('{{parallel_literature_reviews}}',body)
            self.assertNotIn('3段依次',body)

    def test_real_corpus_has_100_unique_qualified_sources(self):
        hashes=wt.verify_corpus(ROOT)
        self.assertEqual(len(hashes),4)
        audit=wt.read(ROOT/wt.CORPUS/'语料审读验收.json')
        self.assertEqual(audit['style_review_count'],100)
        self.assertFalse(audit['science_quality_reviewed'])

    def test_five_templates_are_available(self):
        loaded=wt.load(ROOT)
        self.assertEqual({t['id'] for t in loaded['templates']},wt.TYPES)
        self.assertIn('100篇',loaded['content'])
        self.assertIn('05_临床预测与验证.md',' '.join(loaded['hashes']))

    def test_type_selection_does_not_depend_on_significance(self):
        loaded=wt.load(ROOT,dict(main_contribution='joint',p_value=0.9))
        self.assertEqual([t['id'] for t in loaded['templates']],['joint'])
        self.assertIn('interaction',loaded['content'])

    def test_formal_argument_and_figure_libraries_are_loaded_and_fingerprinted(self):
        loaded=wt.load(ROOT,dict(main_contribution='cohort'))
        for name in [wt.ARGUMENT_LIBRARY,wt.FIGURE_LIBRARY]:
            path=ROOT/name
            self.assertIn(path.read_text(encoding='utf-8'),loaded['content'])
            self.assertEqual(loaded['hashes'][name],hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertIn('无需继续凑篇数',loaded['content'])
        figure=wt.load_figure(ROOT)
        self.assertEqual(set(figure['hashes']),{wt.ARGUMENT_RULES,wt.FIGURE_LIBRARY})
        self.assertIn('主观察与关键竞争解释',figure['content'])

    def test_default_omits_optional_experience_rules_and_counterexamples(self):
        loaded=wt.load(ROOT,dict(main_contribution='cohort'))
        rules=(ROOT/wt.EXPERIENCE_RULES).read_text(encoding='utf-8')
        self.assertNotIn(rules,loaded['content'])
        self.assertNotIn('## W01 ',loaded['content'])
        self.assertNotIn('## R01 ',loaded['content'])
        self.assertNotIn(wt.EXPERIENCE_RULES,loaded['hashes'])
        self.assertNotIn(wt.COUNTEREXAMPLE_LIBRARY,loaded['hashes'])
        self.assertEqual(loaded['experience_selection'],dict(experience_rules=False,experience_ids=[]))

    def test_short_rules_only_are_opt_in_and_fingerprinted(self):
        loaded=wt.load(ROOT,dict(main_contribution='cohort',experience_rules=True))
        path=ROOT/wt.EXPERIENCE_RULES
        self.assertIn(path.read_text(encoding='utf-8'),loaded['content'])
        self.assertIn(wt.EXPERIENCE_RULES,loaded['hashes'])
        self.assertNotIn(wt.COUNTEREXAMPLE_LIBRARY,loaded['hashes'])
        self.assertNotIn('## W01 ',loaded['content'])
        self.assertEqual(loaded['experience_selection'],dict(experience_rules=True,experience_ids=[]))

    def test_selected_experience_ids_load_only_matching_sections(self):
        loaded=wt.load(ROOT,dict(main_contribution='cohort',experience_ids=['W02','W05']))
        library=(ROOT/wt.COUNTEREXAMPLE_LIBRARY).read_text(encoding='utf-8')
        w02=library.split('## W02 ',1)[1].split('## W03 ',1)[0]
        w05=library.split('## W05 ',1)[1].split('## W06 ',1)[0]
        self.assertIn('## W02 '+w02.strip(),loaded['content'])
        self.assertIn('## W05 '+w05.strip(),loaded['content'])
        self.assertNotIn('## W01 ',loaded['content'])
        self.assertNotIn('## W03 ',loaded['content'])
        self.assertNotIn('## R01 ',loaded['content'])
        self.assertNotIn('## 来源、经验与生命周期',loaded['content'])
        self.assertIn((ROOT/wt.EXPERIENCE_RULES).read_text(encoding='utf-8'),loaded['content'])
        self.assertIn(wt.EXPERIENCE_RULES,loaded['hashes'])
        self.assertEqual(loaded['hashes'][wt.COUNTEREXAMPLE_LIBRARY],hashlib.sha256((ROOT/wt.COUNTEREXAMPLE_LIBRARY).read_bytes()).hexdigest())
        self.assertEqual(loaded['experience_selection'],dict(experience_rules=True,experience_ids=['W02','W05']))

    def test_broader_experience_ids_load_only_matching_sections(self):
        ids=['S01','S02','C01','C02','M01','M02','M03']
        loaded=wt.load(ROOT,dict(main_contribution='cohort',experience_ids=ids))
        library=(ROOT/wt.COUNTEREXAMPLE_LIBRARY).read_text(encoding='utf-8')
        for item in ids:
            section=library.split('## '+item+' ',1)[1].split('## ',1)[0]
            self.assertIn('## '+item+' '+section.strip(),loaded['content'])
        for item in ['W01','W02','W10','R01']:
            self.assertNotIn('## '+item+' ',loaded['content'])
        self.assertNotIn('## 来源、经验与生命周期',loaded['content'])
        self.assertEqual(loaded['experience_selection'],dict(experience_rules=True,experience_ids=ids))

    def test_new_writing_cards_are_opt_in_and_parseable(self):
        ids=['W11','W12','W13','S02','C02','M03']
        loaded=wt.load(ROOT,dict(main_contribution='cohort',experience_ids=ids))
        for item in ids:
            self.assertIn('## '+item+' ',loaded['content'])
        for item in ['W01','W10','S01','C01','M01','R01']:
            self.assertNotIn('## '+item+' ',loaded['content'])
        self.assertIn('NO_ANALOGUE/未核状态',loaded['content'])
        self.assertEqual(loaded['experience_selection'],dict(experience_rules=True,experience_ids=ids))

    def test_matrix_workflow_and_reasoning_load_only_when_experience_enabled(self):
        introduction=(ROOT/wt.INTRODUCTION_TEMPLATE).read_text(encoding='utf-8')
        default=wt.load(ROOT,dict(main_contribution='cohort'))
        for name in [wt.MATRIX_WORKFLOW,wt.WRITING_REASONING]:
            self.assertNotIn(name,default['hashes'])
            self.assertNotIn((ROOT/name).read_text(encoding='utf-8'),default['content'])
        for profile in [dict(main_contribution='cohort',experience_rules=True),
                        dict(main_contribution='cohort',experience_ids=['S01']),
                        dict(main_contribution='cohort',experience_ids=['W10'])]:
            loaded=wt.load(ROOT,profile)
            for name in [wt.MATRIX_WORKFLOW,wt.WRITING_REASONING]:
                path=ROOT/name
                self.assertIn(path.read_text(encoding='utf-8'),loaded['content'])
                self.assertEqual(loaded['hashes'][name],hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertTrue(loaded['content'].endswith(introduction))

    def test_card_comparison_keeps_common_guidance_and_changes_only_selected_cards(self):
        control=wt.load(ROOT,dict(main_contribution='cohort',experience_rules=True))
        treated=wt.load(ROOT,dict(main_contribution='cohort',experience_rules=True,experience_ids=['M01']))
        cards=wt.experience_sections((ROOT/wt.COUNTEREXAMPLE_LIBRARY).read_text(encoding='utf-8'),['M01'])
        self.assertNotIn('## M01 ',control['content'])
        self.assertEqual(treated['content'].replace(cards+'\n\n','',1),control['content'])
        self.assertEqual({k:v for k,v in treated['hashes'].items() if k!=wt.COUNTEREXAMPLE_LIBRARY},control['hashes'])

    def test_unknown_broader_ids_rejected_and_default_still_off(self):
        loaded=wt.load(ROOT,dict(main_contribution='cohort'))
        self.assertEqual(loaded['experience_selection'],dict(experience_rules=False,experience_ids=[]))
        self.assertNotIn(wt.MATRIX_WORKFLOW,loaded['hashes'])
        for value in ['S03','C03','M04','X01','S1','s01']:
            with self.assertRaises(ValueError):
                wt.load(ROOT,dict(main_contribution='cohort',experience_ids=[value]))

    def test_selected_experience_keeps_introduction_final(self):
        loaded=wt.load(ROOT,dict(main_contribution='cohort',experience_ids=['W10']))
        introduction=(ROOT/wt.INTRODUCTION_TEMPLATE).read_text(encoding='utf-8')
        self.assertTrue(loaded['content'].endswith(introduction))
        self.assertLess(loaded['content'].index('## W10 '),loaded['content'].index(introduction))
        self.assertEqual(loaded['hashes'][wt.INTRODUCTION_TEMPLATE],hashlib.sha256((ROOT/wt.INTRODUCTION_TEMPLATE).read_bytes()).hexdigest())

    def test_invalid_experience_selections_rejected(self):
        for profile in [dict(main_contribution='cohort',experience_rules='yes'),
                        dict(main_contribution='cohort',experience_rules=1),
                        dict(main_contribution='cohort',experience_ids='W01'),
                        dict(main_contribution='cohort',experience_ids=[1]),
                        dict(main_contribution='cohort',experience_ids=['W01','W01']),
                        dict(main_contribution='cohort',experience_ids=['W14']),
                        dict(main_contribution='cohort',experience_ids=['R01'])]:
            with self.assertRaises(ValueError):wt.load(ROOT,profile)

    def test_missing_facts_are_not_invented(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'内部运行') as tmp:
            base=Path(tmp);spec=base/'spec.json'
            spec.write_text(json.dumps(dict(profile=dict(main_contribution='cohort',selection_reason='Synthetic main association'),facts=dict(exposure='SYNTHETIC EXPOSURE'))),encoding='utf-8')
            result=wt.prepare(ROOT,spec,base/'new')
            self.assertFalse(result['scientific_acceptance'])
            self.assertIn('main_estimate',result['missing_slots'])
            self.assertEqual(result['experience_selection'],dict(experience_rules=False,experience_ids=[]))
            self.assertIn('SYNTHETIC EXPOSURE',(base/'new/manuscript_draft.md').read_text(encoding='utf-8'))
            manifest=json.loads((base/'new/模板选择.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['experience_selection'],dict(experience_rules=False,experience_ids=[]))

    def test_unknown_fact_and_unsupported_type_rejected(self):
        with self.assertRaises(ValueError):wt.load(ROOT,dict(main_contribution='choose_significant'))
        with tempfile.TemporaryDirectory(dir=ROOT/'内部运行') as tmp:
            base=Path(tmp);spec=base/'spec.json'
            spec.write_text(json.dumps(dict(profile=dict(main_contribution='cohort',selection_reason='Synthetic'),facts=dict(unknown='invented'))),encoding='utf-8')
            with self.assertRaises(ValueError):wt.prepare(ROOT,spec,base/'new')

    def test_corpus_changed_before_model_use_rejected(self):
        original=wt.read
        def changed(path):
            value=original(path)
            if Path(path).name=='语料审读验收.json':value['style_review_count']=99
            return value
        with patch.object(wt,'read',side_effect=changed):
            with self.assertRaises(ValueError):wt.load(ROOT)


if __name__=='__main__':unittest.main()
