import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent.review.language_audit import audit, digest


class LanguageAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "配置").mkdir()
        shutil.copyfile(ROOT / "配置/语言审查规则.json", self.root / "配置/语言审查规则.json")
        shutil.copytree(ROOT / "参考代码/写作Skill", self.root / "参考代码/写作Skill")
        self.project = self.root / "UKB001"
        self.delivery = self.project / "交付"
        self.delivery.mkdir(parents=True)
        self.out = self.root / "output"
        self.names = ["manuscript.md", "中文稿.md", "cover_letter.md", "supplementary_material.md"]
        for name in self.names:
            (self.delivery / name).write_text(
                "The analysis included measured exposures and prespecified covariates.\nThe estimates were reported with 95% confidence intervals.", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def run_audit(self):
        return audit(self.root, self.project, self.out)

    def test_english_chinese_flags_and_no_replacement(self):
        english = self.delivery / "manuscript.md"
        chinese = self.delivery / "中文稿.md"
        english.write_text("These results should be interpreted with caution. Further research is needed.", encoding="utf-8")
        chinese.write_text("这些研究结果需要谨慎解读，仍需进一步研究。我们报告了实际样本与置信区间。", encoding="utf-8")
        before = digest(english)
        result = self.run_audit()
        payload = json.loads((self.out / "语言语义复核输入.json").read_text(encoding="utf-8"))
        rules = {row["rule_id"] for row in payload["findings"]}
        self.assertTrue({"EN_EMPTY_CAUTION", "EN_EMPTY_FUTURE", "ZH_EMPTY_CAUTION", "ZH_EMPTY_FUTURE"} <= rules)
        self.assertEqual(before, digest(english))
        self.assertEqual(result["verdict"], "PENDING")

    def test_real_uncertainty_is_context_only(self):
        path = self.delivery / "manuscript.md"
        value = "This association may reflect residual confounding because treatment was not randomized."
        path.write_text(value, encoding="utf-8")
        self.run_audit()
        payload = json.loads((self.out / "语言语义复核输入.json").read_text(encoding="utf-8"))
        findings = [row for row in payload["findings"] if row["document"] == "manuscript.md"]
        self.assertEqual(len(findings), 1)
        self.assertTrue(findings[0]["context_only"])
        self.assertTrue(findings[0]["requires_semantic_review"])
        self.assertEqual(path.read_text(encoding="utf-8"), value)

    def test_no_matches_still_pending(self):
        result = self.run_audit()
        self.assertEqual(result["lexical_findings"], 0)
        self.assertEqual(result["verdict"], "PENDING")
        self.assertFalse(result["semantic_review_completed"])

    def test_stable_locator_hash_and_version_mismatch(self):
        self.run_audit()
        first = json.loads((self.out / "语言语义复核输入.json").read_text(encoding="utf-8"))
        self.run_audit()
        second = json.loads((self.out / "语言语义复核输入.json").read_text(encoding="utf-8"))
        self.assertEqual(first["sentences"], second["sentences"])
        self.assertIn("line[1]", first["sentences"][0]["sentence_id"])
        proof = dict(verdict="PASS", reviewer="Independent reviewer", reviewed_at="2026-10-30",
                     input_sha256=first["input_sha256"], policy_sha256=first["policy_sha256"],
                     reviewer_context_id="independent-1", producer_context_ids=["author-1"], evidence="Every sentence read with paragraph context.",
                     semantic_review_completed=True, unresolved_protective_language_count=0,
                     sentence_reviews=[dict(sentence_id=s["sentence_id"], decision="KEEP", reason="Direct factual statement.")
                                       for s in first["sentences"]])
        (self.project / "复核").mkdir()
        (self.project / "复核/独立语言审查.json").write_text(json.dumps(proof), encoding="utf-8")
        self.assertEqual(self.run_audit()["verdict"], "PASS")
        with (self.delivery / "manuscript.md").open("a", encoding="utf-8") as stream:
            stream.write("\nA new result was added to the manuscript.")
        result = self.run_audit()
        self.assertEqual(result["verdict"], "PENDING")
        self.assertIn("版本", result["reason"])

    def test_empty_placeholder_and_missing_manuscripts_rejected(self):
        (self.delivery / "manuscript.md").write_text("", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "空稿"):
            self.run_audit()
        (self.delivery / "manuscript.md").write_text("[INSERT the manuscript results and statistical analysis here]", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "占位"):
            self.run_audit()
        (self.delivery / "manuscript.md").unlink()
        with self.assertRaisesRegex(ValueError, "缺少"):
            self.run_audit()

    def test_semantic_evidence_needs_every_sentence(self):
        self.run_audit()
        payload = json.loads((self.out / "语言语义复核输入.json").read_text(encoding="utf-8"))
        (self.project / "复核").mkdir()
        proof = dict(verdict="PASS", reviewer="Reviewer", reviewed_at="2026-10-30",
                     input_sha256=payload["input_sha256"], policy_sha256=payload["policy_sha256"],
                     reviewer_context_id="independent-1", producer_context_ids=["author-1"], evidence="Claimed complete review",
                     semantic_review_completed=True, unresolved_protective_language_count=0,
                     sentence_reviews=[])
        (self.project / "复核/独立语言审查.json").write_text(json.dumps(proof), encoding="utf-8")
        self.assertEqual(self.run_audit()["verdict"], "PENDING")

    def test_skill_text_is_actually_bound_and_integrity_override_present(self):
        self.run_audit()
        payload = json.loads((self.out / "语言语义复核输入.json").read_text(encoding="utf-8"))
        self.assertEqual(len(payload["skill_sources"]), 2)
        for item in payload["skill_sources"]:
            self.assertEqual(item["sha256"], digest(self.root / item["path"]))
            self.assertIn("Press-Release Principle", item["content"])
        self.assertIn("不得改变冻结主要目标", payload["instructions"])
        self.assertIn("失败诊断", payload["instructions"])

    def test_missing_or_tampered_skill_cannot_claim_skill_use(self):
        path = self.root / "参考代码/写作Skill/anti-defensive-writing/SKILL.md"
        before = path.read_bytes()
        path.write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "技能"):
            self.run_audit()
        path.write_bytes(before)
        path.unlink()
        with self.assertRaisesRegex(ValueError, "技能"):
            self.run_audit()

    def test_author_cannot_self_approve_language_review(self):
        self.run_audit()
        payload = json.loads((self.out / "语言语义复核输入.json").read_text(encoding="utf-8"))
        (self.project / "复核").mkdir()
        proof = dict(verdict="PASS", reviewer="Author", reviewed_at="2026-11-01",
                     input_sha256=payload["input_sha256"], policy_sha256=payload["policy_sha256"],
                     reviewer_context_id="same", producer_context_ids=["same"],
                     evidence="Claimed complete", semantic_review_completed=True,
                     unresolved_protective_language_count=0,
                     sentence_reviews=[dict(sentence_id=s["sentence_id"], decision="KEEP", reason="Read")
                                       for s in payload["sentences"]])
        (self.project / "复核/独立语言审查.json").write_text(json.dumps(proof), encoding="utf-8")
        result = self.run_audit()
        self.assertEqual(result["verdict"], "PENDING")
        self.assertIn("上下文", result["reason"])

    def test_docx_includes_table_paragraphs_with_stable_location(self):
        (self.delivery / "manuscript.md").unlink()
        xml = '''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
        <w:p><w:r><w:t>The observed association was estimated using the prespecified model.</w:t></w:r></w:p>
        <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Further research is needed to confirm all of these findings.</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
        </w:body></w:document>'''
        with zipfile.ZipFile(self.delivery / "manuscript.docx", "w") as archive:
            archive.writestr("word/document.xml", xml)
        self.run_audit()
        payload = json.loads((self.out / "语言语义复核输入.json").read_text(encoding="utf-8"))
        table_match = next(r for r in payload["findings"] if r["document"] == "manuscript.docx")
        self.assertEqual(table_match["locator"], "word/document.xml:paragraph[2]")


if __name__ == "__main__":
    unittest.main(verbosity=2)
