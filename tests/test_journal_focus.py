"""合成检索、原文和稿件绑定；不联网，不运行科研模型。"""
import copy
import json
import tempfile
import unittest
from datetime import datetime,timedelta
from pathlib import Path
from agent.writing import journal_focus as jf
from agent.literature.daily_knowledge import save,read
from agent.literature.pubmed import TZ

QUOTE='Synthetic source text records a broad clinical theme and a distinct specific research question.'


class JournalTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        (self.root/'.secrets').mkdir();(self.root/'.secrets/ncbi_api_key.txt').write_text('FAKE_ONLY')
        self.project=self.root/'project'
        save(self.project/'方案/研究简表.json',dict(journal_fit_version=1))
        (self.project/'交付').mkdir();(self.project/'交付/manuscript.docx').write_bytes(b'SYNTHETIC NOT A REAL MANUSCRIPT')
        (self.project/'结果').mkdir();(self.project/'结果/主要结果汇总.csv').write_text('synthetic aggregate',encoding='utf-8')

    def source(self,path,base=None):
        base=base or self.root;p=base/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(QUOTE,encoding='utf-8')
        return dict(path=path,sha256=jf.sha(p),url='https://example.org/synthetic',excerpt=QUOTE,legal_basis='SYNTHETIC TEST')

    def fetch(self,endpoint,params,key):
        if endpoint=='esearch.fcgi':
            self.assertIn('[Journal]',params['term']);self.assertIn('[pdat]',params['term'])
            ids=['1','2','3'][params['retstart']:params['retstart']+params['retmax']]
            return json.dumps({'esearchresult':dict(count='3',idlist=ids)}).encode()
        return ('<PubmedArticleSet>'+''.join('<PubmedArticle><MedlineCitation><PMID>'+i+
                '</PMID><Article><ArticleTitle>Synthetic theme</ArticleTitle></Article></MedlineCitation></PubmedArticle>'
                for i in params['id'].split(','))+'</PubmedArticleSet>').encode()

    def profile(self,name='Journal A'):
        save(self.root/'request.json',dict(journal=name,months=6,data_level='SYNTHETIC'))
        state=jf.collect(self.root,self.root/'request.json',fetch=self.fetch,page_size=2)
        folder=Path(state['output_dir']);relative=folder.relative_to(self.root).as_posix()
        official=self.source(relative+'/official.txt')
        value=dict(collection_state=relative+'/采集状态.json',records_sha256=jf.sha(folder/'候选文献.json'),
                   publisher_source=official,editorial_signals=[dict(kind='policy',claim='Broad audience',limits='Synthetic only',source=official)],
                   papers=[],**{k:'Synthetic reasoning' for k in ('topics','workload','writing_style','selection_limits','conclusion')})
        for i in range(1,4):
            value['papers'].append(dict(pmid=str(i),article_type='original_research',source=self.source(relative+f'/{i}.txt'),
                anchors=[dict(location='Discussion para 1',excerpt=QUOTE)],
                **{k:'Same broad theme; different specific question' for k in
                   ('question','contribution','evidence_needed','structure_and_style','transfer_reason','theme_relation')}))
        save(self.root/'profile_request.json',value)
        target=self.root/jf.PROFILE/name
        made=jf.publish(self.root,self.root/'profile_request.json',target)
        self.assertFalse(made['scientific_acceptance'])
        return value,Path(made['profile']).relative_to(self.root).as_posix()

    def recommendation(self):
        paths=[self.profile(n)[1] for n in ('Journal A','Journal B')]
        value=dict(primary_journal='Journal A',candidates=[dict(profile=p,fit='Shared reader problem',gap='Limited external validity',
                   question_difference='Same domain; a different subgroup question') for p in paths],
                   **{k:'Synthetic bounded judgment' for k in ('decision_reason','structure_fit','result_meaning','evidence_sufficiency')})
        value['contribution_case']=dict(status='UNRESOLVED',search_sources=[self.source('文献/search.txt',self.project)],
            closest_sources=[self.source('文献/nearest.txt',self.project)],
            **{k:'Synthetic cross-journal literature reasoning' for k in
               ('known_position','new_question','why_difference_matters','competing_explanation','discriminating_evidence','claim_boundary','search_scope')})
        save(self.root/'recommend.json',value);jf.recommend(self.root,self.project,self.root/'recommend.json')
        return value

    def test_complete_paginated_collection_and_profile(self):
        value,_=self.profile();state,sources=jf.validate_profile(self.root,value)
        self.assertEqual(state['records'],3);self.assertTrue(state['coverage_complete']);self.assertEqual(len(sources),6)

    def test_budget_truncation_is_partial_and_not_a_profile(self):
        value,_=self.profile()
        state=jf.collect(self.root,self.root/'request.json',fetch=self.fetch,page_size=2,max_pages=1)
        self.assertEqual(state['status'],'PARTIAL')
        folder=Path(state['output_dir']);value.update(collection_state=(folder/'采集状态.json').relative_to(self.root).as_posix(),records_sha256=jf.sha(folder/'候选文献.json'))
        with self.assertRaisesRegex(ValueError,'完整窗口'):jf.validate_profile(self.root,value)

    def test_synthetic_cannot_call_real_network(self):
        save(self.root/'request.json',dict(journal='Journal',data_level='SYNTHETIC'))
        with self.assertRaisesRegex(ValueError,'不能真实联网'):jf.collect(self.root,self.root/'request.json')

    def test_failure_preserved_and_key_redacted(self):
        save(self.root/'request.json',dict(journal='Journal',data_level='SYNTHETIC'))
        def fail(*args):raise RuntimeError('Failed FAKE_ONLY')
        value=jf.collect(self.root,self.root/'request.json',fetch=fail)
        self.assertEqual(value['status'],'FAILED');self.assertNotIn('FAKE_ONLY',value['error'])
        self.assertTrue((Path(value['output_dir'])/'采集状态.json').exists())

    def test_profile_needs_source_types_and_broad_theme_relation(self):
        value,_=self.profile()
        for key in ('editorial_signals','theme_relation'):
            bad=copy.deepcopy(value)
            if key=='editorial_signals':bad.pop(key)
            else:bad['papers'][0].pop(key)
            with self.subTest(key=key),self.assertRaises(ValueError):jf.validate_profile(self.root,bad)

    def test_fabricated_editor_quote_is_rejected(self):
        value,_=self.profile();value['editorial_signals'][0]['source']=dict(value['publisher_source'],excerpt='Invented editor preference not in source')
        with self.assertRaisesRegex(ValueError,'摘录'):jf.validate_profile(self.root,value)

    def test_profile_stale_or_fulltext_tampered(self):
        value,_=self.profile();state_path=self.root/value['collection_state'];state=read(state_path)
        state['collected_at']=(datetime.now(TZ)-timedelta(days=46)).isoformat();save(state_path,state)
        with self.assertRaisesRegex(ValueError,'过期'):jf.validate_profile(self.root,value)
        state['collected_at']=datetime.now(TZ).isoformat();save(state_path,state)
        (self.root/value['papers'][0]['source']['path']).write_text('changed')
        with self.assertRaisesRegex(ValueError,'全文'):jf.validate_profile(self.root,value)

    def test_recommendation_keeps_fit_separate_from_unresolved_novelty(self):
        self.recommendation();result=jf.check(self.root,self.project)
        self.assertEqual(result['primary_journal'],'Journal A');self.assertIn('文献/search.txt',result['sources'])
        self.assertEqual(read(self.project/jf.FIT)['contribution_case']['status'],'UNRESOLVED')

    def test_no_specific_same_question_or_automatic_rejection_of_overlap(self):
        value=self.recommendation();value['contribution_case']['status']='SUBSTANTIAL_OVERLAP'
        save(self.root/'revision.json',value);result=jf.recommend(self.root,self.project,self.root/'revision.json')
        self.assertFalse(result['scientific_acceptance']);jf.check(self.root,self.project)

    def test_manuscript_change_invalidates_fit(self):
        self.recommendation();(self.project/'交付/manuscript.docx').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'稿件或结果变化'):jf.check(self.root,self.project)

    def test_missing_or_changed_project_snapshot_rejected(self):
        self.recommendation();value=read(self.project/jf.FIT);path=next(iter(value['project_sources']))
        (self.project/path).write_text('tampered',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'快照'):jf.check(self.root,self.project)
        value['project_sources']={};save(self.project/jf.FIT,value)
        with self.assertRaisesRegex(ValueError,'快照'):jf.check(self.root,self.project)

    def test_contribution_requires_real_search_evidence(self):
        self.recommendation();value=read(self.project/jf.FIT);value['contribution_case']['search_sources']=[];save(self.project/jf.FIT,value)
        with self.assertRaisesRegex(ValueError,'检索凭据'):jf.check(self.root,self.project)

    def test_delivery_review_needs_manuscript_and_actual_journal_evidence(self):
        save(self.project/'方案/研究简表.json',dict(journal_fit_version=1,manuscript_review_version=1))
        value=dict(checks=dict(structure_content_and_journal_fit=dict(status='PASS',evidence=[dict(source=jf.FIT)])))
        with self.assertRaisesRegex(ValueError,'阅读快照'):jf.check_review(self.project,value)
        evidence=value['checks']['structure_content_and_journal_fit']['evidence']
        evidence.extend([dict(source='交付/manuscript.docx'),dict(source='文献/期刊对照/test/source.txt')])
        jf.check_review(self.project,value)

    def test_outside_path_rejected_and_legacy_unchanged(self):
        with self.assertRaises(ValueError):jf.local(self.root,'../escape.txt',jf.CACHE)
        save(self.project/'方案/研究简表.json',{})
        self.assertEqual(jf.check(self.root,self.project)['status'],'LEGACY_POLICY')


if __name__=='__main__':unittest.main()
