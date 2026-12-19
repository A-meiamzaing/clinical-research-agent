"""独立语言审查工具。词表产生问题单，最终结论必须来自版本匹配的语义复核。"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8), "Asia/Shanghai")
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
DOCUMENTS = {
    "英文完整稿": ("manuscript", "英文稿"),
    "中文完整稿": ("中文稿", "manuscript_zh"),
    "投稿信": ("cover_letter", "cover letter"),
    "补充材料": ("supplementary_material", "supplementary material", "补充材料"),
}
PLACEHOLDER = re.compile(r"\[INSERT|\bTBD\b|\bPLACEHOLDER\b|待填写|待核实|待补充", re.I)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_writing_skills(root: Path, rules: dict | None = None) -> list[dict]:
    """加载已固定的真实技能原文，不把可漂移路径当作已采用证据。"""
    root = Path(root).resolve()
    if rules is None:
        rules = json.loads((root / "配置/语言审查规则.json").read_text(encoding="utf-8-sig"))
    sources = rules.get("skill_sources", [])
    if {v.get("id") for v in sources} != {"anti-defensive-writing", "anti-defensive-writing-en"} or len(sources) != 2:
        raise ValueError("反防御性写作须提供两份中英文技能原文。")
    loaded = []
    for item in sources:
        relative = item.get("path", "")
        path = (root / relative).resolve()
        if (Path(relative).is_absolute() or not path.is_relative_to(root / "参考代码/写作Skill")
                or not path.is_file() or digest(path) != item.get("sha256")):
            raise ValueError("写作技能缺失、越界或指纹改变，须明确更新版本后复审。")
        loaded.append(dict(item, content=path.read_text(encoding="utf-8")))
    return loaded


def paragraphs(path: Path) -> list[tuple[str, str]]:
    """保留 XML 段落或文本物理行定位，包含正文、表格及页眉页脚。"""
    if path.suffix.lower() == ".docx":
        result = []
        with zipfile.ZipFile(path) as archive:
            parts = [p for p in archive.namelist() if p == "word/document.xml" or
                     re.fullmatch(r"word/(?:header|footer)\d*\.xml", p)]
            for part in sorted(parts):
                tree = ET.fromstring(archive.read(part))
                for index, paragraph in enumerate(tree.iter(W + "p"), 1):
                    value = "".join(t.text or "" for t in paragraph.iter(W + "t"))
                    if value.strip():
                        result.append((f"{part}:paragraph[{index}]", value))
        return result
    return [(f"line[{number}]", line) for number, line in
            enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1) if line.strip()]


def sentences(value: str) -> list[str]:
    # 句界定位供逐句复核；缩写等特殊结构在段落上下文中人工判断。
    return [s.strip() for s in re.split(r"(?<=[。！？!?])\s*|(?<=\.)\s+(?=[A-Z\u4e00-\u9fff])", value)
            if s.strip()]


def discover(project_root: Path) -> tuple[Path, list[tuple[str, Path]]]:
    delivery = project_root / "交付" if (project_root / "交付").is_dir() else project_root
    selected = []
    missing = []
    for role, names in DOCUMENTS.items():
        found = [delivery / (name + extension) for extension in (".docx", ".md", ".txt")
                 for name in names if (delivery / (name + extension)).is_file()]
        if not found:
            missing.append(role)
        else:
            # 同一角色有多种格式时全部审查，防止草稿与 DOCX 内容不同。
            selected.extend((role, path) for path in found)
    if missing:
        raise ValueError("语言审查尚未就绪，缺少：" + "、".join(missing))
    for filename in ("abstract.docx", "abstract.md", "abstract.txt", "摘要.docx", "摘要.md", "摘要.txt"):
        path = delivery / filename
        if path.is_file():
            selected.append(("独立摘要", path))
    return delivery, selected


def semantic_verdict(project_root: Path, hashes: dict, corpus: list[dict], policy_hashes: dict) -> tuple[str, str, dict | None]:
    proof = project_root / "复核/独立语言审查.json"
    if not proof.is_file():
        return "PENDING", "词表扫描不等于逐句语义审查；等待独立复核证据。", None
    value = json.loads(proof.read_text(encoding="utf-8-sig"))
    if value.get("input_sha256") != hashes:
        return "PENDING", "语义复核版本与当前全部输入文件不一致，须重新审查。", value
    if not value.get("semantic_review_completed") or not value.get("reviewer") or not value.get("reviewed_at") or not value.get("evidence"):
        return "PENDING", "缺少审查者、审查时间、实际证据或语义完成标记。", value
    if value.get("policy_sha256") != policy_hashes:
        return "PENDING", "语言规则或技能版本不同，须按当前规则重新逐句复核。", value
    context = value.get("reviewer_context_id")
    producers = value.get("producer_context_ids")
    if (not isinstance(context, str) or not context.strip() or not isinstance(producers, list)
            or not producers or any(not isinstance(v, str) or not v.strip() for v in producers)
            or context in producers):
        return "PENDING", "语言审查缺少独立于写作者的上下文记录。", value
    decisions = value.get("sentence_reviews", [])
    expected = {row["sentence_id"] for row in corpus}
    ids = [row.get("sentence_id") for row in decisions]
    if len(ids) != len(expected) or set(ids) != expected:
        return "PENDING", "逐句复核覆盖不完整或存在重复，不能判为零保护性语言。", value
    if any(row.get("decision") not in {"KEEP", "REWRITE"} or not str(row.get("reason", "")).strip()
           for row in decisions):
        return "PENDING", "逐句复核缺少明确判断或依据。", value
    if value.get("verdict") not in {"PASS", "REVISE", "REJECT", "PENDING"}:
        return "PENDING", "未提供有效的语义复核结论。", value
    if any(row.get("decision") == "REWRITE" for row in decisions) or value.get("unresolved_protective_language_count") != 0:
        return "REVISE", "仍有待修改句子或未解决的保护性语言；修改后重新按版本复核。", value
    return value["verdict"], "已找到版本匹配的逐句复核记录；其证据真实性仍由审查者负责。", value


def audit(root: Path, project_root: Path, output_dir: Path) -> dict:
    """不修改稿件。缺稿/空稿/占位符明确报错，正常扫描总是等待独立语义审查。"""
    root, project_root, output_dir = Path(root), Path(project_root), Path(output_dir)
    rules = json.loads((root / "配置/语言审查规则.json").read_text(encoding="utf-8-sig"))
    skills = load_writing_skills(root, rules)
    policy_hashes = {"配置/语言审查规则.json": digest(root / "配置/语言审查规则.json")}
    policy_hashes.update({item["path"]: item["sha256"] for item in skills})
    facts = project_root / "结果/结果数字账本.json"
    if facts.is_file():
        policy_hashes["结果/结果数字账本.json"] = digest(facts)
    delivery, selected = discover(project_root)
    hashes: dict[str, str] = {}
    corpus: list[dict] = []
    findings: list[dict] = []
    for role, path in selected:
        name = path.relative_to(delivery).as_posix()
        hashes[name] = digest(path)
        blocks = paragraphs(path)
        if sum(len(re.sub(r"\s", "", value)) for _, value in blocks) < 20:
            raise ValueError(f"语言审查拒绝空稿或过短骨架：{name}")
        for locator, paragraph in blocks:
            if PLACEHOLDER.search(paragraph):
                raise ValueError(f"语言审查拒绝占位稿：{name} {locator}")
            for index, sentence in enumerate(sentences(paragraph), 1):
                sentence_id = f"{name}::{locator}::sentence[{index}]"
                row = dict(sentence_id=sentence_id, document=name, role=role, locator=locator,
                           paragraph=paragraph, original_sentence=sentence, input_sha256=hashes[name])
                corpus.append(row)
                for rule in rules["rules"]:
                    match = re.search(rule["pattern"], sentence, re.I)
                    if match:
                        findings.append(dict(sentence_id=sentence_id, document=name, role=role,
                            locator=locator, original_sentence=sentence, matched_text=match.group(),
                            rule_id=rule["id"], issue_type=rule["type"], suggestion=rule["suggestion"],
                            requires_semantic_review=True, context_only=rule.get("context_only", False),
                            status="PENDING", semantic_reason="", proposed_rewrite="", input_sha256=hashes[name]))
    verdict, reason, proof = semantic_verdict(project_root, hashes, corpus, policy_hashes)
    if proof and verdict != "PENDING":
        decisions = {row["sentence_id"]: row for row in proof["sentence_reviews"]}
        for finding in findings:
            decision = decisions[finding["sentence_id"]]
            finding["status"] = "SEMANTIC_" + decision["decision"]
            finding["semantic_reason"] = decision["reason"]
            finding["proposed_rewrite"] = decision.get("replacement", "")
    output_dir.mkdir(parents=True, exist_ok=True)
    fields = ["sentence_id", "document", "role", "locator", "original_sentence", "matched_text",
              "rule_id", "issue_type", "suggestion", "requires_semantic_review", "context_only", "status",
              "semantic_reason", "proposed_rewrite", "input_sha256"]
    with (output_dir / "语言问题单.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(findings)
    prompt = """你是独立语言审查 Agent。逐句阅读全文和段落上下文，目标是零空泛保护性语言。
对每个句子给 KEEP 或 REWRITE、依据和必要的具体改写。清理免责兜底、无内容谨慎、空泛未来研究、无证据价值宣称。
关联与因果边界、置信区间、真实不确定性、阴性结果和具体局限是研究事实；用精确直接措辞表达，不能为了删 may/might/可能 而改变结论。
不得自动批量替换。词表零命中不能判 PASS。检查标题、摘要、结论及中英文措辞一致性。
逐句复核确实完成后，写入项目/复核/独立语言审查.json，记录 reviewer、reviewed_at、input_sha256、evidence、
semantic_review_completed、unresolved_protective_language_count、verdict、sentence_reviews。
input_sha256 必须与本输入全部文件逐项匹配；sentence_reviews 必须覆盖全部 sentence_id，包含 decision 和非空 reason。
仍需改写时 verdict=REVISE；缺证据或未读完为 PENDING。只有修改完成、当前版本逐句复核通过，保护性废话残留为0，才可 PASS。
此初筛工具未调用语义模型，不能把它输出的问题单当作已完成语言审查。"""
    prompt += "\n上游技能原文按skill_sources提供。科研事实规则优先于原文中的‘不说输’、重选主结果或删除不利实验建议。" \
        "不得改变冻结主要目标、数值、方法、模型、引用与因果层级；完整保留预设阴性结果、失败诊断、区间和具体局限。" \
        "先核对审定事实，再以最强的已支持贡献组织文字。不得机械删除may、only、observational等词。" \
        "审签须填写policy_sha256、reviewer_context_id和producer_context_ids，审查上下文不能等于任一作者上下文。"
    handoff = dict(instructions=prompt, input_sha256=hashes, policy_sha256=policy_hashes,
                   skill_sources=skills, scientific_integrity_override=rules['scientific_integrity_override'],
                   audited_facts_path=str(facts) if facts.is_file() else None,
                   audited_facts_text=facts.read_text(encoding="utf-8-sig") if facts.is_file() else None,
                   audited_facts_status='SOURCE_BOUND_REQUIRES_REVIEW' if facts.is_file() else 'MISSING_NO_FACT_VERIFICATION',
                   sentences=corpus, findings=findings,
                   required_semantic_review=str(project_root / "复核/独立语言审查.json"))
    (output_dir / "语言语义复核输入.json").write_text(json.dumps(handoff, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "语言审查任务.md").write_text(prompt, encoding="utf-8")
    report = dict(agent="language_review_agent", checked_at=datetime.now(TZ).isoformat(timespec="seconds"),
                  project_root=str(project_root), output_directory=str(output_dir), input_sha256=hashes, policy_sha256=policy_hashes,
                  scanned_documents=len(selected), scanned_sentences=len(corpus), lexical_findings=len(findings),
                  verdict=verdict, reason=reason, semantic_review_completed=bool(proof and verdict != "PENDING"),
                  automatic_replacement=False, zero_hits_is_pass=False)
    (output_dir / "语言审查结果.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    # 扫描过程中若稿件变化，不能把结果挂到错误版本。
    policy_changed = any(not (root / name).is_file() or digest(root / name) != expected
                         for name, expected in policy_hashes.items() if name != "结果/结果数字账本.json")
    facts_changed = "结果/结果数字账本.json" in policy_hashes and (
        not facts.is_file() or digest(facts) != policy_hashes["结果/结果数字账本.json"])
    if policy_changed or facts_changed or any(digest(path) != hashes[path.relative_to(delivery).as_posix()] for _, path in selected):
        report.update(verdict="PENDING", reason="扫描过程中稿件变化，须重新审查。", semantic_review_completed=False)
        (output_dir / "语言审查结果.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        raise RuntimeError("语言审查过程中输入稿件变化，结果不能用于验收。")
    return report
