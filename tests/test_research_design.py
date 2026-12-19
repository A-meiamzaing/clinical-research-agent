"""合成文件只测试交接结构，不是论文、真实文献或科学通过证据。"""
import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.research.research_design import INPUTS, DIMENSIONS, QUESTION_FIELDS, ROUTES, JOURNAL_IDS
from agent.research.research_design import check_design, input_issues, source_manifest, prepare


class DesignTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ('方案', '文献', '结果', '复核'):
            (self.root / name).mkdir()
        (self.root / '文献/synthetic.txt').write_text('SYNTHETIC TEST ONLY: not a real study.', encoding='utf-8')
        (self.root / '结果/synthetic_feasibility.csv').write_text('synthetic_only,n\ntest,1\n', encoding='utf-8')
        def source(id, path, level):
            value = dict(id=id, path=path, sha256=hashlib.sha256((self.root / path).read_bytes()).hexdigest(), reading_level=level)
            if level == 'r_aggregate':
                value['data_level'] = 'aggregate'
            else:
                value['url'] = 'https://example.org/synthetic-test-only'
            return value
        self.documents = {}
        for role, relative in INPUTS.items():
            self.documents[role] = dict(schema_version=1, role=role, status='READY', context_id='synthetic_' + role,
                sources=[source('S', '文献/synthetic.txt', 'abstract')])
        for journal_id in sorted(JOURNAL_IDS):
            path = '文献/synthetic_search_' + journal_id + '.json'
            (self.root / path).write_text(json.dumps(dict(synthetic_test_only=True, journal_id=journal_id, esearchresult=dict(count='1', idlist=['SYNTHETIC']))), encoding='utf-8')
            self.documents['frontier_literature']['sources'].append(source('SEARCH_' + journal_id, path, 'metadata'))
        self.documents['frontier_literature'].update(journal_coverage=[dict(journal_id=id, status='SEARCHED', evidence_ids=['SEARCH_' + id]) for id in sorted(JOURNAL_IDS)],
            concepts=[dict(concept_id='CONCEPT', clinical_relevance='A specific synthetic clinical problem', known_answer='Known synthetic answer', remaining_gap='Remaining synthetic gap', evidence_ids=['S'])])
        self.documents['research_architect'].update(clinical_problem='Specific synthetic problem', gap='Specific synthetic gap',
            validation_plan='Prespecified synthetic validation plan', overlap_with_existing='Synthetic comparison with existing work',
            primary_question={k:('association' if k == 'objective_type' else 'Synthetic definition of ' + k) for k in QUESTION_FIELDS},
            nearest_studies=[dict(source_id='S', existing_answer='Synthetic existing answer', remaining_gap='Synthetic increment')],
            innovation_routes=[dict(route_id=r, decision='IN_SCOPE', rationale='Synthetic reason') for r in sorted(ROUTES)],
            alternative_hypotheses=['Synthetic alternative interpretation'])
        self.documents['data_opportunity']['sources'].append(source('R', '结果/synthetic_feasibility.csv', 'r_aggregate'))
        self.documents['data_opportunity'].update(fields=[dict(concept='Synthetic concept',source_file='not-opened.csv',column='explicit_synthetic_column',unit='synthetic units',time_role='before synthetic outcome',metadata_evidence_id='S')],unavailable_resources=[],r_feasibility_evidence=['R'],precision_basis='Explicit synthetic precision justification')
        self.documents['mechanism_evidence'].update(chains=[dict(edge_id='E', **{'from':'Synthetic exposure','to':'Synthetic process'}, evidence_ids=['S'],cohort_measured=False,hypothesis_only=True,expected_pattern='Synthetic pattern',alternatives='Synthetic alternative')],discussion_plan=['Connect the measured node to the published evidence boundary'])
        self.save()
        self.approve()

    def save(self):
        for role, path in INPUTS.items():
            (self.root / path).write_text(json.dumps(self.documents[role]), encoding='utf-8')

    def approve(self):
        self.review = dict(verdict='PASS',reviewer='synthetic independent review',reviewer_context_id='synthetic_independent_context',reviewed_at='2026-10-30T12:00:00+08:00',independence_confirmed=True,input_sha256=source_manifest(self.root),dimensions={key:dict(status='PASS',evidence=[dict(source_id='S',location='synthetic fixture line 1',reason='Synthetic test structure only')]) for key in DIMENSIONS})
        self.save_review()

    def save_review(self):
        (self.root / '复核/独立研究设计审查.json').write_text(json.dumps(self.review),encoding='utf-8')

    def test_complete_synthetic_structure_passes(self):
        self.assertEqual(check_design(self.root)['verdict'], 'PASS')

    def test_missing_input_blocks(self):
        (self.root / INPUTS['research_architect']).unlink()
        with self.assertRaisesRegex(ValueError, '缺少'):
            check_design(self.root)

    def test_missing_journal_blocks(self):
        self.documents['frontier_literature']['journal_coverage'].pop()
        self.save()
        self.approve()
        with self.assertRaisesRegex(ValueError, '19刊覆盖不完整'):
            check_design(self.root)

    def test_duplicate_journal_blocks(self):
        rows = self.documents['frontier_literature']['journal_coverage']
        rows[-1] = copy.deepcopy(rows[0])
        self.save()
        self.approve()
        with self.assertRaisesRegex(ValueError, '期刊覆盖编号重复'):
            check_design(self.root)

    def test_journal_without_saved_search_evidence_blocks(self):
        self.documents['frontier_literature']['journal_coverage'][0]['evidence_ids'] = []
        self.save()
        self.approve()
        with self.assertRaisesRegex(ValueError, '已保存检索来源'):
            check_design(self.root)

    def test_unavailable_journal_remains_pending(self):
        self.documents['frontier_literature']['journal_coverage'][0]['status'] = 'UNAVAILABLE'
        self.save()
        self.approve()
        with self.assertRaisesRegex(ValueError, 'J01来源不可用'):
            check_design(self.root)

    def test_abstract_cannot_prove_journal_search(self):
        self.documents['frontier_literature']['journal_coverage'][0]['evidence_ids'] = ['S']
        self.save()
        self.approve()
        with self.assertRaisesRegex(ValueError, '摘要不能冒充检索凭据'):
            check_design(self.root)

    def test_empty_scaffold_and_author_pass_block(self):
        for status in ('PENDING', 'PASS'):
            self.documents['research_architect']['status'] = status
            self.save()
            with self.assertRaisesRegex(ValueError, 'READY'):
                check_design(self.root)

    def test_all_innovation_routes_required(self):
        self.documents['research_architect']['innovation_routes'].pop()
        self.save()
        self.approve()
        with self.assertRaisesRegex(ValueError, '三条创新路线'):
            check_design(self.root)

    def test_question_time_required(self):
        self.documents['research_architect']['primary_question']['time_zero'] = ''
        self.save()
        self.approve()
        with self.assertRaisesRegex(ValueError, '主要问题'):
            check_design(self.root)

    def test_unmeasured_mechanism_cannot_be_proved(self):
        self.documents['mechanism_evidence']['chains'][0]['hypothesis_only'] = False
        self.save()
        self.approve()
        with self.assertRaisesRegex(ValueError, '未测机制'):
            check_design(self.root)

    def test_metadata_cannot_replace_r_feasibility(self):
        self.documents['data_opportunity']['r_feasibility_evidence'] = ['S']
        self.save()
        self.approve()
        with self.assertRaisesRegex(ValueError, 'R实测可行性'):
            check_design(self.root)

    def test_self_review_blocks(self):
        self.review['reviewer_context_id'] = self.documents['research_architect']['context_id']
        self.save_review()
        with self.assertRaisesRegex(ValueError, '自审'):
            check_design(self.root)

    def test_changed_input_invalidates_review(self):
        self.documents['research_architect']['gap'] = 'A changed synthetic gap'
        self.save()
        with self.assertRaisesRegex(ValueError, '旧PASS失效'):
            check_design(self.root)

    def test_changed_source_blocks(self):
        (self.root / '文献/synthetic.txt').write_text('changed synthetic source', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'SHA256'):
            check_design(self.root)

    def test_unsafe_source_stops_before_read(self):
        for path in ('../outside.txt', '文献/.secrets/key.txt', '方案/ukbdata.csv', '内部数据/private.csv'):
            with self.subTest(path=path):
                self.documents['research_architect']['sources'][0]['path'] = path
                self.save()
                self.assertTrue(input_issues(self.root))
                with self.assertRaises(ValueError):
                    check_design(self.root)

    def test_missing_dimension_evidence_blocks(self):
        self.review['dimensions']['mechanism']['evidence'] = []
        self.save_review()
        with self.assertRaisesRegex(ValueError, 'mechanism'):
            check_design(self.root)

    def test_malformed_nested_objects_do_not_pass(self):
        self.documents['frontier_literature']['concepts'] = ['bad type']
        self.save()
        with self.assertRaisesRegex(ValueError, '结构错误'):
            check_design(self.root)

    def test_prepare_pending_does_not_overwrite_independent_review(self):
        path = self.root / '复核/独立研究设计审查.json'
        original = path.read_bytes()
        result = prepare(self.root, self.root, self.root / 'packet')
        self.assertEqual(result['verdict'], 'PENDING')
        self.assertFalse(result['scientific_analysis_executed'])
        self.assertEqual(path.read_bytes(), original)


if __name__ == '__main__':
    unittest.main(verbosity=2)
