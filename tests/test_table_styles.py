import tempfile
import unittest
from pathlib import Path
from docx import Document
from docx.oxml import OxmlElement
from agent.writing.table_styles import apply_three_line, audit_three_line, W


class TableStyleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'test.docx'
        self.doc = Document()
        self.table = self.doc.add_table(rows=3, cols=2)
        for i, row in enumerate(self.table.rows):
            for j, cell in enumerate(row.cells):
                cell.text = f'{i},{j}: HR 1.04 (0.95–1.14)'

    def test_explicit_three_lines_preserve_text(self):
        before = self.table._tbl.xpath('.//w:t/text()')
        self.table.style = 'Table Grid'
        apply_three_line(self.table)
        self.assertEqual(before, self.table._tbl.xpath('.//w:t/text()'))
        self.doc.save(self.path)
        self.assertEqual(audit_three_line(self.path), [])

    def test_inherited_grid_is_not_pass(self):
        self.table.style = 'Table Grid'
        self.doc.save(self.path)
        self.assertTrue(audit_three_line(self.path))

    def test_direct_grid_rejected(self):
        apply_three_line(self.table)
        self.table._tbl.find(W+'tblPr').find(W+'tblBorders').find(W+'insideV').set(W+'val', 'single')
        self.doc.save(self.path)
        self.assertTrue(any('网格' in i['issue'] for i in audit_three_line(self.path)))

    def test_horizontal_merge_is_safe(self):
        self.table.cell(0,0).merge(self.table.cell(0,1))
        apply_three_line(self.table)
        self.doc.save(self.path)
        self.assertEqual(audit_three_line(self.path), [])

    def test_vertical_merge_rejected_without_mutation(self):
        self.table.cell(0,0).merge(self.table.cell(1,0))
        before = self.table._tbl.xml
        with self.assertRaises(ValueError):
            apply_three_line(self.table)
        self.assertEqual(self.table._tbl.xml, before)
        self.doc.save(self.path)
        self.assertTrue(audit_three_line(self.path))

    def test_multiple_header_rows(self):
        apply_three_line(self.table, header_rows=2)
        self.doc.save(self.path)
        self.assertEqual(audit_three_line(self.path), [])


if __name__ == '__main__':
    unittest.main()
