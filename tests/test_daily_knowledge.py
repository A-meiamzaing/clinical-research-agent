import hashlib
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from agent.literature import daily_knowledge as kb
from agent.literature.pubmed import TZ

ABSTRACT = 'A prospective cohort measured repeated exposure before incident disease and found different longitudinal associations.'
XML = f'<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1</PMID><Article><ArticleTitle>Repeated exposure</ArticleTitle><Journal><Title>Test</Title><JournalIssue><PubDate><Year>2026</Year><Month>11</Month><Day>01</Day></PubDate></JournalIssue></Journal><Abstract><AbstractText>{ABSTRACT}</AbstractText></Abstract></Article></MedlineCitation><PubmedData><ArticleIdList><ArticleId IdType="doi">10.1234/test</ArticleId></ArticleIdList></PubmedData></PubmedArticle></PubmedArticleSet>'.encode()


class KnowledgeTests(unittest.TestCase):
    def setup_root(self, root):
        (root / '配置').mkdir()
        (root / '.secrets').mkdir()
        (root / '.secrets/ncbi_api_key.txt').write_text('FAKE_TEST_ONLY')
        (root / '配置/文献雷达检索式.csv').write_text('query_id,domain,term\nR01,cohort,cohort\nR02,infection,infection', encoding='utf-8')
        kb.save(root / '配置/期刊白名单.json', {'journals': []})

    def fetch(self, endpoint, params, key):
        if endpoint == 'esearch.fcgi':
            self.assertIn('[crdt]', params['term'])
            return json.dumps({'esearchresult': {'count': '1', 'idlist': ['1']}}).encode()
        return XML

    def packet(self, state):
        source = Path(state['output_dir'])
        card = dict(pmid='1', reading_level='abstract', knowledge_status='RESOLVED', novelty_claim=False,
                    anchors=[{'excerpt': ABSTRACT, 'supports': 'Repeated measurement design'}],
                    **{k: 'Explicit research reasoning' for k in kb.CARD_FIELDS})
        card['transfer_decision'] = 'method_reference'
        return dict(collection=str(source), source_sha256=hashlib.sha256((source/'候选文献.json').read_bytes()).hexdigest(),
                    selection_summary='Reviewed one synthetic record', cards=[card], rejected=[])

    def test_dedup_and_multiple_queries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); self.setup_root(root)
            state = kb.collect(root, datetime(2026,11,7,7,10,tzinfo=TZ), self.fetch)
            self.assertEqual(state['status'], 'COLLECTED')
            self.assertEqual(state['candidate_count'], 1)
            r = kb.read(Path(state['output_dir'])/'候选文献.json')[0]
            self.assertEqual(set(r['query_ids']), {'R01','R02'})
            self.assertEqual(r['publication']['value'], '2026-11-01')
            state2 = kb.collect(root, datetime(2026,11,8,7,10,tzinfo=TZ), self.fetch)
            self.assertEqual(state2['new_to_library'], 0)

    def test_failure_preserved_no_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); self.setup_root(root)
            def fail(*args): raise RuntimeError('fake failure')
            state=kb.collect(root, fetch=fail)
            self.assertEqual(state['status'],'FAILED')
            db=kb.connect(root/kb.CACHE)
            self.assertEqual(db.execute('SELECT count(*) FROM checkpoints').fetchone()[0],0)
            db.close()

    def test_truncation_not_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); self.setup_root(root)
            def partial(endpoint, params, key):
                return json.dumps({'esearchresult':{'count':'2','idlist':['1']}}).encode() if endpoint=='esearch.fcgi' else XML
            state=kb.collect(root,fetch=partial,max_per_query=1)
            self.assertEqual(state['status'],'PARTIAL')
            self.assertFalse(state['coverage_complete'])

    def test_grounded_card_and_bad_quote(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); self.setup_root(root)
            state=kb.collect(root,fetch=self.fetch)
            value=self.packet(state); packet=root/'packet.json'; kb.save(packet,value)
            result=kb.publish(root,packet)
            self.assertEqual(result['cards'],1)
            self.assertFalse(result['scientific_acceptance'])
            value['cards'][0]['anchors'][0]['excerpt']='This invented result does not exist in the source.'
            kb.save(packet,value)
            with self.assertRaises(ValueError): kb.publish(root,packet)

    def test_missing_topic_value_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); self.setup_root(root)
            state=kb.collect(root,fetch=self.fetch)
            value=self.packet(state); value['cards'][0]['why_useful']=''
            packet=root/'packet.json'; kb.save(packet,value)
            with self.assertRaises(ValueError): kb.publish(root,packet)

    def test_fulltext_requires_real_source_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); self.setup_root(root)
            state=kb.collect(root,fetch=self.fetch)
            value=self.packet(state); card=value['cards'][0]; card['reading_level']='full_text'
            packet=root/'packet.json'; kb.save(packet,value)
            with self.assertRaises(ValueError): kb.publish(root,packet)
            source=Path(state['output_dir'])/'全文/source.txt'; source.parent.mkdir(); source.write_text(ABSTRACT,encoding='utf-8')
            card['full_text_source']=dict(path='全文/source.txt',sha256=hashlib.sha256(source.read_bytes()).hexdigest(),url='https://example.org/paper',legal_basis='synthetic')
            kb.save(packet,value)
            self.assertEqual(kb.publish(root,packet)['cards'],1)

    def test_no_useful_papers_allowed_and_unread_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); self.setup_root(root)
            state=kb.collect(root,fetch=self.fetch)
            value=self.packet(state); value['cards']=[]
            packet=root/'packet.json'; kb.save(packet,value)
            result=kb.publish(root,packet)
            self.assertEqual(kb.read(Path(result['output_dir'])/'研究卡.json')['unreviewed'],1)

    def test_source_tamper_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); self.setup_root(root)
            state=kb.collect(root,fetch=self.fetch)
            value=self.packet(state); packet=root/'packet.json'; kb.save(packet,value)
            (Path(state['output_dir'])/'候选文献.json').write_text('[]')
            with self.assertRaises(ValueError): kb.publish(root,packet)

    def test_pending_and_unclear_status_cannot_enter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); self.setup_root(root)
            state=kb.collect(root,fetch=self.fetch)
            value=self.packet(state); packet=root/'packet.json'
            value['cards'][0]['conclusion']='待补充'
            kb.save(packet,value)
            with self.assertRaises(ValueError): kb.publish(root,packet)
            value=self.packet(state); value['cards'][0]['knowledge_status']='PENDING'
            kb.save(packet,value)
            with self.assertRaises(ValueError): kb.publish(root,packet)


if __name__ == '__main__': unittest.main()
