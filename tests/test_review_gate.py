import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from agent.review.review_gate import check_independent_reviews, DOCUMENTS


class ReviewGateTests(unittest.TestCase):
    def prepare(self, root):
        (root / "交付").mkdir()
        (root / "复核").mkdir()
        for name in DOCUMENTS:
            (root / "交付" / name).write_bytes(b"test current document")
        hashes = {name: hashlib.sha256((root / "交付" / name).read_bytes()).hexdigest()
                  for name in DOCUMENTS}
        for role in ("质量", "语言"):
            record = dict(verdict="PASS", reviewer=f"independent_{role}", reviewed_at="2026-10-30",
                          evidence="真实语义审查记录位置", input_sha256=hashes,
                          benchmark_sources=[{"pmid": "example", "quartile_source": "test source"}],
                          dimensions={name: {"status": "PASS", "evidence": ["test evidence"]} for name in
                                      ("title", "conclusion", "text", "workload", "statistics", "novelty")},
                          semantic_review_completed=True, unresolved_protective_language_count=0)
            (root / "复核" / f"独立{role}审查.json").write_text(json.dumps(record), encoding="utf-8")

    def test_missing_review_cannot_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.prepare(root)
            (root / "复核/独立质量审查.json").unlink()
            with self.assertRaisesRegex(ValueError, "缺少"):
                check_independent_reviews(root)

    def test_changed_document_invalidates_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.prepare(root)
            (root / "交付/manuscript.docx").write_bytes(b"revised")
            with self.assertRaisesRegex(ValueError, "版本"):
                check_independent_reviews(root)

    def test_lexicon_scan_without_semantic_review_cannot_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.prepare(root)
            path = root / "复核/独立语言审查.json"
            record = json.loads(path.read_text(encoding="utf-8"))
            record["input_sha256"].pop("拟投期刊推荐.docx")
            record["semantic_review_completed"] = False
            path.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "语义"):
                check_independent_reviews(root)


if __name__ == "__main__":
    unittest.main()
