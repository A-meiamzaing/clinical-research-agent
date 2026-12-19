"""使用临时聚合CSV验证数字账本，不执行R或科研数据分析。"""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from agent.analysis.result_ledger import check_result_ledger
from agent.analysis.result_invariants import issues


class ResultLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / '结果').mkdir()
        self.source = self.root / '结果/model.csv'
        self.source.write_text('term,hr,lower,upper,p,n,events\nx,1.2,1.1,1.3,0.01,1000,50\n', encoding='utf-8')
        def ref(column, value):
            return dict(source_id='S1', row_key={'term': 'x'}, column=column, value=value, tolerance=0)
        self.ledger = dict(version=1, producer_context_ids=['author'], sources=[dict(id='S1', path='结果/model.csv',
            sha256=self.sha(), data_level='aggregate')], results=[dict(id='R1', model_id='M1',
            estimand='synthetic association', unit='hazard_ratio', population_id='P1', kind='hr',
            values={k: ref(c, v) for k, c, v in [('estimate','hr',1.2),('lower','lower',1.1),
                ('upper','upper',1.3),('p','p',0.01),('n','n',1000),('events','events',50)]})], claims=[])

    def sha(self):
        return hashlib.sha256(self.source.read_bytes()).hexdigest()

    def save(self):
        (self.root / '结果/结果数字账本.json').write_text(json.dumps(self.ledger, ensure_ascii=False), encoding='utf-8')

    def check(self):
        self.save()
        return check_result_ledger(self.root)

    def change_source(self, old, new):
        self.source.write_text(self.source.read_text(encoding='utf-8').replace(old,new), encoding='utf-8')
        self.ledger['sources'][0]['sha256'] = self.sha()

    def test_missing_ledger_blocks(self):
        with self.assertRaisesRegex(ValueError, '缺失'):
            check_result_ledger(self.root)

    def test_real_cell_match_is_only_mechanical(self):
        result = self.check()
        self.assertEqual(result['status'], 'MECHANICALLY_VALID')
        self.assertEqual(result['semantic_review'], 'PENDING')
        self.assertFalse(result['scientific_acceptance'])

    def test_wrong_cell_even_plausible_number_rejected(self):
        self.ledger['results'][0]['values']['p']['column'] = 'hr'
        with self.assertRaisesRegex(ValueError, '不一致'):
            self.check()

    def test_changed_source_invalidates_old_ledger(self):
        self.source.write_text(self.source.read_text().replace('1.2','1.4'))
        with self.assertRaisesRegex(ValueError, 'SHA'):
            self.check()

    def test_duplicate_source_id_rejected(self):
        self.ledger['sources'].append(copy.deepcopy(self.ledger['sources'][0]))
        with self.assertRaisesRegex(ValueError, '重复'):
            self.check()

    def test_duplicate_row_key_rejected(self):
        self.source.write_text(self.source.read_text() + 'x,1.2,1.1,1.3,0.01,1000,50\n')
        self.ledger['sources'][0]['sha256'] = self.sha()
        with self.assertRaisesRegex(ValueError, '唯一'):
            self.check()

    def test_giant_tolerance_cannot_hide_mismatch(self):
        self.ledger['results'][0]['values']['estimate'].update(value=9,tolerance=100)
        with self.assertRaisesRegex(ValueError, '容差'):
            self.check()

    def test_invalid_p_count_and_ci_rejected(self):
        cases=[('p',0.01,428185,'[0,1]'),('n',1000,1000.5,'整数'),
               ('hr',1.2,-1,'正数'),('upper',1.3,1.0,'区间')]
        for column,old,new,message in cases:
            with self.subTest(column=column):
                base=copy.deepcopy(self.ledger)
                text=self.source.read_text()
                vals=text.splitlines()[1].split(',')
                index=text.splitlines()[0].split(',').index(column);vals[index]=str(new)
                self.source.write_text(text.splitlines()[0]+'\n'+','.join(vals)+'\n')
                self.ledger['sources'][0]['sha256']=self.sha()
                role={'hr':'estimate'}.get(column,column)
                self.ledger['results'][0]['values'][role]['value']=new
                with self.assertRaises(ValueError):self.check()
                self.ledger=base;self.source.write_text(text)

    def test_event_count_cannot_exceed_sample(self):
        self.change_source(',1000,50',',1000,2000')
        self.ledger['results'][0]['values']['events']['value']=2000
        with self.assertRaisesRegex(ValueError, '超过'):
            self.check()

    def test_risk_scale_and_competing_target_required(self):
        entry=self.ledger['results'][0]
        entry.update(kind='risk',unit='probability',risk_target='cumulative_incidence',time_horizon_years=10)
        with self.assertRaisesRegex(ValueError, '竞争'):
            self.check()
        entry['competing_event_handling']='death_competing'
        with self.assertRaisesRegex(ValueError, '尺度'):
            self.check()

    def test_lrt_or_joint_hr_cannot_self_claim_clinical_gain(self):
        self.ledger['claims']=[dict(id='C1',kind='clinical_prediction_increment',supporting_result_ids=['R1'])]
        with self.assertRaisesRegex(ValueError, '缺失'):
            self.check()

    def test_signed_lrt_claim_still_needs_actual_prediction_outputs(self):
        self.ledger['claims']=[dict(id='C1',kind='clinical_prediction_increment',supporting_result_ids=['R1'],validation_design='internal validation')]
        self.save()
        folder=self.root/'复核';folder.mkdir()
        manifest={'结果/结果数字账本.json':hashlib.sha256((self.root/'结果/结果数字账本.json').read_bytes()).hexdigest(),
                  '结果/model.csv':self.sha()}
        review=dict(role='independent_review',verdict='PASS',context_id='reviewer',
                    producer_context_ids=['author'],harness_trace='SYNTHETIC fixture only',input_sha256=manifest,
                    claims={'C1':dict(status='PASS',evidence=[dict(source='结果/model.csv',location='2',observation='synthetic')])})
        (folder/'结果主张独立审查.json').write_text(json.dumps(review),encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'LRT不足'):
            check_result_ledger(self.root)

    def test_signed_joint_hr_cannot_replace_interaction(self):
        self.ledger['claims']=[dict(id='C1',kind='synergy',supporting_result_ids=['R1'],scale='multiplicative',interpretation='synthetic')]
        self.save()
        folder=self.root/'复核';folder.mkdir()
        manifest={'结果/结果数字账本.json':hashlib.sha256((self.root/'结果/结果数字账本.json').read_bytes()).hexdigest(),
                  '结果/model.csv':self.sha()}
        review=dict(role='independent_review',verdict='PASS',context_id='reviewer',producer_context_ids=['author'],
                    harness_trace='SYNTHETIC fixture only',input_sha256=manifest,claims={})
        (folder/'结果主张独立审查.json').write_text(json.dumps(review),encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '联合HR不足'):
            check_result_ledger(self.root)

    def test_path_escape_or_individual_table_rejected(self):
        self.ledger['sources'][0]['path']='../outside.csv'
        with self.assertRaises(ValueError):self.check()
        self.ledger['sources'][0]['path']='结果/model.csv'
        self.change_source('term,','eid,')
        with self.assertRaisesRegex(ValueError, '个体主键'):
            self.check()

    def test_invariant_p_shift_and_hr_interval(self):
        p=self.root/'结果/主要结果汇总.csv'
        p.write_text('metric,value\nph_global_p_grip,428185\nx_hr,1.2\nx_lower,1.3\nx_upper,1.4\n',encoding='utf-8')
        found=issues(self.root)
        self.assertTrue(any('[0,1]' in x for x in found))
        self.assertTrue(any('区间' in x for x in found))

    def test_duplicate_json_keys_rejected(self):
        self.save()
        p=self.root/'结果/结果数字账本.json'
        p.write_text(p.read_text().replace('"version": 1','"version": 1, "version": 1'))
        with self.assertRaisesRegex(ValueError, '重复键'):
            check_result_ledger(self.root)


if __name__=='__main__':
    unittest.main()
