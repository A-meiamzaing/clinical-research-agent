"""可改稿版本、去重与审阅边界；仅使用合成文件。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agent.core import lite
from agent.delivery import revisions as rev
from agent.review import review_discussion as rd
from tests import test_lite as fixture


class RevisionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.p=Path(self.tmp.name)
        for name in ('方案','代码','结果','交付','内部数据'):(self.p/name).mkdir()
        lite.write(self.p/'方案/研究简表.json',dict(review_policy_version=2))
        self.script=self.p/'代码/analysis.R'
        self.script.write_text('x <- 1\n# 绘图开始\nprint("blue")\n# 绘图结束\n',encoding='utf-8')
        (self.p/'结果/a.csv').write_text('x\n1\n',encoding='utf-8')
        (self.p/'交付/manuscript.docx').write_bytes(b'SYNTHETIC_v1')
        (self.p/'内部数据/model.rds').write_bytes(b'SYNTHETIC_NO_INDIVIDUALS')

    def start(self,label='v2',scope='editorial'):
        return rev.start(self.p,label,'Synthetic revision',scope)

    def test_manuscript_change_preserves_original_without_model_rerun(self):
        self.start();(self.p/'交付/manuscript.docx').write_bytes(b'SYNTHETIC_v2')
        result=rev.check(self.p)
        self.assertEqual(result['review_scope'],['delivery']);self.assertFalse(result['rerun_required'])
        out=self.p/rev.BASE/'恢复/old'
        rev.restore(self.p,'v2',out)
        self.assertEqual((out/'交付/manuscript.docx').read_bytes(),b'SYNTHETIC_v1')
        self.assertFalse((out/'内部数据').exists())
        self.assertTrue((self.p/'内部数据/model.rds').exists())

    def test_unchanged_source_objects_deduplicated(self):
        self.start();first=len(list((self.p/rev.BASE/'objects').glob('*/*')))
        self.start('v3')
        self.assertEqual(first,len(list((self.p/rev.BASE/'objects').glob('*/*'))))
        self.assertEqual(rev.active(self.p)['parent_revision'],'v2')

    def test_existing_version_cannot_be_overwritten(self):
        self.start()
        with self.assertRaises(FileExistsError):self.start()

    def test_new_analysis_cannot_hide_in_editorial_revision(self):
        self.start();self.script.write_text('x <- 2\n',encoding='utf-8')
        self.assertTrue(rev.check(self.p)['scope_mismatch'])
        with self.assertRaisesRegex(ValueError,'改变分析'):rev.review_binding(self.p,'delivery')

    def test_plot_only_change_does_not_reopen_scientific_review(self):
        self.start();self.script.write_text(self.script.read_text(encoding='utf-8').replace('blue','red'),encoding='utf-8')
        self.assertFalse(rev.check(self.p)['rerun_required'])
        self.assertEqual(rev.review_id(self.p,'results'),'')

    def test_analysis_scope_versions_both_review_phases(self):
        self.start(scope='analysis')
        self.assertEqual(rev.review_id(self.p,'results'),'v2')
        self.assertEqual(rev.check(self.p)['review_scope'],['results','delivery'])

    def test_discussion_rounds_are_per_revision_not_lifetime(self):
        original,_=rd.paths(self.p,'delivery');self.start()
        revised,_=rd.paths(self.p,'delivery')
        self.assertNotEqual(original,revised);self.assertIn('v2',revised.parts)
        self.start('v3');self.assertNotEqual(revised,rd.paths(self.p,'delivery')[0])

    def test_restore_refuses_overwrite_and_path_escape(self):
        self.start()
        for output in (self.p/'交付',self.p/rev.BASE/'恢复'):
            with self.subTest(output=output),self.assertRaises(ValueError):rev.restore(self.p,'v2',output)
        with self.assertRaises(ValueError):self.start('../escape')

    def test_damaged_source_object_is_reported(self):
        self.start();obj=next((self.p/rev.BASE/'objects').glob('*/*'));obj.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'损坏'):rev.check(self.p)


class ReviewRevisionIntegrationTests(unittest.TestCase):
    results=fixture.LiteTests.results

    def setUp(self):fixture.LiteTests.setUp(self)

    def test_editorial_revision_preserves_result_review_binding(self):
        before=lite.manifest(self.p)
        rev.start(self.p,'v2','Synthetic editorial')
        self.assertEqual(before,lite.manifest(self.p))

    def test_analysis_revision_creates_new_packet_and_preserves_old_decision(self):
        old=fixture.LiteTests.sign(self)
        rev.start(self.p,'v2','Synthetic methods revision','analysis')
        value=lite.prepare_review(self.root,self.p,'results')
        decision=lite.read(value['decision'])
        self.assertEqual(decision['revision_id'],'v2');self.assertEqual(decision['verdict'],'PENDING')
        baseline=lite.read(self.p/rev.BASE/'v2.json')
        self.assertEqual(baseline['files']['复核/集中审阅_results.json'],
                         lite.sha(self.p/rev.BASE/'objects'/baseline['files']['复核/集中审阅_results.json'][:2]/baseline['files']['复核/集中审阅_results.json']))

    def test_execution_evidence_does_not_claim_second_full_replay(self):
        brief=lite.read(self.p/'方案/研究简表.json');brief['reproduction_policy_version']=2
        lite.write(self.p/'方案/研究简表.json',brief);lite.write(self.p/'方案/R执行计划.json',{})
        with patch('agent.analysis.r_execution.check_result',return_value=dict(status='PASS')) as actual:
            result=lite.check_replay(self.p,self.root)
        actual.assert_called_once();self.assertFalse(result['independent_full_replay'])

    def test_execution_evidence_failure_still_blocks(self):
        brief=lite.read(self.p/'方案/研究简表.json');brief['reproduction_policy_version']=2
        lite.write(self.p/'方案/研究简表.json',brief);lite.write(self.p/'方案/R执行计划.json',{})
        with patch('agent.analysis.r_execution.check_result',side_effect=ValueError('changed input')):
            with self.assertRaisesRegex(ValueError,'changed input'):lite.check_replay(self.p,self.root)
