"""结果价值的独立成稿选择关卡；只读取方案与科研产物，不计算个体统计。"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8), "Asia/Shanghai")
DECISION = "复核/独立结果价值审查.json"
EVIDENCE_DECISION = "复核/独立结果价值审查_证据.json"

def _phase(phase):
    if phase not in {"evidence", "delivery"}:
        raise ValueError("phase只能为evidence或delivery。")
    return phase

def decision_path(phase):
    return EVIDENCE_DECISION if _phase(phase) == "evidence" else DECISION
POLICY = "方案/结果价值门槛.json"
EXECUTION = "复核/首次分析执行记录.json"
FLAGS = ("supports_primary_association", "clinically_interpretable", "robustness_supported",
         "selection_history_disclosed")
DIMENSIONS = {
    "primary_association": "预设主要目标是否有可信实际关联，而非仅某个探索P值显著？",
    "magnitude_precision": "效应量、区间及预设实质意义依据是否支持主要主张？",
    "absolute_risk": "实际绝对风险、风险差及时间窗是否支持临床解释；不适用须给理由？",
    "robustness": "预设敏感性与诊断是否支持主关联，是否避免挑选模型？",
    "confounding_bias": "混杂、反向因果、选择和测量偏倚会如何影响当前效应？",
    "multiplicity": "多重检验、亚组与探索选择是否完整披露并按计划处理？",
    "selection_validation": "所有选题和模型选择是否披露；探索关联是否按预设方案验证？",
    "clinical_interpretation": "标题、结论和正文是否符合实际效应、精度、设计与证据边界？",
}


def source_manifest(project_root: Path, phase="delivery") -> dict[str, str]:
    """证据阶段不依赖整稿；最终稿阶段另绑定交付及证据阶段结论。"""
    _phase(phase)
    from agent.review.methodology_review import source_manifest as method_manifest
    root = Path(project_root).resolve()
    result = method_manifest(root, "results")
    paths = {root / EXECUTION, root / "复核/独立方法学结果阶段审查.json"}
    if not (root / "代码/analysis.R").is_file():
        paths.add(root / "交付/code/analysis.R")
    if phase == "delivery":
        paths.add(root / EVIDENCE_DECISION)
        for path in (root / "交付").rglob("*"):
            if path.is_file() and path.suffix.lower() in {".docx", ".r", ".md", ".tiff"}:
                paths.add(path)
    for path in paths:
        if path.is_file():
            if not path.resolve().is_relative_to(root):
                raise ValueError("结果价值审查输入超出项目目录。")
            result[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip()) and not re.search(
        r"待填写|待补充|\bTBD\b|\[INSERT", value, re.I)


def _evidence(value) -> bool:
    return isinstance(value, list) and bool(value) and all(_text(item) for item in value)


def _time(value):
    if not isinstance(value, str):
        raise ValueError("时间必须是含时区的ISO时间。")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("时间必须含时区。")
    return result


def input_issues(project_root: Path, phase="delivery") -> list[str]:
    _phase(phase)
    root = Path(project_root)
    issues = []
    required = ["方案/研究方案.md", "方案/输入条件.md", POLICY]
    if phase == "delivery":
        required.append("交付/manuscript.docx")
    for name in required:
        path = root / name
        if not path.is_file() or path.stat().st_size == 0:
            issues.append("缺少或为空：" + name)
    if not any(path.is_file() and path.stat().st_size for path in
               (root / "代码/analysis.R", root / "交付/code/analysis.R")):
        issues.append("缺少可追溯R分析代码：代码/analysis.R或交付/code/analysis.R")
    tables = [path for path in (root / "结果").rglob("*.csv")
              if path.stat().st_size and not re.search(r"输入核查|字段|可行性|缺失必需|交集|异常", path.name)]
    if not tables:
        issues.append("缺少R生成的实际汇总结果CSV；稿件中的数字不能替代源结果。")
    if phase == "delivery":
        original, delivered = root / "代码/analysis.R", root / "交付/code/analysis.R"
        if original.is_file() and delivered.is_file() and original.read_bytes() != delivered.read_bytes():
            issues.append("交付R代码与实际分析R代码版本不一致。")
    issues.extend(policy_issues(root))
    return issues


def policy_issues(project_root: Path, before_analysis: bool = False) -> list[str]:
    """分析前纯标准检查；最终另核控制层首次运行回执，不追认自报时间。"""
    root = Path(project_root)
    issues = []
    for name in ("方案/研究方案.md", "方案/输入条件.md", POLICY):
        if not (root / name).is_file() or not (root / name).stat().st_size:
            issues.append("缺少或为空：" + name)
    policy_path = root / POLICY
    if policy_path.is_file():
        try:
            policy = json.loads(policy_path.read_text(encoding="utf-8-sig"))
            for key in ("primary_question", "primary_estimand", "effect_scale", "primary_model",
                        "association_definition", "clinical_importance_criterion", "criterion_basis",
                        "multiplicity_plan", "selection_history"):
                if not _text(policy.get(key)):
                    issues.append("预设结果价值依据缺少：" + key)
            if any(re.fullmatch(r"\s*[Pp]\s*[<≤=]\s*0?\.0?5\s*[。.]?\s*", str(policy.get(key, "")))
                   for key in ("clinical_importance_criterion", "criterion_basis")):
                issues.append("P值阈值不能作为临床实质意义标准或唯一依据。")
            if policy.get("frozen_before_effect_estimation") is not True:
                issues.append("实质意义标准未证明在效应估计前冻结；禁止根据当前结果倒推门槛。")
            try:
                frozen_at = _time(policy.get("frozen_at"))
                if frozen_at > datetime.now(TZ):
                    issues.append("标准冻结时间在未来。")
            except (ValueError, TypeError):
                frozen_at = None
                issues.append("缺少有效的标准冻结时间（需ISO格式和时区）。")
            receipt_path = root / EXECUTION
            if not receipt_path.is_file():
                if not before_analysis:
                    issues.append("缺少控制层首次分析执行回执；不能凭方案自报时间追认。")
            else:
                try:
                    receipt = json.loads(receipt_path.read_text(encoding="utf-8-sig"))
                    started = _time(receipt.get("analysis_started_at"))
                    if started > datetime.now(TZ) or (frozen_at is not None and frozen_at >= started):
                        issues.append("首次分析时间无效，或标准冻结不早于首次分析。")
                    if policy.get("analysis_started_at") and _time(policy["analysis_started_at"]) != started:
                        issues.append("方案自报首次分析时间与控制层回执不一致。")
                    if receipt.get("policy_sha256") != hashlib.sha256(policy_path.read_bytes()).hexdigest():
                        issues.append("冻结标准与首次执行回执的指纹不匹配。")
                    script = next((p for p in (root / "代码/analysis.R", root / "交付/code/analysis.R") if p.is_file()), None)
                    if script is None or receipt.get("r_script_sha256") != hashlib.sha256(script.read_bytes()).hexdigest():
                        issues.append("R代码与首次执行回执的指纹不匹配。")
                    for key in ("methodology_pre_check", "figure_pre_check"):
                        if not isinstance(receipt.get(key), dict) or receipt[key].get("verdict") != "PASS":
                            issues.append("首次执行回执缺少通过的独立分析前检查：" + key)
                except (ValueError, TypeError, AttributeError):
                    issues.append("首次分析执行回执无效。")
            if not isinstance(policy.get("exploratory_selection"), bool):
                issues.append("必须明示是否由探索筛选选题或主关联。")
            if policy.get("exploratory_selection") is True:
                if policy.get("validation_prespecified") is not True or not _text(policy.get("validation_plan")):
                    issues.append("探索筛选缺少预设验证方案。")
                if policy.get("validation_type") not in {"internal", "external"}:
                    issues.append("探索筛选必须明确内部/外部验证；同UKB内部留出不能称外部验证。")
        except (ValueError, TypeError, AttributeError):
            issues.append("结果价值门槛JSON结构无效。")
    return issues


def check_result_value(project_root: Path, phase="delivery") -> dict:
    """验收实际独立审查，不从P值、模型数量或旧质量PASS推断成稿资格。"""
    root = Path(project_root)
    _phase(phase)
    issues = input_issues(root, phase)
    if issues:
        raise ValueError("结果价值审查输入未就绪：" + "；".join(issues))
    path = root / decision_path(phase)
    if not path.is_file():
        raise ValueError("缺少独立结果价值审查。")
    review = json.loads(path.read_text(encoding="utf-8-sig"))
    if review.get("phase") != phase:
        raise ValueError("结果价值审查阶段不匹配；旧审查不能自动迁移。")
    if review.get("verdict") != "PASS":
        raise ValueError("结果价值审查未通过：" + str(review.get("verdict", "PENDING")))
    if not _text(review.get("reviewer")) or not _evidence(review.get("evidence")):
        raise ValueError("缺少实际独立审查者或可定位证据。")
    try:
        if _time(review.get("reviewed_at")) > datetime.now(TZ) + timedelta(minutes=5):
            raise ValueError("审查时间在未来。")
    except (ValueError, TypeError) as error:
        raise ValueError("结果价值审查时间无效。") from error
    if review.get("independence_confirmed") is not True:
        raise ValueError("写作者不能代替独立审查者判PASS。")
    if review.get("input_sha256") != source_manifest(root, phase):
        raise ValueError("结果价值审查版本已改变，旧PASS失效。")
    for flag in FLAGS:
        if review.get(flag) is not True:
            raise ValueError("结果价值条件未满足：" + flag)
    for key in DIMENSIONS:
        dimension = review.get("dimensions", {}).get(key, {})
        if dimension.get("status") != "PASS" or not _evidence(dimension.get("evidence")):
            raise ValueError("结果价值维度缺少通过依据：" + key)
    policy = json.loads((root / POLICY).read_text(encoding="utf-8-sig"))
    if policy["exploratory_selection"] and not _evidence(review.get("validation_evidence")):
        raise ValueError("探索关联尚无实际验证证据；不能以验证计划代替验证结果。")
    if phase == "delivery":
        check_result_value(root, "evidence")
    return dict(verdict="PASS", phase=phase, reviewer=review["reviewer"], decision_file=str(path),
                input_sha256=review["input_sha256"], p_value_alone_is_sufficient=False)


def prepare(root: Path, project_root: Path, output_dir: Path, phase="delivery") -> dict:
    """生成PENDING独立审查包；绝不覆盖已有决策或自动判定关联。"""
    root, project_root, output_dir = Path(root), Path(project_root), Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    _phase(phase)
    packet = output_dir / f"结果价值审查输入_{phase}.json"
    if packet.exists():
        raise FileExistsError("结果价值审查输入已存在，请用新输出目录，不覆盖。")
    value = dict(verdict="PENDING", phase=phase, reviewer="", reviewed_at="", independence_confirmed=False,
                 input_sha256=source_manifest(project_root, phase), evidence=[], validation_evidence=[],
                 prepared_at=datetime.now(TZ).isoformat(timespec="seconds"),
                 project_root=str(project_root), input_issues=input_issues(project_root, phase),
                 **{key: None for key in FLAGS},
                 dimensions={key: dict(status="PENDING", question=(
                     "证据阶段：拟支持的主要主张是否符合效应、精度、设计和证据边界？整稿另作delivery对齐。"
                     if phase == "evidence" and key == "clinical_interpretation" else question), evidence=[])
                             for key, question in DIMENSIONS.items()})
    packet.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    decision = project_root / decision_path(phase)
    decision.parent.mkdir(parents=True, exist_ok=True)
    if not decision.exists():
        decision.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "结果价值审查任务.md").write_text(
        "独立核对预设问题、实际效应及区间、临床意义依据、绝对风险、稳健性、混杂偏倚、"
        "多重比较、完整选题/模型筛选历史与验证。P<0.05不能单独通过。无关联或意义不足时"
        "保留真实结果并判NOT_SUPPORTED/REVISE/REJECT，不伪造、不刷显著、不倒推阈值。"
        "探索筛选须明示并按预设方案验证；同UKB内部验证不可冒称外部。"
        "缺方案、R汇总源结果或版本证据时PENDING；只读产物，不用Python分析个体数据。"
        + ("当前为evidence阶段，不要求完整稿件，不创建空DOCX；通过后才进入写作。" if phase == "evidence"
           else "当前为delivery阶段，必须复核证据阶段PASS及当前完整稿件对齐。"),
        encoding="utf-8")
    return dict(verdict="PENDING", phase=phase, decision_file=str(decision), review_input=str(packet),
                input_issues=value["input_issues"], scientific_analysis_executed=False,
                p_value_alone_is_sufficient=False)
