"""新规则必须阻止正式分析或交付，不能只在说明文档中生效。"""
import importlib.util
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("policy_control", ROOT / "agent" / "cli.py")
control = importlib.util.module_from_spec(spec)
spec.loader.exec_module(control)


class PolicyIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch("agent.core.lite.enabled", return_value=False).start()
        patch.object(control, "require_research_mode").start()
        patch("agent.research.research_design.check_design", return_value={"verdict": "PASS"}).start()
        patch("agent.review.r_review_gate.check_code_review", return_value={"verdict": "PASS"}).start()
        patch("agent.research.topic_gate.check_topic", return_value={"verdict": "PASS"}).start()

    def project(self, directory):
        project = Path(directory)
        for name in ("代码", "方案", "交付/code"):
            (project / name).mkdir(parents=True)
        (project / "代码/analysis.R").write_text("stop('test only')", encoding="utf-8")
        (project / "方案/结果价值门槛.json").write_text("{}", encoding="utf-8")
        return project

    def test_pre_figure_failure_never_starts_r_or_records_start(self):
        with tempfile.TemporaryDirectory() as directory:
            project = self.project(directory)
            with patch.object(control, "project_root", return_value=project), \
                 patch("agent.review.methodology_review.check_review", return_value={"verdict": "PASS"}), \
                 patch("agent.visualization.figure_plan.check_plan", side_effect=ValueError("图表内容未审")) as figure, \
                 patch.object(control, "run_r") as run:
                with self.assertRaisesRegex(ValueError, "图表内容未审"):
                    control.analyze_project("UKB006")
                figure.assert_called_once_with(project, phase="pre")
                run.assert_not_called()
                self.assertFalse((project / "复核/首次分析执行记录.json").exists())

    def test_missing_research_architecture_blocks_formal_analysis(self):
        with tempfile.TemporaryDirectory() as directory:
            project = self.project(directory)
            with patch.object(control, "project_root", return_value=project), \
                 patch("agent.research.research_design.check_design", side_effect=ValueError("缺少独立研究设计审查")), \
                 patch.object(control, "run_r") as run:
                with self.assertRaisesRegex(ValueError, "独立研究设计"):
                    control.analyze_project("UKB006")
                run.assert_not_called()

    def test_unfrozen_result_policy_never_starts_r(self):
        with tempfile.TemporaryDirectory() as directory:
            project = self.project(directory)
            with patch.object(control, "project_root", return_value=project), \
                 patch("agent.review.methodology_review.check_review", return_value={"verdict": "PASS"}), \
                 patch("agent.visualization.figure_plan.check_plan", return_value={"verdict": "PASS"}), \
                 patch("agent.review.result_value.policy_issues", return_value=["标准未冻结"]), \
                 patch.object(control, "run_r") as run:
                with self.assertRaisesRegex(ValueError, "标准未冻结"):
                    control.analyze_project("UKB006")
                run.assert_not_called()

    def test_failed_r_preserves_first_start_and_cannot_reset_history(self):
        with tempfile.TemporaryDirectory() as directory:
            project = self.project(directory)
            with patch.object(control, "project_root", return_value=project), \
                 patch("agent.review.methodology_review.check_review", return_value={"verdict": "PASS"}), \
                 patch("agent.visualization.figure_plan.check_plan", return_value={"verdict": "PASS"}), \
                 patch("agent.review.result_value.policy_issues", return_value=[]), \
                 patch.object(control, "run_r", side_effect=RuntimeError("R failed")):
                with self.assertRaisesRegex(RuntimeError, "R failed"):
                    control.analyze_project("UKB006")
                receipt = project / "复核/首次分析执行记录.json"
                original = receipt.read_bytes()
                with self.assertRaisesRegex(RuntimeError, "R failed"):
                    control.analyze_project("UKB006")
                self.assertEqual(receipt.read_bytes(), original)
                self.assertIn("analysis_started_at", json.loads(original))

    def test_code_rewrite_failure_blocks_r_and_first_start(self):
        with tempfile.TemporaryDirectory() as directory:
            project = self.project(directory)
            with patch.object(control, "project_root", return_value=project), \
                 patch("agent.review.methodology_review.check_review", return_value={"verdict": "PASS"}), \
                 patch("agent.visualization.figure_plan.check_plan", return_value={"verdict": "PASS"}), \
                 patch("agent.review.result_value.policy_issues", return_value=[]), \
                 patch("agent.review.r_review_gate.check_code_review", side_effect=ValueError("同问题模块超过10%")), \
                 patch.object(control, "run_r") as run:
                with self.assertRaisesRegex(ValueError, "10%"):
                    control.analyze_project("UKB006")
                run.assert_not_called()
                self.assertFalse((project / "复核/首次分析执行记录.json").exists())

    def test_delivery_new_gates_are_enforced_before_old_passes(self):
        gates = ("agent.review.reference_audit.check_references", "agent.visualization.figure_plan.check_plan",
                 "agent.review.result_value.check_result_value")
        for index, gate in enumerate(gates):
            with self.subTest(gate=gate), tempfile.TemporaryDirectory() as directory:
                project = self.project(directory)
                for name in control.DOCS + ["code/analysis.R", "code/输入条件.md"]:
                    (project / "交付" / name).write_bytes(b"old delivery present")
                with ExitStack() as stack:
                    stack.enter_context(patch.object(control, "project_root", return_value=project))
                    mocks = [stack.enter_context(patch(name, return_value={"verdict": "PASS"}))
                             for name in gates]
                    mocks[index].side_effect = ValueError("new policy failed")
                    with self.assertRaisesRegex(ValueError, "new policy failed"):
                        control.validate_delivery("UKB006")
                    mocks[index].assert_called_once()
                    for later in mocks[index + 1:]:
                        later.assert_not_called()

    def test_three_line_failure_blocks_delivery_even_with_other_approvals(self):
        with tempfile.TemporaryDirectory() as directory:
            project = self.project(directory)
            for name in control.DOCS + ["code/analysis.R", "code/输入条件.md"]:
                (project / "交付" / name).write_bytes(b"existing delivery")
            with patch.object(control, "project_root", return_value=project), \
                 patch("agent.review.reference_audit.check_references", return_value={"verdict": "PASS"}), \
                 patch("agent.visualization.figure_plan.check_plan", return_value={"verdict": "PASS"}), \
                 patch("agent.review.result_value.check_result_value", return_value={"verdict": "PASS"}), \
                 patch("agent.writing.table_styles.audit_three_line", return_value=[{"issue": "内部网格"}]):
                with self.assertRaisesRegex(ValueError, "三线表检查未通过"):
                    control.validate_delivery("UKB006")

    def test_unverified_replay_blocks_delivery_before_old_quality_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            project = self.project(directory)
            for name in control.DOCS + ["code/analysis.R", "code/输入条件.md"]:
                (project / "交付" / name).write_bytes(b"synthetic delivery")
            with patch.object(control, "project_root", return_value=project), \
                 patch("agent.review.reference_audit.check_references", return_value={"verdict": "PASS"}), \
                 patch("agent.visualization.figure_plan.check_plan", return_value={"verdict": "PASS"}), \
                 patch("agent.review.result_value.check_result_value", return_value={"verdict": "PASS"}), \
                 patch("agent.writing.table_styles.audit_three_line", return_value=[]), \
                 patch.object(control, "docx_text", return_value="Synthetic completed content"), \
                 patch("agent.review.r_review_gate.check_code_review", side_effect=ValueError("缺少实际复现证据")) as code_review:
                with self.assertRaisesRegex(ValueError, "实际复现"):
                    control.validate_delivery("UKB006")
                code_review.assert_called_once_with(control.ROOT, project, phase="post")


if __name__ == "__main__":
    unittest.main(verbosity=2)
