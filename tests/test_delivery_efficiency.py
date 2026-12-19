import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from datetime import datetime,timezone
from agent.core import lite
from agent.delivery import delivery_flow
from agent.core.hash_diff import changed_keys
from tests import test_journal_focus as journal_fixture

class EfficiencyTests(unittest.TestCase):
    def test_hash_diff_exposes_added_removed_modified(self):
        self.assertEqual(changed_keys({'old':'a','same':'x','edit':'0'},{'new':'b','same':'x','edit':'1'}),{'added':['new'],'removed':['old'],'modified':['edit']})

    def test_review_error_shows_changed_input(self):
        review=dict(producer_context_ids=['author'],context_id='review',reviewer='reviewer',harness_trace='trace',phase='delivery',role='independent_review',reviewed_at=datetime.now(timezone.utc).isoformat(),input_sha256={'稿件':'old'})
        with patch.object(lite,'manifest',return_value={'稿件':'new'}),patch.object(lite,'file',return_value=Path('unused')),patch.object(lite,'read',side_effect=[review,{'producer_context_ids':['author']}]):
            with self.assertRaisesRegex(ValueError,'changed_keys.*稿件'):lite.check_review('.', '.', 'delivery')

    def test_freeze_then_changed_manuscript_is_invalid(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)
            for name,content in [('方案/研究简表.json',json.dumps({'delivery_flow_version':1})),('交付/manuscript.docx','candidate'),('结果/主要结果汇总.csv','n\n2')]:
                (p/name).parent.mkdir(parents=True,exist_ok=True);(p/name).write_text(content,encoding='utf-8')
            spec=p/'selfcheck.json';spec.write_text(json.dumps(dict(content_ready=True,visual_ready=True,context_id='author',notes='Actual self-check evidence')),encoding='utf-8')
            with patch('agent.delivery.delivery_assembly.check',return_value={}):delivery_flow.freeze(p,spec)
            delivery_flow.require_frozen(p)
            (p/'交付/manuscript.docx').write_text('changed')
            with self.assertRaisesRegex(ValueError,'changed_keys.*manuscript'):delivery_flow.require_frozen(p)

    def test_staged_companions_cannot_skip_journal_binding(self):
        with patch.object(delivery_flow,'require_frozen',return_value={}),patch.object(delivery_flow,'enabled',return_value=True),patch('agent.writing.journal_focus.check',return_value={'status':'LEGACY_POLICY'}):
            with self.assertRaisesRegex(ValueError,'期刊推荐'):delivery_flow.build_companions('.', '.', 'unused.json')

class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.fixture=journal_fixture.JournalTests('test_complete_paginated_collection_and_profile')
        self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.root=self.fixture.root;self.profile=self.fixture.profile;self.fetch=self.fixture.fetch

    def test_collection_reuses_verified_same_day_cache(self):
        from agent.writing import journal_focus as jf
        self.profile()
        calls=[]
        def fetch(endpoint,params,key):
            calls.append((endpoint,params));return self.fetch(endpoint,params,key)
        result=jf.collect(self.root,self.root/'request.json',fetch=fetch,reuse=True,page_size=2)
        self.assertTrue(result['reused']);self.assertEqual(len(calls),1);self.assertEqual(calls[0][1]['retmax'],0)

    def test_alias_probed_before_fetching_and_mapping_cached(self):
        from agent.writing import journal_focus as jf
        from agent.literature.daily_knowledge import save
        save(self.root/'alias.json',dict(journal='Unindexed name',journal_aliases=['Indexed Journal'],data_level='SYNTHETIC'))
        calls=[]
        def fetch(endpoint,params,key):
            calls.append((endpoint,dict(params)))
            if endpoint=='esearch.fcgi' and 'Unindexed' in params['term']:return b'{"esearchresult":{"count":"0","idlist":[]}}'
            return self.fetch(endpoint,params,key)
        result=jf.collect(self.root,self.root/'alias.json',fetch=fetch)
        self.assertEqual(result['journal_term'],'Indexed Journal')
        self.assertEqual([p['retmax'] for e,p in calls[:2]],[0,0])
        self.assertTrue((self.root/jf.CACHE/'刊名检索映射.json').exists())
