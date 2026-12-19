import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent.literature import literature_radar as radar
from agent.review.quality_review import prepare_review


class RadarTests(unittest.TestCase):
    def row(self, pmid="1", doi="10.1/x", abstract=True):
        return dict(pmid=pmid, doi=doi, abstract="a readable scientific abstract " * 5 if abstract else "",
                    eligible=abstract, pool="recent")

    def test_global_pmid_and_doi_dedup(self):
        index = dict(records={}, days={})
        rows = [self.row(), self.row(), self.row("2"), self.row("3", "10.1/y")]
        accepted = radar.accept_records(index, "2026-10-30", rows, Path("output"))
        self.assertEqual(len(accepted), 2)
        self.assertEqual(len(index["days"]["2026-10-30"]["eligible_pmids"]), 2)
        self.assertEqual(radar.accept_records(index, "2026-10-31", rows, Path("output")), [])

    def test_missing_abstract_cannot_fill_quota(self):
        index = dict(records={}, days={})
        radar.accept_records(index, "2026-10-30", [self.row(str(i), "", False) for i in range(100)], Path("out"))
        self.assertEqual(len(index["days"]["2026-10-30"]["eligible_pmids"]), 0)

    def test_retraction_excluded(self):
        xml = b"<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1</PMID><Article><ArticleTitle>Title</ArticleTitle><Abstract><AbstractText>one two three four five six seven eight nine ten eleven twelve</AbstractText></Abstract><PublicationTypeList><PublicationType>Retracted Publication</PublicationType></PublicationTypeList></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"
        rows = radar.parse_articles(xml, dict(domain="test", query_id="R01"), "recent", "now")
        self.assertFalse(rows[0]["eligible"])

    def test_budget_stops_before_extra_request(self):
        budget = radar.Budget(limit=1)
        with patch.object(radar, "request", return_value=b"response") as request:
            budget.fetch("test", {}, "FAKE")
            with self.assertRaises(RuntimeError):
                budget.fetch("test", {}, "FAKE")
            self.assertEqual(request.call_count, 1)

    def test_failed_run_not_complete(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "配置").mkdir()
            (root / ".secrets").mkdir()
            (root / ".secrets/ncbi_api_key.txt").write_text("FAKE")
            (root / "配置/文献雷达检索式.csv").write_text(
                "query_id,domain,term\n" + "\n".join(f"R0{i},test,cohort" for i in range(1, 6)), encoding="utf-8")
            with patch.object(radar, "request", side_effect=RuntimeError("API failed")):
                with self.assertRaises(RuntimeError):
                    radar.run(root, root / "output")
            result = json.loads((root / "output/日追踪状态.json").read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "FAILED")
            self.assertFalse(result["daily_abstract_quota_met"])

    def test_prepare_never_auto_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            (project / "交付").mkdir(parents=True)
            (project / "交付/manuscript.docx").write_bytes(b"version1")
            result = prepare_review(root, project, root / "output")
            self.assertEqual(result["verdict"], "PENDING")
            review = json.loads((project / "复核/独立质量审查.json").read_text(encoding="utf-8"))
            self.assertIn("manuscript.docx", review["input_sha256"])
            self.assertTrue(review["missing_inputs"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
