import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.review.methodology_review import prepare, source_manifest, check_review, input_issues, DIMENSIONS, MATRIX_FIELDS


class MethodologyTests(unittest.TestCase):
    def valid_project(self, root):
        (root / "方案").mkdir()
        (root / "复核").mkdir()
        content = ("本研究明确观察性关联目标，以首次复访日期为时间零点，排除起点前已记录目标疾病，"
                   "研究两次测量变化与后续心衰关联。暴露、协变量、来源与编码已逐项说明，"
                   "缺失按预设策略呈现，模型禁止默认删行。行政删失依据与竞争事件已核对，"
                   "主要和次级目标分开，诊断、精度和多重比较计划清楚；所有分析使用R执行。") * 3
        for name in ("研究方案.md", "输入条件.md"):
            (root / "方案" / name).write_text(content, encoding="utf-8")
        row = {field: "具体问题、适用条件及检查依据" for field in MATRIX_FIELDS}
        row.update(priority="required", not_used_reason="")
        with (root / "方案/方法矩阵.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=MATRIX_FIELDS)
            writer.writeheader()
            writer.writerow(row)

    def approve(self, root, phase="pre"):
        value = dict(verdict="PASS", phase=phase, reviewer="independent_methodology_context",
                     reviewed_at="2026-10-30", evidence=["actual review evidence"],
                     input_sha256=source_manifest(root, phase),
                     dimensions={key: dict(status="PASS", evidence=["specific evidence"]) for key in DIMENSIONS})
        label = {"pre":"分析前", "results":"结果阶段", "post":"分析后"}[phase]
        path = root / "复核" / f"独立方法学{label}审查.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def test_missing_inputs_never_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "输入未就绪"):
                check_review(Path(directory), "pre")

    def test_scaffold_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.valid_project(root)
            (root / "方案/研究方案.md").write_text("候选，未冻结方案。", encoding="utf-8")
            self.approve(root)
            with self.assertRaisesRegex(ValueError, "骨架"):
                check_review(root)

    def test_prepare_pending_and_preserves_existing_decision(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.valid_project(root)
            path = self.approve(root)
            old = path.read_bytes()
            result = prepare(root, root, root / "packet")
            self.assertEqual(result["verdict"], "PENDING")
            self.assertFalse(result["scientific_analysis_executed"])
            self.assertEqual(old, path.read_bytes())

    def test_version_change_invalidates_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.valid_project(root)
            self.approve(root)
            (root / "方案/输入条件.md").write_text((root / "方案/输入条件.md").read_text(encoding="utf-8") + "新增版本", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "版本"):
                check_review(root)

    def test_method_applicability_required(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.valid_project(root)
            path = root / "方案/方法矩阵.csv"
            with path.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            rows[0]["data_requirements"] = ""
            with path.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=MATRIX_FIELDS)
                writer.writeheader()
                writer.writerows(rows)
            self.approve(root)
            with self.assertRaisesRegex(ValueError, "适用性"):
                check_review(root)

    def test_dimension_without_evidence_cannot_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.valid_project(root)
            path = self.approve(root)
            value = json.loads(path.read_text(encoding="utf-8"))
            value["dimensions"]["diagnostics_precision"]["evidence"] = []
            path.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "维度"):
                check_review(root)

    def test_post_requires_real_results_and_code(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.valid_project(root)
            issues = input_issues(root, "post")
            self.assertTrue(any("analysis.R" in value for value in issues))
            self.assertTrue(any("实际研究结果表" in value for value in issues))

    def test_complete_pre_review_can_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.valid_project(root)
            self.approve(root)
            self.assertEqual(check_review(root)["verdict"], "PASS")

    def test_input_qc_tables_are_not_formal_results(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.valid_project(root)
            (root / "结果").mkdir()
            (root / "结果/输入核查_时间冲突汇总.csv").write_text("item,n\nconflict,2\n", encoding="utf-8")
            (root / "结果/输入核查_日期计数.csv").write_text("item,n\nrecords,20034\n", encoding="utf-8")
            self.assertTrue(any("实际研究结果表" in issue for issue in input_issues(root, "post")))

    def test_post_reports_do_not_invalidate_pre(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.valid_project(root)
            self.approve(root)
            before = source_manifest(root)
            (root / "方案/机制解释后审.md").write_text("合成后审报告", encoding="utf-8")
            (root / "复核/图表计划_post.json").write_text("{}", encoding="utf-8")
            self.assertEqual(before, source_manifest(root))
            self.assertEqual(check_review(root)["verdict"], "PASS")

    def test_results_can_be_reviewed_before_manuscript(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.valid_project(root)
            (root / "代码").mkdir()
            (root / "结果").mkdir()
            (root / "代码/analysis.R").write_text("# synthetic only", encoding="utf-8")
            (root / "结果/主结果.csv").write_text("synthetic,value\ntrue,1", encoding="utf-8")
            self.approve(root, "pre")
            self.approve(root, "results")
            self.assertEqual(check_review(root, "results")["verdict"], "PASS")
            (root / "交付").mkdir()
            (root / "交付/manuscript.docx").write_bytes(b"synthetic manuscript fixture")
            self.assertEqual(check_review(root, "results")["verdict"], "PASS")
            self.approve(root, "post")
            self.assertEqual(check_review(root, "post")["verdict"], "PASS")

    def test_final_post_requires_separate_results_review(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.valid_project(root)
            for folder in ("代码", "结果", "交付"):
                (root / folder).mkdir()
            (root / "代码/analysis.R").write_text("# synthetic", encoding="utf-8")
            (root / "结果/主结果.csv").write_text("synthetic,value\ntrue,1", encoding="utf-8")
            (root / "交付/manuscript.docx").write_bytes(b"synthetic fixture")
            self.approve(root, "pre")
            self.approve(root, "post")
            with self.assertRaisesRegex(ValueError, "结果阶段"):
                check_review(root, "post")


if __name__ == "__main__":
    unittest.main(verbosity=2)
