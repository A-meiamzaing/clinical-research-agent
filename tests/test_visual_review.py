from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,main
import json
from agent.review.visual_review import DOCUMENTS,prepare_review_batch,merge_review_results


class VisualReviewTests(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.project=Path(self.tmp.name)
        (self.project/'交付').mkdir()
        for name in DOCUMENTS:(self.project/'交付'/name).write_bytes(('SYNTHETIC '+name).encode())
        self.calls=[]

    def renderer(self,source,output):
        self.calls.append(source.name);output.mkdir(parents=True);pdf=output/'document.pdf';pdf.write_bytes(b'SYNTHETIC PDF')
        pages=[]
        for i in [1,2]:
            p=output/f'page-{i}.png';p.write_bytes(f'SYNTHETIC PAGE {i}'.encode());pages.append(str(p))
        return dict(pdf=str(pdf),pages=2,page_images=pages,preflight=dict(priority_pages=[2]))

    def batch(self):
        out=self.project/'内部运行/visual';r=prepare_review_batch(self.project,out,self.renderer)
        tasks=[json.loads(Path(e['task_file']).read_text(encoding='utf-8')) for e in [r['main_task']]+r['parallel_review_tasks']]
        results=[dict(task_id=t['task_id'],source_sha256=t['source_sha256'],pdf_sha256=t['pdf_sha256'],reviewed_pages=[1,2],findings=[],status='REVIEWED') for t in tasks]
        return out,r,tasks,results

    def test_prepare_four_independent_tasks_and_main_without_faking_dispatch(self):
        out,r,tasks,results=self.batch()
        self.assertEqual(len(r['parallel_review_tasks']),4);self.assertEqual(self.calls,list(DOCUMENTS))
        self.assertFalse(r['agents_dispatched']);self.assertFalse(r['visual_review_completed'])
        self.assertEqual(tasks[0]['role'],'orchestrator');self.assertEqual(tasks[1]['role'],'independent_review')
        self.assertEqual(tasks[1]['priority_pages'],[2]);self.assertEqual(tasks[1]['all_pages'],[1,2])
        self.assertTrue(Path(tasks[0]['source']).is_relative_to(out/'sources'))
        merged=merge_review_results(out,results)
        self.assertFalse(merged['delivery_review_completed']);self.assertFalse(merged['scientific_acceptance'])

    def test_missing_page_and_changed_current_docx_reject_old_reports(self):
        out,r,tasks,results=self.batch();results[1]['reviewed_pages']=[2]
        with self.assertRaisesRegex(ValueError,'覆盖'):merge_review_results(out,results)
        results[1]['reviewed_pages']=[1,2];Path(tasks[0]['current_source']).write_bytes(b'CHANGED')
        with self.assertRaisesRegex(ValueError,'当前DOCX'):merge_review_results(out,results)

    def test_changed_page_image_rejects_old_reports(self):
        out,r,tasks,results=self.batch();Path(tasks[2]['page_images'][0]['path']).write_bytes(b'CHANGED')
        with self.assertRaisesRegex(ValueError,'页图'):merge_review_results(out,results)

    def test_output_must_be_new_and_inside_project(self):
        with self.assertRaises(ValueError):prepare_review_batch(self.project,self.project/'outside',self.renderer)
        out=self.project/'内部运行/exists';out.mkdir(parents=True)
        with self.assertRaises(ValueError):prepare_review_batch(self.project,out,self.renderer)


if __name__=='__main__':main()
