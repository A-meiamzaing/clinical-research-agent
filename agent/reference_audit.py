"""引用数与文献清单一致性检查。离线核对已保存的公开记录，不伪造来源。"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
FIELDS = ("reference_id", "pmid", "doi", "title", "year", "journal", "source_url",
          "verification_status", "cited_locations", "role")
MINIMUM, MAXIMUM = 30, 40
TZ = timezone(timedelta(hours=8), "Asia/Shanghai")


def normal_doi(value: str) -> str:
    value = str(value or "").strip().lower()
    value = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi\s*:\s*)", "", value)
    return value.rstrip(" .;,")


def normal_title(value: str) -> str:
    return re.sub(r"[^\w]", "", str(value or "").casefold())


def _read_docx(path: Path) -> list[dict]:
    with zipfile.ZipFile(path) as archive:
        tree = ET.fromstring(archive.read("word/document.xml"))
        rows = []
        for index, paragraph in enumerate(tree.findall(f"./{W}body//{W}p"), 1):
            text = "".join(t.text or "" for t in paragraph.iter(W + "t"))
            superscript = []
            for run in paragraph.findall(W + "r"):
                align = run.find(f"{W}rPr/{W}vertAlign")
                if align is not None and align.get(W + "val") == "superscript":
                    superscript.append("".join(t.text or "" for t in run.iter(W + "t")))
            if text.strip():
                rows.append(dict(text=text.strip(), superscript=superscript,
                                 native_number=paragraph.find(f"{W}pPr/{W}numPr") is not None,
                                 location=f"word/document.xml:paragraph[{index}]"))
        return rows


def _expand(value: str) -> list[int]:
    output = []
    for token in re.split(r"[,;，；]", value):
        parts = re.split(r"[-–—]", token.strip())
        if len(parts) == 1:
            output.append(int(parts[0]))
        elif len(parts) == 2:
            low, high = map(int, parts)
            if low > high or high - low > 100:
                raise ValueError("引用编号范围无效。")
            output.extend(range(low, high + 1))
        else:
            raise ValueError("引用编号无法解析。")
    return output


def inspect_document(path: Path) -> dict:
    rows = _read_docx(path)
    headings = [i for i, row in enumerate(rows) if re.fullmatch(
        r"(?:\d+[.、]?\s*)?(?:references|bibliography|参考文献)", row["text"], re.I)]
    if len(headings) != 1:
        return dict(reference_count=None, references=[], citations=[], issues=["参考文献章节不存在或不唯一，须人工定位。"], supported=False)
    start = headings[0]
    references, issues = [], []
    for row in rows[start + 1:]:
        if re.match(r"^(?:figure legends?|table legends?|figures?|tables?|图注|表注|致谢|附录)(?:\s|$)", row["text"], re.I):
            break
        match = re.match(r"^(?:\[(\d+)\]|(\d+)[.)、])\s*(.+)$", row["text"])
        if match:
            references.append(dict(reference_id=int(match[1] or match[2]), text=match[3], location=row["location"]))
        elif row["native_number"]:
            issues.append("参考文献采用Word原生编号，当前解析器不推断显示编号；须转换为明确编号或增加专门适配。")
        elif references:
            references[-1]["text"] += " " + row["text"]
        else:
            issues.append("参考文献条目没有明确编号，不能据段落数冒充引用数。")
    ids = [r["reference_id"] for r in references]
    if ids != list(range(1, len(ids) + 1)):
        issues.append("参考文献编号重复、缺号或顺序错误。")
    citations = []
    for row in rows[:start]:
        candidates = re.findall(r"\[([\d\s,;，；–—-]+)\]|\(([\d\s,;，；–—-]+)\)", row["text"])
        values = [(a or b, "square" if a else "round") for a, b in candidates]
        values += [(value, "superscript") for value in row["superscript"]]
        for value, kind in values:
            if not re.fullmatch(r"[\d\s,;，；–—-]+", value):
                continue
            try:
                expanded = _expand(value)
            except ValueError:
                issues.append(f"引用编号范围无法解析：{row['location']}")
                continue
            # 排除显然为样本人数等大整数；短数字括号仍需语义核对是否引用。
            if expanded and (kind != "round" or max(expanded) <= max(100, len(ids) + 10)):
                citations.extend(dict(reference_id=n, location=row["location"]) for n in expanded)
    used = {row["reference_id"] for row in citations}
    missing = sorted(set(ids) - used)
    unknown = sorted(used - set(ids))
    if missing:
        issues.append(f"文末列出但正文未发现数字引用：{missing}")
    if unknown:
        issues.append(f"正文引用编号无文末条目：{unknown}")
    first_seen = list(dict.fromkeys(c["reference_id"] for c in citations))
    if first_seen and first_seen != sorted(first_seen):
        issues.append("正文引用首次出现顺序未按编号递增。")
    supported = not any("不能" in issue or "无法解析" in issue or "原生编号" in issue for issue in issues)
    if not citations:
        issues.append("未识别数字正文引用，引用样式须人工适配。")
        supported = False
    return dict(reference_count=len(references) if supported else None,
                references=references, citations=citations, issues=issues, supported=supported)


def _source_records(project: Path) -> list[dict]:
    records = []
    for name in ("metadata.json", "metadata.csv", "参考文献来源记录.json"):
        path = project / "文献" / name
        if not path.exists():
            continue
        if path.suffix == ".csv":
            with path.open(encoding="utf-8-sig", newline="") as stream:
                records.extend(csv.DictReader(stream))
        else:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
            rows = value if isinstance(value, list) else value.get("records", [])
            records.extend(rows)
    return records


def audit(root: Path, project_root: Path, output_dir: Path | None = None) -> dict:
    root, project = Path(root), Path(project_root)
    manuscript = project / "交付/manuscript.docx"
    issues, pending = [], []
    files = {}
    if not manuscript.is_file():
        issues.append("缺少英文manuscript.docx。")
        inspection = dict(reference_count=None, references=[], citations=[], issues=[], supported=False)
    else:
        files["交付/manuscript.docx"] = hashlib.sha256(manuscript.read_bytes()).hexdigest()
        inspection = inspect_document(manuscript)
        (issues if inspection["supported"] else pending).extend(inspection["issues"])
        count = inspection["reference_count"]
        if count is not None and not MINIMUM <= count <= MAXIMUM:
            issues.append(f"英文稿实际列出{count}篇参考文献，必须为{MINIMUM}–{MAXIMUM}篇。")
        if not inspection["supported"]:
            pending.append("参考文献或引用样式未完整支持，需要人工适配。")
    listing = project / "文献/参考文献清单.csv"
    canonical = []
    if not listing.is_file():
        pending.append("缺少文献/参考文献清单.csv，尚未核对去重、来源和逐条引用职责。")
    else:
        files["文献/参考文献清单.csv"] = hashlib.sha256(listing.read_bytes()).hexdigest()
        with listing.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not set(FIELDS).issubset(reader.fieldnames or []):
                issues.append("参考文献清单缺少必需列。")
            else:
                canonical = list(reader)
        if canonical and not MINIMUM <= len(canonical) <= MAXIMUM:
            issues.append("规范清单条数不在30–40篇范围。")
        pmids, dois, titles = set(), set(), set()
        for source_name in ("metadata.json", "metadata.csv", "参考文献来源记录.json"):
            source_path = project / "文献" / source_name
            if source_path.is_file():
                files["文献/" + source_name] = hashlib.sha256(source_path.read_bytes()).hexdigest()
        sources = _source_records(project)
        for row in canonical:
            identity = row["reference_id"]
            pmid, doi = row["pmid"].strip(), normal_doi(row["doi"])
            title = normal_title(row["title"])
            if not pmid and not doi:
                issues.append(f"引用{identity}没有PMID或DOI。")
            if (pmid and not pmid.isdigit()) or (doi and not re.fullmatch(r"10\.\d{4,9}/\S+", doi)):
                issues.append(f"引用{identity}的PMID或DOI格式无效。")
            if not title or not row["journal"].strip() or not re.fullmatch(r"\d{4}", row["year"].strip()):
                issues.append(f"引用{identity}缺有效题名、年份或期刊。")
            if (pmid and pmid in pmids) or (doi and doi in dois) or (title and title in titles):
                issues.append(f"引用{identity}与其他条目重复，不能重复凑数。")
            pmids.add(pmid) if pmid else None
            dois.add(doi) if doi else None
            titles.add(title) if title else None
            host = (urlparse(row["source_url"]).hostname or "").lower()
            if not host or not row["cited_locations"].strip() or not row["role"].strip():
                issues.append(f"引用{identity}缺来源URL、引用位置或承担的论证职责。")
            if row["verification_status"] != "VERIFIED":
                pending.append(f"引用{identity}尚无核验通过记录。")
            matched = [source for source in sources if
                       (pmid and str(source.get("pmid", "")) == pmid) or
                       (doi and normal_doi(source.get("doi", "")) == doi)]
            if not matched:
                pending.append(f"引用{identity}没有匹配的已保存PubMed/出版来源记录。")
            elif not any(normal_title(source.get("title", "")) == title for source in matched):
                issues.append(f"引用{identity}题名与已保存的来源记录不一致。")
            else:
                for source in matched:
                    for field, normalize in (("pmid", lambda v: str(v).strip()), ("doi", normal_doi)):
                        left, right = normalize(row[field]), normalize(source.get(field, ""))
                        if left and right and left != right:
                            issues.append(f"引用{identity}的{field}与来源记录冲突。")
                    for field in ("year", "journal"):
                        source_value = str(source.get(field, "")).strip()
                        if not source_value:
                            pending.append(f"引用{identity}来源记录缺{field}，须补核验。")
                        elif normal_title(source_value) != normal_title(row[field]):
                            issues.append(f"引用{identity}的{field}与来源记录冲突（期刊缩写须人工确认并统一）。")
        canonical_ids = [str(row["reference_id"]) for row in canonical]
        doc_ids = [str(row["reference_id"]) for row in inspection["references"]]
        if inspection["supported"] and canonical_ids != doc_ids:
            issues.append("参考清单编号与英文文末条目不一致。")
        for row, reference in zip(canonical, inspection["references"]):
            doi = normal_doi(row["doi"])
            text = reference["text"]
            if normal_title(row["title"]) not in normal_title(text):
                issues.append(f"英文文末引用{row['reference_id']}题名与清单不一致。")
            doc_dois = [normal_doi(v) for v in re.findall(r"10\.\d{4,9}/[^\s]+", text, re.I)]
            if doc_dois and doi not in doc_dois:
                issues.append(f"英文文末引用{row['reference_id']}DOI与清单不一致。")
            # 合法文献可以不印DOI；此时身份由题名、年份和已保存来源共同确认。
            if not re.search(r"(?<!\d)" + re.escape(row["year"].strip()) + r"(?!\d)", text):
                issues.append(f"英文文末引用{row['reference_id']}年份与清单不一致。")
    chinese = project / "交付/中文稿.docx"
    if not chinese.exists():
        pending.append("缺少中文稿，不能核对双语引用一致性。")
    else:
        files["交付/中文稿.docx"] = hashlib.sha256(chinese.read_bytes()).hexdigest()
        zh = inspect_document(chinese)
        (issues if zh["supported"] else pending).extend("中文稿：" + item for item in zh["issues"])
        if zh["supported"] and inspection["supported"] and zh["reference_count"] != inspection["reference_count"]:
            issues.append("中英文参考文献条数不一致。")
        if zh["supported"] and inspection["supported"] and {c["reference_id"] for c in zh["citations"]} != {c["reference_id"] for c in inspection["citations"]}:
            issues.append("中英文正文引用编号集合不一致。")
        if not zh["supported"]:
            pending.append("中文稿引用样式需人工核查。")
        for en_ref, zh_ref in zip(inspection["references"], zh["references"]):
            en_doi = {normal_doi(v) for v in re.findall(r"10\.\d{4,9}/[^\s]+", en_ref["text"], re.I)}
            zh_doi = {normal_doi(v) for v in re.findall(r"10\.\d{4,9}/[^\s]+", zh_ref["text"], re.I)}
            if en_ref["reference_id"] != zh_ref["reference_id"] or en_doi != zh_doi:
                issues.append(f"中英文文末引用{en_ref['reference_id']}身份标识不一致。")
    structural_verdict = "FAIL" if issues else "PENDING" if pending else "PASS"
    semantic_path = project / "复核/参考文献语义审查.json"
    if not semantic_path.is_file():
        pending.append("缺少独立参考文献语义审查，须逐条确认括号/上标确为引用且论断得到支持。")
    else:
        semantic = json.loads(semantic_path.read_text(encoding="utf-8-sig"))
        if semantic.get("verdict") != "PASS" or semantic.get("reviewer_role") != "independent_reference_reviewer":
            pending.append("参考文献语义审查未由独立引用审查角色判定PASS。")
        if semantic.get("input_sha256") != files:
            pending.append("参考文献语义审查版本过期或未绑定全部稿件、清单和来源记录。")
        reviews = semantic.get("references", [])
        if ({str(v.get("reference_id")) for v in reviews} != {str(v["reference_id"]) for v in canonical}
                or len(reviews) != len(canonical)
                or any(v.get("verdict") != "PASS" or not v.get("claim") or not v.get("cited_locations") for v in reviews)):
            pending.append("独立语义审查未逐条记录全部引用的论断、位置及PASS。")
    result = dict(verdict="FAIL" if issues else "PENDING" if pending else "PASS",
                  structural_verdict=structural_verdict,
                  checked_at=datetime.now(TZ).isoformat(timespec="seconds"),
                  minimum=MINIMUM, maximum=MAXIMUM, reference_count=inspection["reference_count"],
                  canonical_count=len(canonical), issues=issues, pending=pending,
                  input_sha256=files, document_inspection=inspection,
                  semantic_claim_support_review="REQUIRED_SEPARATELY",
                  note="程序核对来源与引用结构，并要求绑定当前版本的独立语义报告；程序本身不判断论断语义或期刊质量。")
    if output_dir is not None:
        output = Path(output_dir)
        output.mkdir(parents=True, exist_ok=True)
        (output / "参考文献审计.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def check_references(root: Path, project_root: Path) -> dict:
    result = audit(root, project_root)
    if result["verdict"] != "PASS":
        raise ValueError("参考文献未通过：" + "；".join(result["issues"] + result["pending"]))
    return result
