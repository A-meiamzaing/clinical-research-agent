"""人工合成产物仅验证关卡逻辑，不是UKB分析结果。"""
import hashlib
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.review.result_value import (prepare, check_result_value, source_manifest, input_issues,
                                policy_issues, DIMENSIONS, FLAGS, POLICY, EXECUTION, DECISION)


class ResultValueTests(unittest.TestCase):
    def write_json(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def fixture(self, root):
        for directory in ("方案", "代码", "结果", "交付", "复核"):
            (root / directory).mkdir()
        for name in ("研究方案.md", "输入条件.md"):
            (root / "方案" / name).write_text("仅供关卡测试的合成方案，非真实科研数据。", encoding="utf-8")
        (root / "代码/analysis.R").write_text("# synthetic fixture only", encoding="utf-8")
        (root / "结果/主分析.csv").write_text("synthetic_only,estimate\ntrue,1\n", encoding="utf-8")
        (root / "交付/manuscript.docx").write_bytes(b"synthetic gate fixture, not a real manuscript")
        now = datetime.now(timezone.utc)
        policy = {key: "合成测试字段，仅验证结构：明确问题、目标及可信来源定位" for key in
                  ("primary_question", "primary_estimand", "effect_scale", "primary_model",
                   "association_definition", "clinical_importance_criterion", "criterion_basis",
                   "multiplicity_plan", "selection_history")}
        policy.update(frozen_before_effect_estimation=True,
                      frozen_at=(now - timedelta(hours=2)).isoformat(), exploratory_selection=False)
        self.write_json(root / POLICY, policy)
        self.receipt(root)

    def receipt(self, root):
        self.write_json(root / EXECUTION, dict(
            analysis_started_at=(datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
            policy_sha256=hashlib.sha256((root / POLICY).read_bytes()).hexdigest(),
            r_script_sha256=hashlib.sha256((root / "代码/analysis.R").read_bytes()).hexdigest(),
            methodology_pre_check={"verdict": "PASS"}, figure_pre_check={"verdict": "PASS"}))

    def approve(self, root, phase="delivery", **changes):
        if phase == "delivery":
            self.approve(root, phase="evidence", **changes)
        value = dict(phase=phase, verdict="PASS", reviewer="synthetic independent reviewer",
                     reviewed_at=datetime.now(timezone.utc).isoformat(), independence_confirmed=True,
                     evidence=["synthetic fixture evidence only"], input_sha256=source_manifest(root, phase),
                     dimensions={key: {"status": "PASS", "evidence": ["synthetic located evidence"]}
                                 for key in DIMENSIONS}, **{key: True for key in FLAGS})
        value.update(changes)
        self.write_json(root / (DECISION if phase == "delivery" else "复核/独立结果价值审查_证据.json"), value)

    def test_prepare_never_passes_and_preserves_decision(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            self.approve(root)
            old = (root / DECISION).read_bytes()
            result = prepare(root, root, root / "packet")
            self.assertEqual(result["verdict"], "PENDING")
            self.assertFalse(result["scientific_analysis_executed"])
            self.assertEqual(old, (root / DECISION).read_bytes())

    def test_missing_sources_cannot_pass_even_with_pass_json(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            (root / "结果/主分析.csv").unlink()
            self.approve(root)
            with self.assertRaisesRegex(ValueError, "汇总结果CSV"):
                check_result_value(root)

    def test_input_feasibility_count_does_not_replace_result(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            (root / "结果/主分析.csv").rename(root / "结果/输入核查_计数.csv")
            self.assertTrue(any("汇总结果CSV" in item for item in input_issues(root)))

    def test_complete_independent_review_passes_structural_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            self.approve(root)
            self.assertEqual(check_result_value(root)["verdict"], "PASS")

    def test_changed_manuscript_or_receipt_invalidates_old_pass(self):
        for name in ("交付/manuscript.docx", EXECUTION):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.fixture(root)
                self.approve(root)
                path = root / name
                path.write_bytes(path.read_bytes() + b" ")
                with self.assertRaisesRegex(ValueError, "版本"):
                    check_result_value(root)

    def test_independence_required(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            self.approve(root, independence_confirmed=False)
            with self.assertRaisesRegex(ValueError, "独立审查者"):
                check_result_value(root)

    def test_false_flags_and_nonpass_verdict_block(self):
        for changes in ([{flag: False} for flag in FLAGS] +
                        [{"verdict": verdict} for verdict in ("PENDING", "NOT_SUPPORTED", "REVISE", "REJECT")]):
            with self.subTest(changes=changes), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.fixture(root)
                self.approve(root, **changes)
                with self.assertRaises(ValueError):
                    check_result_value(root)

    def test_dimension_evidence_required(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            self.approve(root, dimensions={key: {"status": "PASS", "evidence": []} for key in DIMENSIONS})
            with self.assertRaisesRegex(ValueError, "维度"):
                check_result_value(root)

    def test_missing_or_posthoc_criterion_blocks(self):
        for changes in ({"criterion_basis": ""}, {"clinical_importance_criterion": "P<0.05"},
                        {"frozen_before_effect_estimation": False}):
            with self.subTest(changes=changes), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.fixture(root)
                policy = json.loads((root / POLICY).read_text(encoding="utf-8"))
                policy.update(changes)
                self.write_json(root / POLICY, policy)
                self.receipt(root)
                self.approve(root)
                with self.assertRaisesRegex(ValueError, "输入未就绪"):
                    check_result_value(root)

    def test_exploration_needs_plan_and_completed_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            policy = json.loads((root / POLICY).read_text(encoding="utf-8"))
            policy["exploratory_selection"] = True
            self.write_json(root / POLICY, policy)
            self.receipt(root)
            self.assertTrue(any("验证方案" in item for item in policy_issues(root)))
            policy.update(validation_prespecified=True, validation_plan="合成测试：独立留出方案", validation_type="internal")
            self.write_json(root / POLICY, policy)
            self.receipt(root)
            self.approve(root)
            with self.assertRaisesRegex(ValueError, "实际验证证据"):
                check_result_value(root)
            self.approve(root, validation_evidence=["合成验证结果的定位，非真实研究证据"])
            self.assertEqual(check_result_value(root)["verdict"], "PASS")

    def test_preanalysis_needs_policy_but_not_results_or_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            (root / EXECUTION).unlink()
            (root / "交付/manuscript.docx").unlink()
            (root / "结果/主分析.csv").unlink()
            self.assertEqual(policy_issues(root, before_analysis=True), [])
            self.assertTrue(any("回执" in item for item in policy_issues(root)))

    def test_self_reported_start_does_not_replace_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            (root / EXECUTION).unlink()
            policy = json.loads((root / POLICY).read_text(encoding="utf-8"))
            policy["analysis_started_at"] = datetime.now(timezone.utc).isoformat()
            self.write_json(root / POLICY, policy)
            self.assertTrue(any("回执" in item for item in policy_issues(root)))

    def test_future_frozen_time_rejected_before_analysis(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            policy = json.loads((root / POLICY).read_text(encoding="utf-8"))
            policy["frozen_at"] = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
            self.write_json(root / POLICY, policy)
            self.assertTrue(any("未来" in item for item in policy_issues(root, before_analysis=True)))

    def test_private_data_and_decision_not_hashed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            before = source_manifest(root, "evidence")
            (root / "raw_patient.csv").write_text("synthetic private sentinel", encoding="utf-8")
            self.approve(root)
            self.assertEqual(before, source_manifest(root, "evidence"))

    def test_first_execution_receipt_checks_sources_and_prechecks(self):
        for changes in ({"policy_sha256": "wrong"}, {"r_script_sha256": "wrong"},
                        {"methodology_pre_check": {"verdict": "PENDING"}},
                        {"figure_pre_check": {"verdict": "REVISE"}}):
            with self.subTest(changes=changes), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.fixture(root)
                receipt = json.loads((root / EXECUTION).read_text(encoding="utf-8"))
                receipt.update(changes)
                self.write_json(root / EXECUTION, receipt)
                self.approve(root)
                with self.assertRaisesRegex(ValueError, "回执"):
                    check_result_value(root)

    def test_pending_packet_cannot_be_reused_as_approval(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            prepare(root, root, root / "packet")
            with self.assertRaisesRegex(ValueError, "PENDING"):
                check_result_value(root)

    def test_frozen_after_first_analysis_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            policy = json.loads((root / POLICY).read_text(encoding="utf-8"))
            policy["frozen_at"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
            self.write_json(root / POLICY, policy)
            self.receipt(root)
            self.assertTrue(any("不早于" in item for item in policy_issues(root)))

    def test_evidence_pass_without_manuscript_does_not_grant_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            (root / "交付/manuscript.docx").unlink()
            self.approve(root, phase="evidence")
            self.assertEqual(check_result_value(root, "evidence")["verdict"], "PASS")
            with self.assertRaisesRegex(ValueError, "manuscript"):
                check_result_value(root)
            (root / "交付/manuscript.docx").write_bytes(b"new synthetic manuscript")
            self.assertEqual(check_result_value(root, "evidence")["verdict"], "PASS")
            with self.assertRaisesRegex(ValueError, "缺少独立"):
                check_result_value(root)

    def test_final_delivery_requires_current_evidence_decision(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            self.approve(root)
            (root / "复核/独立结果价值审查_证据.json").unlink()
            value = json.loads((root / DECISION).read_text(encoding="utf-8"))
            value['input_sha256'] = source_manifest(root)
            self.write_json(root / DECISION, value)
            with self.assertRaisesRegex(ValueError, "缺少独立"):
                check_result_value(root)

    def test_evidence_result_change_invalidates_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            self.approve(root, phase="evidence")
            (root / "结果/主分析.csv").write_text("synthetic,new_estimate\ntrue,2", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "版本"):
                check_result_value(root, "evidence")

    def test_packaging_code_copy_does_not_invalidate_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            self.approve(root, phase="evidence")
            (root / "交付/code").mkdir()
            (root / "交付/code/analysis.R").write_bytes((root / "代码/analysis.R").read_bytes())
            self.assertEqual(check_result_value(root, "evidence")["verdict"], "PASS")
            (root / "交付/code/analysis.R").write_text("# changed attachment", encoding="utf-8")
            self.assertTrue(any("代码版本不一致" in x for x in input_issues(root)))


if __name__ == "__main__":
    unittest.main()
