import copy
import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from agent.literature import daily_knowledge as kb
from agent.literature import topic_literature as tl
from agent.research.topic_context import validate_task
import test_daily_knowledge as fixtures

XML=fixtures.XML


class TopicLiteratureTests(unittest.TestCase):
    def setup_root(self, root):
        self.helper=fixtures.KnowledgeTests()
        self.helper.setup_root(root)
        self.state=kb.collect(root,fetch=self.helper.fetch)
        self.packet=self.helper.packet(self.state)
        kb.save(root/'cards.json',self.packet)
        kb.publish(root,root/'cards.json')

    def plan(self, root):
        spec=dict(question='Synthetic exposure and outcome', data_level='SYNTHETIC',
                  search_scope='All PubMed; explicit five query branches',stopping_rule='Report caps and unresolved coverage',
                  queries=[dict(query_id='Q'+str(i),purpose=p,term='synthetic_'+p,rationale='Evidence needed for '+p) for i,p in enumerate(tl.PURPOSES)])
        kb.save(root/'request.json',spec)
        result=tl.prepare(root,root/'request.json',root/'内部运行/test_plan')
        return Path(result['packet'])

    def build_spec(self, root):
        scope=root/'资料/选题边界/scope.md';scope.parent.mkdir(parents=True);scope.write_text('User specified synthetic exposure and outcome.',encoding='utf-8')
        capability=root/'资料/选题能力/capability.json'
        kb.save(capability,{k:['unknown'] for k in ('domains','measurement_times','repeat_visits','outcome_linkage','limitations')})
        spec=dict(question='User specified synthetic exposure and outcome', selection_rationale='Use one verified synthetic source',
                  selected_pmids=['1'], user_scope=scope.relative_to(root).as_posix(), capability_summary=capability.relative_to(root).as_posix(),
                  data_level='SYNTHETIC',design_basis=[dict(aspect='time_zero',action='adapt',decision='Align baseline measurement and follow-up',
                        rationale='Avoid future information',data_applicability='Measurement timing must be available',evidence_pmids=['1'])])
        kb.save(root/'build.json',spec)
        return spec

    def test_search_reads_actual_card_and_latest_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.setup_root(root)
            result=tl.search(root,['Repeated','not_present'])
            self.assertEqual(result['total_matches'],1)
            self.assertEqual(result['matches'][0]['pmid'],'1')
            revised=copy.deepcopy(self.packet);revised['cards'][0]['update_reason']='New evidence interpretation';revised['cards'][0]['conclusion']='Updated clear conclusion'
            kb.save(root/'revision.json',revised);kb.publish(root,root/'revision.json')
            result=tl.search(root,['Repeated'])
            self.assertEqual(result['total_matches'],1)
            self.assertEqual(result['matches'][0]['conclusion'],'Updated clear conclusion')

    def test_library_detects_candidate_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.setup_root(root)
            kb.save(Path(self.state['output_dir'])/'候选文献.json',[])
            with self.assertRaises(ValueError):tl.search(root,['Repeated'])

    def test_library_detects_index_text_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.setup_root(root)
            index=root/kb.KB/'知识索引.json';items=kb.read(index);items[0]['conclusion']='invented';kb.save(index,items)
            with self.assertRaises(ValueError):tl.search(root,['Repeated'])

    def test_plan_requires_all_five_branches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.setup_root(root);self.plan(root)
            value=kb.read(root/'request.json');value['queries'][0]['purpose']='nearest';kb.save(root/'bad.json',value)
            with self.assertRaises(ValueError):tl.prepare(root,root/'bad.json',root/'内部运行/bad_plan')

    def test_topic_retrieval_paginates_and_preserves_daily_pointer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.setup_root(root);plan=self.plan(root)
            original=(root/kb.CACHE/'最新采集.json').read_bytes()
            def fetch(endpoint,params,key):
                if endpoint=='esearch.fcgi':
                    self.assertNotIn('crdt',params['term'])
                    return json.dumps(dict(esearchresult=dict(count='2',idlist=[str(params['retstart']+1)]))).encode()
                pmid=params['id'];return XML.replace(b'<PMID>1</PMID>',f'<PMID>{pmid}</PMID>'.encode()).replace(b'10.1234/test',('10.1234/test'+pmid).encode())
            state=tl.collect(root,plan,fetch=fetch,page_size=1,max_pages=2)
            self.assertEqual(state['status'],'COLLECTED')
            self.assertEqual(state['candidate_count'],2)
            self.assertEqual(state['calls'],20)
            self.assertTrue(all(q['fetched']==2 for q in state['queries']))
            self.assertEqual((root/kb.CACHE/'最新采集.json').read_bytes(),original)
            self.assertEqual(len(kb.read(Path(state['output_dir'])/'候选文献.json')[0]['query_ids']),5)

    def test_budget_failure_keeps_partial_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.setup_root(root);plan=self.plan(root)
            state=tl.collect(root,plan,fetch=lambda endpoint,params,key: json.dumps(dict(esearchresult=dict(count='1',idlist=['1']))).encode() if endpoint=='esearch.fcgi' else XML,call_budget=2)
            self.assertEqual(state['status'],'FAILED')
            self.assertEqual(state['candidate_count'],1)
            self.assertFalse(state['coverage_complete'])

    def test_normal_cap_is_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.setup_root(root);plan=self.plan(root)
            def fetch(endpoint,params,key):
                return json.dumps(dict(esearchresult=dict(count='2',idlist=['1']))).encode() if endpoint=='esearch.fcgi' else XML
            state=tl.collect(root,plan,fetch=fetch,page_size=1,max_pages=1)
            self.assertEqual(state['status'],'PARTIAL')
            self.assertFalse(state['coverage_complete'])

    def test_topic_candidate_can_publish_only_after_resolved_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.setup_root(root);plan=self.plan(root)
            state=tl.collect(root,plan,fetch=lambda endpoint,params,key: json.dumps(dict(esearchresult=dict(count='1',idlist=['1']))).encode() if endpoint=='esearch.fcgi' else XML)
            packet=self.helper.packet(state);packet['cards'][0]['update_reason']='Added topic-specific interpretation'
            kb.save(root/'topic_card.json',packet)
            self.assertEqual(kb.publish(root,root/'topic_card.json')['cards'],1)

    def test_build_produces_real_isolated_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.setup_root(root);self.build_spec(root)
            result=tl.build(root,root/'build.json',root/'文献/课题证据/test_topic')
            context=validate_task(root,result['packet'])
            self.assertEqual(context['stage'],'discovery')
            packet=kb.read(result['packet'])
            self.assertIn('paper_1',packet['inputs'])
            self.assertIn('prospective cohort',packet['inputs']['paper_1'])
            self.assertFalse(result['models_run'])
            self.assertFalse(any('r_template'==m['kind'] for m in context['materials']))

    def test_fulltext_decision_rejects_abstract(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.setup_root(root);spec=self.build_spec(root)
            spec['design_basis'][0]['requires_full_text']=True;kb.save(root/'build.json',spec)
            with self.assertRaises(ValueError):tl.build(root,root/'build.json',root/'文献/课题证据/test_topic')

    def test_unknown_evidence_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.setup_root(root);spec=self.build_spec(root)
            spec['design_basis'][0]['evidence_pmids']=['999'];kb.save(root/'build.json',spec)
            with self.assertRaises(ValueError):tl.build(root,root/'build.json',root/'文献/课题证据/test_topic')

    def test_modified_query_id_cannot_escape_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.setup_root(root);plan=self.plan(root)
            value=kb.read(plan);value['queries'][0]['query_id']='../escape';kb.save(plan,value)
            with self.assertRaises(ValueError):tl.collect(root,plan,fetch=self.helper.fetch)

    def test_cli_search_reads_string_packet_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.setup_root(root)
            kb.save(root/'search.json',dict(keywords=['Repeated']))
            spec=importlib.util.spec_from_file_location('literature_cli_test',Path(__file__).resolve().parents[1]/"agent" / "cli.py")
            cli=importlib.util.module_from_spec(spec);spec.loader.exec_module(cli)
            cli.ROOT=root
            output=io.StringIO()
            with patch('sys.argv',['python -m agent','knowledge-search','--packet',str(root/'search.json')]),contextlib.redirect_stdout(output):
                self.assertEqual(cli.main(),0)
            self.assertEqual(json.loads(output.getvalue())['total_matches'],1)

    def test_synthetic_plan_never_calls_live_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);self.setup_root(root);plan=self.plan(root)
            with self.assertRaisesRegex(ValueError,'合成'):tl.collect(root,plan)


if __name__=='__main__':unittest.main()
