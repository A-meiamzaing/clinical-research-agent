"""独立方法学设计与审查输入，不处理个人科研数据，也不自动批准方案。"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8), "Asia/Shanghai")
PHASES = {"pre": "分析前", "results": "结果阶段", "post": "分析后"}
PRE_REQUIRED = ("方案/研究方案.md", "方案/输入条件.md", "方案/方法矩阵.csv")
FROZEN_INPUTS = PRE_REQUIRED + ("方案/结果价值门槛.json", "方案/图表计划.json",
    "方案/前沿概念证据.json", "方案/研究问题架构.json", "方案/数据能力审查.json", "方案/机制证据图.json")
MATRIX_FIELDS = ("clinical_question", "estimand", "method", "reason", "data_requirements",
                 "assumptions", "diagnostics", "output", "priority", "not_used_reason", "multiplicity_plan")
DIMENSIONS = {
    "estimand": "临床问题、关联/预测/因果目标及目标量是否明确且相互一致？",
    "population_time": "人群、纳排、测量时序、时间零点与随访覆盖是否成立？",
    "variables": "暴露、结局、协变量的字段、单位、编码、公式和时间是否明确？",
    "confounding_bias": "混杂、反向因果、选择偏倚、信息偏倚和测量误差是否有针对性处理？",
    "method_applicability": "每种方法是否有明确问题、所需数据、假设、诊断、产物及取舍理由？",
    "missingness": "缺失与异常是否明示，模型是否禁止默认删行，处理方案是否预设？",
    "diagnostics_precision": "事件、信息量与参数复杂度是否支持精度，模型诊断是否充分？",
    "multiplicity": "主次目标、多重比较、亚组和探索是否预定义并有适当控制？",
    "absolute_risk_competing": "绝对风险、竞争事件与时间窗是否按实际研究问题处理？",
    "robustness": "敏感性是否对应实际偏倚，是否避免堆砌重复模型？",
    "execution_alignment": "分析前计划或分析后的代码、队列、结果、稿件是否保持可追溯一致？",
    "claims": "结论是否符合估计目标、设计、效应、精度及局限，未冒称外部验证？",
}


def _phase(phase: str) -> str:
    if phase not in PHASES:
        raise ValueError("phase 只能为 pre、results 或 post。")
    return phase


def source_manifest(project_root: Path, phase: str = "pre") -> dict[str, str]:
    """仅对方案及产物文件计算指纹，不读取或分析原始个人数据。"""
    _phase(phase)
    root = Path(project_root).resolve()
    paths = set()
    # 明确的冻结输入边界：普通后审报告不属于首次前审版本。
    paths.update(root / name for name in FROZEN_INPUTS if (root / name).is_file())
    if phase in {"results", "post"}:
        for name in ("代码/analysis.R", "复核/独立方法学分析前审查.json"):
            if (root / name).is_file():
                paths.add(root / name)
        for path in (root / "结果").rglob("*"):
            if path.is_file() and path.suffix.lower() in {".csv", ".json", ".md"}:
                paths.add(path)
    if phase == "post":
        if (root / "复核/独立方法学结果阶段审查.json").is_file():
            paths.add(root / "复核/独立方法学结果阶段审查.json")
        for path in (root / "交付").rglob("*"):
            if path.is_file() and path.suffix.lower() in {".csv", ".json", ".docx", ".md", ".r", ".tiff", ".png"}:
                paths.add(path)
    result = {}
    for path in sorted(paths):
        if not path.resolve().is_relative_to(root):
            raise ValueError("审查输入超出项目目录。")
        result[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def input_issues(project_root: Path, phase: str = "pre") -> list[str]:
    _phase(phase)
    root = Path(project_root)
    problems = []
    required = list(PRE_REQUIRED)
    if phase in {"results", "post"}:
        required += ["代码/analysis.R"]
    if phase == "post":
        required += ["交付/manuscript.docx"]
    for name in required:
        path = root / name
        if not path.is_file():
            problems.append("缺少：" + name)
            continue
        if path.stat().st_size == 0:
            problems.append("空文件：" + name)
        if path.suffix.lower() == ".md":
            text = path.read_text(encoding="utf-8-sig")
            if len(re.sub(r"\s", "", text)) < 150 or re.search(r"待填写|待补充|\[INSERT|\bTBD\b|候选，未冻结方案", text, re.I):
                problems.append("方案或输入仍为空骨架：" + name)
    matrix = root / "方案/方法矩阵.csv"
    if matrix.is_file():
        with matrix.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not set(MATRIX_FIELDS).issubset(reader.fieldnames or []):
                problems.append("方法矩阵缺少问题、目标、适用性或取舍列。")
            else:
                rows = list(reader)
                if not rows:
                    problems.append("方法矩阵为空。")
                for number, row in enumerate(rows, 2):
                    if row["priority"] not in {"required", "conditional", "excluded"}:
                        problems.append(f"方法矩阵第{number}行priority无效。")
                    if any(not str(row.get(field, "")).strip() for field in MATRIX_FIELDS if field != "not_used_reason"):
                        problems.append(f"方法矩阵第{number}行缺少方法适用性说明。")
                    if row["priority"] == "excluded" and not row["not_used_reason"].strip():
                        problems.append(f"方法矩阵第{number}行未说明不采用的理由。")
    if phase in {"results", "post"}:
        tables = [p for p in (root / "结果").rglob("*.csv")
                  if p.is_file() and p.stat().st_size and not re.search(r"^输入核查_|字段|可行性|缺失必需|交集|异常", p.name)]
        if not tables:
            problems.append("缺少实际研究结果表；输入可行性计数不算正式统计结果。")
    return problems


def check_review(project_root: Path, phase: str = "pre") -> dict:
    """主控制层关卡：必须有完整输入、版本匹配的实际独立审查及逐维依据。"""
    _phase(phase)
    project_root = Path(project_root)
    problems = input_issues(project_root, phase)
    if problems:
        raise ValueError("方法学审查输入未就绪：" + "；".join(problems))
    path = project_root / "复核" / f"独立方法学{PHASES[phase]}审查.json"
    if not path.is_file():
        raise ValueError("缺少独立方法学审查：" + path.name)
    review = json.loads(path.read_text(encoding="utf-8-sig"))
    if review.get("phase") != phase or review.get("verdict") != "PASS":
        raise ValueError("方法学审查未通过或阶段不匹配。")
    if not all(review.get(key) for key in ("reviewer", "reviewed_at", "evidence")):
        raise ValueError("方法学审查没有实际审查者、时间或证据。")
    if review.get("input_sha256") != source_manifest(project_root, phase):
        raise ValueError("方法学审查版本已改变，旧PASS失效。")
    dimensions = review.get("dimensions", {})
    for key in DIMENSIONS:
        if dimensions.get(key, {}).get("status") != "PASS" or not dimensions[key].get("evidence"):
            raise ValueError("方法学维度缺少通过依据：" + key)
    if phase in {"results", "post"}:
        check_review(project_root, "pre")
    if phase == "post":
        check_review(project_root, "results")
    return dict(phase=phase, verdict="PASS", reviewer=review["reviewer"], decision_file=str(path))


def prepare(root: Path, project_root: Path, output_dir: Path, phase: str = "pre") -> dict:
    """准备独立方法学审查材料；未审完时明确PENDING，已有决策不覆盖。"""
    _phase(phase)
    root, project_root, output_dir = Path(root), Path(project_root), Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / f"方法学{PHASES[phase]}审查输入.json"
    if output_file.exists():
        raise FileExistsError("审查输入已存在，请明确使用新输出目录，不覆盖。")
    problems = input_issues(project_root, phase)
    value = dict(verdict="PENDING", phase=phase, reviewer="", reviewed_at="", evidence=[],
                 input_sha256=source_manifest(project_root, phase),
                 prepared_at=datetime.now(TZ).isoformat(timespec="seconds"),
                 project_root=str(project_root), input_issues=problems,
                 dimensions={key: dict(status="PENDING", question=question, evidence=[], required_changes=[])
                             for key, question in DIMENSIONS.items()},
                 method_matrix_fields=list(MATRIX_FIELDS),
                 method_count_is_quality=False,
                 instructions="独立阅读全文、方案及适用数据条件后逐维审查。每种方法回答明确问题。R才执行科研数据分析；本工具未调用模型、未进行个体统计、不会自动PASS。")
    output_file.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    destination = project_root / "复核" / f"独立方法学{PHASES[phase]}审查.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        destination.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    task = ("你是独立方法学Agent。读取完整研究方案、输入条件和方法矩阵。先审目标、人群与时间，"
            "再审每种方法的问题、估计目标、数据要求、假设、诊断和产物。主效应、非线性、交互、"
            "绝对风险、竞争事件、缺失选择、稳健性应逐项考虑并给采用/不采用理由；不是全部强制。"
            "分析后逐项对照R代码、纳排、结果与稿件。没有实际可行性、版本对应和依据不能PASS。"
            "方法不适用、精度不足时缩减目标或停止，不搜索显著性。修改后的方案和结果重新审查。"
            + ("当前为results阶段，只审真实R结果与诊断，不要求完整稿件，不制作占位DOCX。"
               if phase == "results" else ""))
    (output_dir / "方法学审查任务.md").write_text(task, encoding="utf-8")
    return dict(phase=phase, verdict="PENDING", decision_file=str(destination),
                review_input=str(output_file), input_issues=problems,
                method_count_is_quality=False, scientific_analysis_executed=False)
