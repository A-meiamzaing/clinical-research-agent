"""研究设计前置关卡：核查交接、证据文件与独立审查；不做科研统计或模型调用。"""
from __future__ import annotations
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8))
INPUTS = {
    "frontier_literature": "方案/前沿概念证据.json",
    "research_architect": "方案/研究问题架构.json",
    "data_opportunity": "方案/数据能力审查.json",
    "mechanism_evidence": "方案/机制证据图.json",
}
DECISION = "复核/独立研究设计审查.json"
DIMENSIONS = ("novelty", "clinical_question", "data_time", "precision", "method_alignment", "mechanism", "constraints")
ROUTES = {"new_method", "population", "mechanism_to_cohort"}
JOURNAL_IDS = {f"J{number:02d}" for number in range(1, 20)}
READING_LEVELS = {"metadata", "abstract", "full_text", "field_metadata", "r_aggregate"}
QUESTION_FIELDS = ("population", "exposure", "comparator", "outcome", "time_zero", "horizon", "estimand", "objective_type")
FORBIDDEN = {".secrets", "内部数据", "本机异常", "ukbdata.csv", "nmr.csv", "shoushu+hospital_icd910.csv"}


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and not re.search(r"待填写|待补充|\bTBD\b|\[INSERT", value, re.I)


def _read(path):
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("设计交接文件必须为JSON对象。")
    return value


def _safe(root, relative):
    if not isinstance(relative, str) or not relative.strip():
        raise ValueError("来源缺少相对路径。")
    path = Path(relative)
    if path.is_absolute() or any(part.casefold() in FORBIDDEN for part in path.parts):
        raise ValueError("来源指向凭据、个体数据或原始CSV，禁止读取。")
    result = (root / path).resolve()
    if not result.is_relative_to(root.resolve()) or len(path.parts) < 2 or path.parts[0] not in {"文献", "方案", "结果", "代码"}:
        raise ValueError("来源路径越界或不在设计证据白名单。")
    if result.suffix.lower() not in {".json", ".csv", ".md", ".txt", ".pdf", ".xml", ".r"}:
        raise ValueError("来源文件类型不在白名单。")
    if relative.replace("\\", "/") in INPUTS.values():
        raise ValueError("交接JSON不能自引或互引充当源证据。")
    return result


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_manifest(project_root):
    root = Path(project_root).resolve()
    paths = set()
    for relative in INPUTS.values():
        path = root / relative
        if path.is_file():
            if not path.resolve().is_relative_to(root):
                raise ValueError("设计文件越界。")
            paths.add(path)
            sources = _read(path).get("sources", [])
            if not isinstance(sources, list) or any(not isinstance(s, dict) for s in sources):
                raise ValueError("设计来源必须是JSON对象列表。")
            for source in sources:
                p = _safe(root, source.get("path"))
                if p.is_file():
                    paths.add(p)
    return {p.relative_to(root).as_posix(): _sha(p) for p in sorted(paths)}


def _input_issues(project_root):
    root = Path(project_root).resolve()
    issues, documents, source_identity = [], {}, {}
    for role, relative in INPUTS.items():
        path = root / relative
        if not path.is_file():
            issues.append("缺少：" + relative)
            continue
        if not path.resolve().is_relative_to(root):
            issues.append("设计交接文件越界：" + relative)
            continue
        try:
            value = _read(path)
        except (ValueError, OSError) as error:
            issues.append(relative + "：无效JSON对象")
            continue
        documents[role] = value
        if value.get("schema_version") != 1 or value.get("role") != role or value.get("status") != "READY" or not _text(value.get("context_id")):
            issues.append(relative + "：缺少版本、正确role/context_id或READY实际产物；作者不能自判PASS")
        sources = value.get("sources", [])
        if not isinstance(sources, list) or not sources:
            issues.append(relative + "：缺少可定位源证据")
            sources = []
        source_ids = set()
        for source in sources:
            if not isinstance(source, dict) or not _text(source.get("id")):
                issues.append(relative + "：源证据缺少id")
                continue
            if source["id"] in source_ids:
                issues.append(relative + "：源证据id重复")
            source_ids.add(source["id"])
            identity = (source.get("path"), source.get("sha256"))
            if source["id"] in source_identity and source_identity[source["id"]] != identity:
                issues.append(relative + "：跨角色同一证据id指向不同文件，引用歧义")
            source_identity[source["id"]] = identity
            try:
                p = _safe(root, source.get("path"))
                if not p.is_file() or not p.stat().st_size:
                    issues.append(relative + "：来源文件缺失或空文件")
                elif source.get("sha256") != _sha(p):
                    issues.append(relative + "：来源文件SHA256不匹配")
            except ValueError as error:
                issues.append(relative + "：" + str(error))
            if source.get("reading_level") not in READING_LEVELS:
                issues.append(relative + "：摘要、全文或数据来源读取层级缺失")
            if source.get("reading_level") in {"metadata", "abstract", "full_text"} and not re.match(r"^https://", str(source.get("url", ""))):
                issues.append(relative + "：文献来源缺少公开HTTPS链接")
            if source.get("reading_level") == "r_aggregate" and (source.get("data_level") != "aggregate" or not str(source.get("path", "")).replace("\\", "/").startswith("结果/")):
                issues.append(relative + "：R可行性证据必须声明aggregate并来自结果目录")
        def refs(items, label):
            if not isinstance(items, list) or not items or any(item not in source_ids for item in items):
                issues.append(relative + "：" + label + "缺少有效证据id")
        if role == "frontier_literature":
            coverage = value.get("journal_coverage", [])
            if not isinstance(coverage, list) or any(not isinstance(row, dict) for row in coverage):
                issues.append(relative + "：期刊覆盖必须为对象列表")
                coverage = []
            covered_ids = [row.get("journal_id") for row in coverage]
            if len(covered_ids) != len(set(covered_ids)):
                issues.append(relative + "：期刊覆盖编号重复")
            missing = sorted(JOURNAL_IDS - set(covered_ids))
            extra = sorted(set(covered_ids) - JOURNAL_IDS, key=str)
            if missing or extra:
                issues.append(relative + f"：指定19刊覆盖不完整或含未知单刊，缺少{missing}，额外{extra}；AHA刊群不另计单刊")
            levels = {s.get("id"): s.get("reading_level") for s in sources if isinstance(s, dict)}
            for row in coverage:
                journal_id = row.get("journal_id")
                if row.get("status") not in {"SEARCHED", "NO_HITS", "UNAVAILABLE"}:
                    issues.append(relative + f"：期刊{journal_id}覆盖状态无效")
                elif row["status"] == "UNAVAILABLE":
                    issues.append(relative + f"：期刊{journal_id}来源不可用，覆盖保持PENDING")
                else:
                    refs(row.get("evidence_ids"), f"期刊{journal_id}已保存检索来源")
                    if isinstance(row.get("evidence_ids"), list) and any(levels.get(id) != "metadata" for id in row["evidence_ids"]):
                        issues.append(relative + f"：期刊{journal_id}检索覆盖须绑定metadata检索记录，摘要不能冒充检索凭据")
            concepts = value.get("concepts", [])
            if not isinstance(concepts, list) or not concepts:
                issues.append(relative + "：概念清单为空")
            else:
                for concept in concepts:
                    if not all(_text(concept.get(k)) for k in ("concept_id", "clinical_relevance", "known_answer", "remaining_gap")):
                        issues.append(relative + "：概念缺少临床问题、已知答案或缺口")
                    refs(concept.get("evidence_ids"), "概念")
        elif role == "research_architect":
            for key in ("clinical_problem", "gap", "validation_plan", "overlap_with_existing"):
                if not _text(value.get(key)):
                    issues.append(relative + "：研究架构缺少" + key)
            question = value.get("primary_question", {})
            if not isinstance(question, dict) or any(not _text(question.get(k)) for k in QUESTION_FIELDS):
                issues.append(relative + "：主要问题缺少人群/暴露/参照/结局/时间/目标量")
            elif question["objective_type"] not in {"association", "prediction", "heterogeneity", "mechanism_bridge"}:
                issues.append(relative + "：研究目标类型无效")
            studies = value.get("nearest_studies", [])
            if not isinstance(studies, list) or not studies:
                issues.append(relative + "：缺少最近似研究")
            else:
                for study in studies:
                    refs([study.get("source_id")], "最近似研究")
                    if not all(_text(study.get(k)) for k in ("existing_answer", "remaining_gap")):
                        issues.append(relative + "：最近似研究没有具体增量比较")
            routes = value.get("innovation_routes", [])
            if not isinstance(routes, list) or {r.get("route_id") for r in routes if isinstance(r, dict)} != ROUTES or len(routes) != 3:
                issues.append(relative + "：三条创新路线须分别评估且不能重复")
            elif any(r.get("decision") not in {"IN_SCOPE", "OUT_OF_SCOPE"} or not _text(r.get("rationale")) for r in routes) or not any(r.get("decision") == "IN_SCOPE" for r in routes):
                issues.append(relative + "：创新路线缺少采用/不采用理由或全部未采用")
            if not isinstance(value.get("alternative_hypotheses"), list) or not value["alternative_hypotheses"]:
                issues.append(relative + "：缺少可被反驳的替代假设")
        elif role == "data_opportunity":
            fields = value.get("fields", [])
            if not isinstance(fields, list) or not fields:
                issues.append(relative + "：字段映射为空")
            else:
                for field in fields:
                    if not all(_text(field.get(k)) for k in ("concept", "source_file", "column", "unit", "time_role")):
                        issues.append(relative + "：字段含义、单位或测量时点不全")
                    refs([field.get("metadata_evidence_id")], "字段含义")
            if not isinstance(value.get("unavailable_resources"), list) or not _text(value.get("precision_basis")):
                issues.append(relative + "：必须明示资源边界及估计精度依据")
            ids = value.get("r_feasibility_evidence")
            refs(ids, "R实测可行性")
            if isinstance(ids, list):
                levels = {s.get("id"):s.get("reading_level") for s in sources if isinstance(s, dict)}
                if any(levels.get(i) != "r_aggregate" for i in ids):
                    issues.append(relative + "：字段存在或文献数字不能代替R实测可行性")
        else:
            chains = value.get("chains", [])
            if not isinstance(chains, list) or not chains:
                issues.append(relative + "：机制链为空")
            else:
                for edge in chains:
                    if not all(_text(edge.get(k)) for k in ("edge_id", "from", "to", "expected_pattern", "alternatives")) or not isinstance(edge.get("cohort_measured"), bool) or not isinstance(edge.get("hypothesis_only"), bool):
                        issues.append(relative + "：机制逐箭头证据、可测节点、假设边界或替代解释不全")
                    refs(edge.get("evidence_ids"), "机制箭头")
                    if edge.get("cohort_measured") is False and edge.get("hypothesis_only") is not True:
                        issues.append(relative + "：未测机制只能作为文献支持的假设，不得写成队列机制证明")
            if not isinstance(value.get("discussion_plan"), list) or not value["discussion_plan"]:
                issues.append(relative + "：缺少机制与Discussion证据安排")
    return issues



def input_issues(project_root):
    try:
        return _input_issues(project_root)
    except (TypeError, AttributeError, KeyError):
        return ["设计交接JSON字段类型或嵌套结构错误，停止并修订，不能跳过。"]


def check_design(project_root):
    root = Path(project_root).resolve()
    issues = input_issues(root)
    if issues:
        raise ValueError("研究设计前置输入未就绪：" + "；".join(issues))
    path = root / DECISION
    if not path.is_file() or not path.resolve().is_relative_to(root):
        raise ValueError("缺少独立研究设计审查或审查路径越界。")
    review = _read(path)
    if review.get("verdict") != "PASS" or review.get("independence_confirmed") is not True or not _text(review.get("reviewer")) or not _text(review.get("reviewer_context_id")):
        raise ValueError("独立研究设计审查未通过或独立性证据缺失。")
    contexts = {_read(root / relative)["context_id"] for relative in INPUTS.values()}
    if review["reviewer_context_id"] in contexts:
        raise ValueError("作者不能使用同一上下文自审。")
    try:
        moment = datetime.fromisoformat(str(review.get("reviewed_at")).replace("Z", "+00:00"))
        if moment.tzinfo is None or moment > datetime.now(TZ) + timedelta(minutes=5):
            raise ValueError()
    except ValueError:
        raise ValueError("独立研究设计审查时间须有效、含时区且不在未来。") from None
    if review.get("input_sha256") != source_manifest(root):
        raise ValueError("设计或源证据版本改变，旧PASS失效。")
    source_ids = {s["id"] for relative in INPUTS.values() for s in _read(root / relative)["sources"]}
    dimensions = review.get("dimensions", {})
    if not isinstance(dimensions, dict):
        raise ValueError("设计审查dimensions结构无效。")
    for key in DIMENSIONS:
        dimension = dimensions.get(key, {})
        if not isinstance(dimension, dict):
            raise ValueError("设计审查维度结构无效：" + key)
        evidence = dimension.get("evidence", [])
        if dimension.get("status") != "PASS" or not isinstance(evidence, list) or not evidence or any(not isinstance(e, dict) or e.get("source_id") not in source_ids or not _text(e.get("location")) or not _text(e.get("reason")) for e in evidence):
            raise ValueError("设计审查维度没有可定位通过依据：" + key)
    return dict(verdict="PASS", reviewer=review["reviewer"], reviewer_context_id=review["reviewer_context_id"], decision_file=str(path), input_sha256=review["input_sha256"], note="仅验证交接与证据结构；科学判断及真实上下文隔离须由harness执行并提供证据。")


def prepare(root, project_root, output_dir):
    project, output = Path(project_root), Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    packet = output / "研究设计前置审查输入.json"
    if packet.exists():
        raise FileExistsError("已有审查输入，不覆盖；请使用新输出目录。")
    problems = input_issues(project)
    value = dict(verdict="PENDING", reviewer="", reviewer_context_id="", reviewed_at="", independence_confirmed=False, input_sha256=source_manifest(project), input_issues=problems, dimensions={key:dict(status="PENDING", evidence=[]) for key in DIMENSIONS}, scientific_analysis_executed=False, prepared_at=datetime.now(TZ).isoformat(timespec="seconds"))
    packet.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf-8")
    decision = project / DECISION
    decision.parent.mkdir(parents=True,exist_ok=True)
    if not decision.exists():
        decision.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf-8")
    return dict(verdict="PENDING", review_input=str(packet), decision_file=str(decision), input_issues=problems, scientific_analysis_executed=False)
