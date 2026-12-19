"""OOXML净化使用临时合成包，保留有效图片与DOI引用。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from zipfile import ZipFile, ZIP_DEFLATED
from lxml import etree as ET
from agent.delivery.docx_sanitize import audit, sanitize, REL, OFFICE, WORD, CORE, DC


class SanitizeTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source.docx'
        self.output = self.root / 'clean.docx'
        self.parts = {
            '[Content_Types].xml': b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/docProps/custom.xml" ContentType="custom"/></Types>',
            '_rels/.rels': f'<Relationships xmlns="{REL}"><Relationship Id="doc" Type="{OFFICE}/officeDocument" Target="word/document.xml"/><Relationship Id="custom" Type="{OFFICE}/custom-properties" Target="docProps/custom.xml"/></Relationships>'.encode(),
            'word/document.xml': f'<w:document xmlns:w="{WORD}" xmlns:r="{OFFICE}" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" xmlns:w14="urn:test:w14" mc:Ignorable="w14"><w:body><w:p><w:r><w:drawing r:embed="good"/></w:r><w:hyperlink r:id="mail"><w:r><w:t>Visible contact</w:t></w:r></w:hyperlink><w:hyperlink r:id="doi"><w:r><w:t>DOI</w:t></w:r></w:hyperlink></w:p></w:body></w:document>'.encode(),
            'word/_rels/document.xml.rels': f'<Relationships xmlns="{REL}"><Relationship Id="good" Type="{OFFICE}/image" Target="media/good.png"/><Relationship Id="old" Type="{OFFICE}/image" Target="media/old.png"/><Relationship Id="mail" Type="{OFFICE}/hyperlink" Target="mailto:old@example.test" TargetMode="External"/><Relationship Id="doi" Type="{OFFICE}/hyperlink" Target="https://doi.org/10.0000/synthetic" TargetMode="External"/></Relationships>'.encode(),
            'word/media/good.png': b'CURRENT SYNTHETIC IMAGE',
            'word/media/old.png': b'OLD SYNTHETIC IMAGE',
            'word/media/orphan.png': b'ORPHAN',
            'docProps/custom.xml': b'<Properties/>',
            'docProps/core.xml': f'<cp:coreProperties xmlns:cp="{CORE}" xmlns:dc="{DC}"><dc:creator>Old author</dc:creator><cp:lastModifiedBy>Old editor</cp:lastModifiedBy></cp:coreProperties>'.encode(),
        }
        self.save()

    def save(self):
        with ZipFile(self.source, 'w', ZIP_DEFLATED) as archive:
            for name, value in self.parts.items():
                archive.writestr(name, value)

    def test_audit_is_readonly_and_reports_template_residue(self):
        before = self.source.read_bytes()
        issues = audit(self.source)
        self.assertTrue(any('mailto' in issue for issue in issues))
        self.assertTrue(any('未使用图片' in issue for issue in issues))
        self.assertTrue(any('作者' in issue for issue in issues))
        self.assertEqual(before, self.source.read_bytes())

    def test_sanitize_preserves_current_image_doi_visible_text_and_namespaces(self):
        before = self.source.read_bytes()
        receipt = sanitize(self.source, self.output)
        self.assertEqual(receipt['visual_review'], 'NOT_RUN')
        self.assertEqual(audit(self.output), [])
        self.assertEqual(self.source.read_bytes(), before)
        with ZipFile(self.output) as archive:
            self.assertEqual(archive.read('word/media/good.png'), self.parts['word/media/good.png'])
            self.assertNotIn('word/media/old.png', archive.namelist())
            self.assertNotIn('word/media/orphan.png', archive.namelist())
            self.assertNotIn('docProps/custom.xml', archive.namelist())
            rels = archive.read('word/_rels/document.xml.rels')
            self.assertIn(b'https://doi.org/', rels)
            self.assertNotIn(b'mailto:', rels)
            doc = ET.fromstring(archive.read('word/document.xml'))
            self.assertEqual(doc.nsmap['w14'], 'urn:test:w14')
            self.assertIn('Visible contact', ''.join(doc.itertext()))
            self.assertEqual(len(doc.findall('.//{' + WORD + '}hyperlink')), 1)

    def test_refuses_inplace_or_overwrite(self):
        with self.assertRaises(FileExistsError):
            sanitize(self.source, self.source)
        self.output.write_bytes(b'existing')
        with self.assertRaises(FileExistsError):
            sanitize(self.source, self.output)

    def test_sanitize_zip_and_core_timestamps_are_deterministic(self):
        self.parts['docProps/core.xml']=f'<cp:coreProperties xmlns:cp="{CORE}" xmlns:dcterms="http://purl.org/dc/terms/"><dcterms:created>2025-01-01T00:00:00Z</dcterms:created><dcterms:modified>2025-02-01T00:00:00Z</dcterms:modified></cp:coreProperties>'.encode()
        self.save();sanitize(self.source,self.output)
        other=self.root/'other.docx'
        self.parts['docProps/core.xml']=self.parts['docProps/core.xml'].replace(b'2025',b'2026')
        self.save();sanitize(self.source,other)
        self.assertEqual(self.output.read_bytes(),other.read_bytes())
        with ZipFile(other) as z:
            self.assertEqual(z.namelist(),sorted(z.namelist()))
            self.assertTrue(all(i.date_time==(2000,1,1,0,0,0) for i in z.infolist()))

    def test_dangling_current_image_is_not_silently_deleted(self):
        del self.parts['word/media/good.png']
        self.save()
        with self.assertRaisesRegex(ValueError, '结构问题'):
            sanitize(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_real_minimal_word_document_can_be_sanitized(self):
        from docx import Document
        doc = Document()
        doc.add_paragraph('Synthetic manuscript text')
        doc.save(self.source)
        sanitize(self.source, self.output)
        self.assertEqual(audit(self.output), [])
        self.assertEqual(Document(self.output).paragraphs[0].text, 'Synthetic manuscript text')


if __name__ == '__main__':
    main()
