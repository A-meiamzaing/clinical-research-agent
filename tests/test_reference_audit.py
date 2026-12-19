"""合成DOCX/公开文献元数据测试；不接触科研个体数据。"""
import csv
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from agent.review.reference_audit import FIELDS, W, audit, check_references, normal_doi


def write_docx(path, count, body=None, overrides=None, native=False):
    document = ET.Element(W + "document")
    content = ET.SubElement(document, W + "body")
    texts = [body or "Evidence [" + ",".join(map(str, range(1, count + 1))) + "].", "References"]
    texts += [(overrides or {}).get(i, f"{i}. Title {i}. Journal. 2024. doi:10.1234/ref{i}.") for i in range(1, count + 1)]
    for index, text in enumerate(texts):
        p = ET.SubElement(content, W + "p")
        if native and index > 1:
            ET.SubElement(ET.SubElement(p, W + "pPr"), W + "numPr")
            text = text.split(". ", 1)[1]
        ET.SubElement(ET.SubElement(p, W + "r"), W + "t").text = text
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", ET.tostring(document))


class ReferenceAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name)
        (self.project / "交付").mkdir()
        (self.project / "文献").mkdir()
        (self.project / "复核").mkdir()

    def fixture(self, count=30):
        for name in ("manuscript.docx", "中文稿.docx"):
            write_docx(self.project / "交付" / name, count)
        self.rows = [dict(reference_id=str(i), pmid=str(1000000+i), doi=f"10.1234/ref{i}",
                          title=f"Title {i}", year="2024", journal="Journal",
                          source_url=f"https://pubmed.ncbi.nlm.nih.gov/{1000000+i}/",
                          verification_status="VERIFIED", cited_locations="paragraph[1]",
                          role="Supports the specified claim") for i in range(1,count+1)]
        self.save_rows()
        self.sources = [dict(row) for row in self.rows]
        self.save_sources()

    def save_rows(self):
        with (self.project / "文献/参考文献清单.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, FIELDS)
            writer.writeheader()
            writer.writerows(self.rows)

    def save_sources(self):
        (self.project / "文献/metadata.json").write_text(json.dumps(self.sources), encoding="utf-8")

    def semantic_pass(self):
        result = audit(self.project, self.project)
        report = dict(verdict="PASS", reviewer_role="independent_reference_reviewer",
                      input_sha256=result["input_sha256"], references=[dict(reference_id=row["reference_id"],
                      verdict="PASS", claim="A test claim", cited_locations=["paragraph[1]"]) for row in self.rows])
        (self.project / "复核/参考文献语义审查.json").write_text(json.dumps(report), encoding="utf-8")

    def test_30_boundary(self):
        self.fixture(30)
        self.semantic_pass()
        self.assertEqual(check_references(self.project, self.project)["reference_count"], 30)

    def test_40_boundary(self):
        self.fixture(40)
        self.semantic_pass()
        self.assertEqual(audit(self.project,self.project)["verdict"], "PASS")

    def test_29_and_41_rejected(self):
        for count in (29,41):
            with self.subTest(count=count):
                self.fixture(count)
                self.assertEqual(audit(self.project,self.project)["verdict"], "FAIL")
                with self.assertRaises(ValueError):
                    check_references(self.project,self.project)

    def test_doi_normalized_duplicate(self):
        self.fixture()
        self.rows[1]["doi"] = "https://doi.org/10.1234/REF1"
        self.save_rows()
        self.assertTrue(any("重复" in v for v in audit(self.project,self.project)["issues"]))
        self.assertEqual(normal_doi("https://doi.org/10.1234/ABC(1)"), "10.1234/abc(1)")

    def test_missing_sources_cannot_pass(self):
        self.fixture()
        (self.project / "文献/metadata.json").unlink()
        result = audit(self.project,self.project)
        self.assertEqual(result["verdict"], "PENDING")
        with self.assertRaises(ValueError):
            check_references(self.project,self.project)

    def test_missing_url_rejected(self):
        self.fixture()
        self.rows[0]["source_url"] = ""
        self.save_rows()
        self.assertEqual(audit(self.project,self.project)["verdict"], "FAIL")

    def test_undefined_and_unused_citations(self):
        self.fixture()
        write_docx(self.project / "交付/manuscript.docx",30,body="Evidence [1–29,31].")
        result = audit(self.project,self.project)
        self.assertTrue(any("正文未发现" in item for item in result["issues"]))
        self.assertTrue(any("无文末" in item for item in result["issues"]))

    def test_native_numbering_pending(self):
        self.fixture()
        for name in ("manuscript.docx", "中文稿.docx"):
            write_docx(self.project / "交付" / name, 30, native=True)
        result = audit(self.project,self.project)
        self.assertEqual(result["verdict"], "PENDING")
        self.assertIsNone(result["reference_count"])

    def test_semantic_review_required(self):
        self.fixture()
        result = audit(self.project,self.project)
        self.assertEqual(result["structural_verdict"], "PASS")
        self.assertEqual(result["verdict"], "PENDING")

    def test_source_hash_invalidates_review(self):
        self.fixture()
        self.semantic_pass()
        before = audit(self.project,self.project)
        self.sources[0]["extra"] = "changed public metadata"
        self.save_sources()
        after = audit(self.project,self.project)
        self.assertNotEqual(before["input_sha256"]["文献/metadata.json"],after["input_sha256"]["文献/metadata.json"])
        self.assertEqual(after["verdict"], "PENDING")

    def test_source_identity_year_and_journal_conflicts(self):
        self.fixture()
        self.sources[0].update(doi="10.1234/conflict",year="2023",journal="Other Journal")
        self.save_sources()
        result = audit(self.project,self.project)
        for field in ("doi","year","journal"):
            self.assertTrue(any(field in item and "冲突" in item for item in result["issues"]))

    def test_english_title_identity_mismatch(self):
        self.fixture()
        write_docx(self.project / "交付/manuscript.docx",30,overrides={1:"1. Wrong title. Journal. 2024. doi:10.1234/ref1."})
        self.assertTrue(any("题名与清单" in item for item in audit(self.project,self.project)["issues"]))

    def test_legal_entry_without_printed_doi(self):
        self.fixture()
        for name in ("manuscript.docx", "中文稿.docx"):
            write_docx(self.project / "交付" / name,30,overrides={1:"1. Title 1. Journal. 2024."})
        self.semantic_pass()
        self.assertEqual(audit(self.project,self.project)["verdict"], "PASS")

    def test_chinese_citation_errors_rejected(self):
        self.fixture()
        write_docx(self.project / "交付/中文稿.docx",30,body="证据 [2,1,3–30].")
        self.assertTrue(any("中文稿" in item and "顺序" in item for item in audit(self.project,self.project)["issues"]))

    def test_large_square_citation_is_not_silently_ignored(self):
        self.fixture()
        write_docx(self.project / "交付/manuscript.docx",30,body="Evidence [1–30,999].")
        self.assertTrue(any("999" in item for item in audit(self.project,self.project)["issues"]))

    def test_missing_manifest_cannot_pass(self):
        self.fixture()
        (self.project / "文献/参考文献清单.csv").unlink()
        self.assertEqual(audit(self.project,self.project)["verdict"], "PENDING")

    def test_chinese_reference_identity_conflict(self):
        self.fixture()
        write_docx(self.project / "交付/中文稿.docx",30,overrides={1:"1. Title 1. Journal. 2024. doi:10.1234/other."})
        self.assertTrue(any("身份标识" in item for item in audit(self.project,self.project)["issues"]))


if __name__ == "__main__":
    unittest.main()
