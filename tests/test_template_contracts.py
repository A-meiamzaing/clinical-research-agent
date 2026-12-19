import csv
import tempfile
import unittest
from pathlib import Path
from docx import Document
from agent.writing.template_contracts import CONTRACTS, read_table, add_named_table
from agent.writing.table_styles import audit_three_line


class TemplateContractsTests(unittest.TestCase):
    def test_field_names_keep_characteristic_and_every_group(self):
        row = dict(Q4='14', Q3='13', Q2='12', Q1='11', All='50', characteristic='n')
        d = Document()
        table = add_named_table(d, [row], CONTRACTS['baseline'])
        self.assertEqual([c.text for c in table.rows[1].cells], ['n','50','11','12','13','14'])
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / 'table.docx'
            d.save(path)
            self.assertEqual(audit_three_line(path), [])

    def test_missing_or_empty_label_rejected_before_table_created(self):
        for row in ({'All':'50','Q1':'11','Q2':'12','Q3':'13','Q4':'14'},
                    {'characteristic':'','All':'50','Q1':'11','Q2':'12','Q3':'13','Q4':'14'}):
            d = Document()
            with self.assertRaises(ValueError):
                add_named_table(d, [row], CONTRACTS['baseline'])
            self.assertEqual(len(d.tables), 0)

    def test_duplicate_or_truncated_csv_is_not_repaired(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / 'bad.csv'
            for text in ('characteristic,All,Q1,Q2,Q3,Q3\nn,50,11,12,13,14\n',
                         'characteristic,All,Q1,Q2,Q3,Q4\nn,50,11,12,13\n'):
                path.write_text(text, encoding='utf-8')
                with self.assertRaises(ValueError):
                    read_table(path)

    def test_explicit_group_mapping_and_display_labels(self):
        d = Document()
        table = add_named_table(d,[{'variable':'Age','Female':'60','Male':'61'}],
                                ('variable','Male','Female'),labels={'variable':'变量'})
        self.assertEqual([c.text for c in table.rows[0].cells],['变量','Male','Female'])
        self.assertEqual([c.text for c in table.rows[1].cells],['Age','61','60'])

    def test_baseline_group_names_are_explicit_not_always_quartiles(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / 'groups.csv'
            path.write_text('characteristic,All,Women,Men\nn,20,12,8\n',encoding='utf-8')
            rows = read_table(path)
            self.assertEqual(rows[0]['Men'], '8')

    def test_r_frameworks_have_no_forbidden_constructs(self):
        from agent.review.r_code_review import audit_source
        root = Path(__file__).resolve().parents[1]
        for name in ('analysis_框架.R','森林图_框架.R'):
            source = (root / '模板/轻量版' / name).read_text(encoding='utf-8')
            self.assertEqual(audit_source(source)['issues'], [])
            self.assertIn('stop(',source)

    def test_docx_clones_keep_styles_and_section_but_not_source_study(self):
        import zipfile
        import xml.etree.ElementTree as E
        root = Path(__file__).resolve().parents[1]
        w = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
        with zipfile.ZipFile(root / '模板/Frontiers_指定参考原件.docx') as z:
            styles = z.read('word/styles.xml')
            section = E.tostring(E.fromstring(z.read('word/document.xml')).find('.//' + w + 'sectPr'))
        for f in (root / '模板/轻量版').glob('*_框架.docx'):
            with zipfile.ZipFile(f) as z:
                self.assertEqual(z.read('word/styles.xml'), styles)
                tree = E.fromstring(z.read('word/document.xml'))
                self.assertEqual(E.tostring(tree.find('.//' + w + 'sectPr')),section)
                text = ''.join(n.text or '' for n in tree.iter(w+'t'))
                self.assertTrue('TEMPLATE' in text or '模板' in text)
                self.assertNotIn('Protocol and Registration',text)

    def test_actual_ukb008_baseline_csv_keeps_six_cells(self):
        root = Path(__file__).resolve().parents[1]
        source = root / ('内部运行/任务/20261101_143031_523977_CRP-GlycA炎症不一致与单病向跨系统共病进展/'
                         '结果/基线特征汇总.csv')
        if not source.is_file():
            self.skipTest('真实历史汇总不存在，仅运行合成回归。')
        rows = read_table(source)
        table = add_named_table(Document(), rows, CONTRACTS['baseline'])
        self.assertEqual([c.text for c in table.rows[1].cells], ['n','28101','7063','7040','7053','6945'])

