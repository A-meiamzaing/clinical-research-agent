"""独立质量审查输入。准备工作不会替审稿者填写通过结论。"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

from agent.literature.pubmed import TZ

DIMENSIONS = {
    "title": "标题是否准确表达研究对象、设计和新增信息；是否夸大因果、临床用途或首次发现。",
    "conclusion": "结论是否逐项由效应量、置信区间、绝对风险、稳健性和设计支持；阴性结果是否如实报告。",
    "text": "引言缺口、方法可复现性、结果完整性、讨论深度、引用及中英文数字一致性。",
    "workload": "研究问题所需的证据是否完整；主分析、针对偏倚的敏感性、模型诊断与验证是否有必要且充分，不能靠模型数量凑工作量。",
    "statistics": "目标效应、时间零点、缺失、混杂、竞争风险、多重比较、事件数与精度、诊断是否正确。",
    "novelty": "与最近似原始研究逐项比较，新增问题、设计或证据是否成立；不是机械换暴露或结局。",
}


def prepare_review(root: Path, project_root: Path, output_dir: Path) -> dict:
    root, project_root, output_dir = Path(root), Path(project_root), Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    delivery = project_root / "交付"
    hashes = {}
    if delivery.is_dir():
        for path in sorted(delivery.rglob("*")):
            if path.is_file() and path.suffix.lower() in {".docx", ".tiff", ".r", ".md"}:
                hashes[path.relative_to(delivery).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    expected = ["cover_letter.docx", "manuscript.docx", "中文稿.docx", "supplementary_material.docx",
                "拟投期刊推荐.docx", "code/analysis.R", "code/输入条件.md"]
    missing = [name for name in expected if name not in hashes]
    review = dict(verdict="PENDING", reviewer="", reviewed_at="", input_sha256=hashes,
        evidence=[], benchmark_sources=[],
        prepared_at=datetime.now(TZ).isoformat(timespec="seconds"),
        project_root=str(project_root), delivery_root=str(delivery), missing_inputs=missing,
        dimensions={key: dict(status="PENDING", question=question, manuscript_locations=[],
                              evidence=[], benchmark_pmids=[], required_changes=[])
                    for key, question in DIMENSIONS.items()},
        rule="必须结合真实已核验分区的对照文献和完整研究产物独立判断，不能以文件齐全或自动分数替代。")
    review_path = project_root / "复核/独立质量审查.json"
    review_path.parent.mkdir(parents=True, exist_ok=True)
    input_path = output_dir / "质量审查输入.json"
    if input_path.exists():
        raise FileExistsError("审查输入文件已存在，请显式指定新的输出目录，防止覆盖。")
    input_path.write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")
    # 已有结论不覆盖；新一轮文件hash由审查者复核，一旦稿件改变旧PASS不得继续适用。
    if not review_path.exists():
        review_path.write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")
    radar = root / "状态/文献雷达最新状态.json"
    context = dict(quality_review_input=str(input_path), decision_file=str(review_path), verdict="PENDING",
        missing_inputs=missing, file_count=len(hashes),
        radar_state_file=str(radar) if radar.exists() else None,
        evidence_requirement="至少逐项对照最近似原始研究；二区来源需体系、年份、来源URL与核验日期。")
    (output_dir / "审查交接.json").write_text(json.dumps(context, ensure_ascii=False, indent=2), encoding="utf-8")
    return context
