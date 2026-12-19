from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase,main
from unittest.mock import patch
import json
import pymupdf as fitz
from agent.delivery.pdf_preflight import scan_pdf
from agent.visualization.render import render_docx


class PreflightTests(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.base=Path(self.tmp.name)

    def make_pdf(self,path):
        with fitz.open() as doc:
            page=doc.new_page(width=600,height=800);page.insert_text((50,740),'Figure 1. Synthetic test caption')
            page=doc.new_page(width=600,height=800);page.insert_text((300,780),'2')
            page=doc.new_page(width=600,height=800);page.insert_text((50,100),'Ordinary manuscript text.')
            doc.save(str(path))

    def test_geometry_warnings_prioritize_but_all_pages_remain_required(self):
        p=self.base/'test.pdf';self.make_pdf(p);report=self.base/'report.json';r=scan_pdf(p,report)
        self.assertEqual(r['status'],'SCANNED_REQUIRES_VISUAL_REVIEW')
        codes={w['code'] for w in r['warnings']}
        self.assertIn('POSSIBLE_ORPHAN_CAPTION',codes);self.assertIn('FIGURE_CAPTION_WITHOUT_SAME_PAGE_FIGURE',codes)
        self.assertIn('POSSIBLE_BLANK_PAGE',codes);self.assertEqual(r['priority_pages'],[1,2]);self.assertEqual(r['all_pages'],[1,2,3])
        self.assertFalse(r['visual_review_completed']);self.assertTrue(r['pages'][0]['text_lines'][0]['bbox'])
        self.assertEqual(json.loads(report.read_text(encoding='utf-8'))['source_sha256'],r['source_sha256'])

    def test_missing_pymupdf_is_not_run_not_a_clean_scan(self):
        p=self.base/'test.pdf';p.write_bytes(b'SYNTHETIC')
        with patch('agent.delivery.pdf_preflight.importlib.import_module',side_effect=ImportError):r=scan_pdf(p)
        self.assertEqual(r['status'],'NOT_RUN');self.assertFalse(r['visual_review_completed'])

    def test_render_docx_actually_returns_and_writes_preflight(self):
        source=self.base/'source.docx';source.write_bytes(b'SYNTHETIC')
        def export(source,pdf):self.make_pdf(pdf);return 'SYNTHETIC_TEST_RENDERER'
        with patch('agent.visualization.render._export_pdf',side_effect=export):r=render_docx(source,self.base/'out')
        self.assertEqual(r['pages'],3);self.assertEqual(r['preflight']['priority_pages'],[1,2])
        self.assertTrue(Path(r['preflight_path']).exists());self.assertFalse(r['visual_review_completed'])

    def test_continuation_header_warning_records_page_and_bbox(self):
        p=self.base/'tables.pdf'
        with fitz.open() as doc:
            doc.new_page(width=600,height=800);doc.new_page(width=600,height=800);doc.save(str(p))
        calls=[SimpleNamespace(tables=[SimpleNamespace(bbox=(40,500,550,760),extract=lambda:[['Variable','HR']])]),
               SimpleNamespace(tables=[SimpleNamespace(bbox=(40,40,550,250),extract=lambda:[['Group B','1.2']])])]
        with patch.object(fitz.Page,'find_tables',side_effect=calls):r=scan_pdf(p)
        w=[w for w in r['warnings'] if w['code']=='POSSIBLE_CONTINUED_TABLE_MISSING_HEADER']
        self.assertEqual(len(w),1);self.assertEqual(w[0]['page'],2);self.assertEqual(w[0]['bbox'],[40,40,550,250])


if __name__=='__main__':main()
