"""图表内容规划和版本关卡；不使用Python生成科研图像。"""
from __future__ import annotations
import hashlib
import json
import re
import struct
from datetime import datetime, timezone, timedelta
from pathlib import Path

TZ = timezone(timedelta(hours=8))
REQUIRED = ("id", "kind", "placement", "question", "claim", "sources", "placement_reason",
            "panels", "legend_statistics", "export_contract", "redundancy_reason")


def plan_path(project, phase):
    if phase not in {"pre", "post"}:
        raise ValueError("phase必须为pre或post。")
    return Path(project) / ("方案/图表计划.json" if phase == "pre" else "复核/图表计划_post.json")


def manifest(project, phase="post"):
    project = Path(project).resolve()
    paths = []
    if phase == "post" and (project / "方案/图表计划.json").is_file():
        paths.append(project / "方案/图表计划.json")
    plan = plan_path(project, phase)
    if plan.exists():
        paths.append(plan)
        value = json.loads(plan.read_text(encoding="utf-8-sig"))
        for item in value.get("items", []):
            for source in item.get("sources", []) + (item.get("outputs", []) if phase == "post" else []):
                p = (project / source).resolve()
                if not p.is_relative_to(project.resolve()):
                    raise ValueError("源文件超出研究项目。")
                if p.is_file():
                    paths.append(p)
        if phase == "post":
            for source in value.get("manuscripts", []):
                p = (project / source).resolve()
                if not p.is_relative_to(project):
                    raise ValueError("稿件超出研究项目。")
                if p.is_file():
                    paths.append(p)
    return {p.relative_to(project).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(set(paths))}


def issues(project, phase="post"):
    if phase not in {"pre", "post"}:
        raise ValueError("phase必须为pre或post。")
    project = Path(project).resolve()
    plan = plan_path(project, phase)
    if not plan.is_file():
        return ["缺少实际图表计划：" + plan.relative_to(project).as_posix()]
    value = json.loads(plan.read_text(encoding="utf-8-sig"))
    result = []
    if phase == "post":
        pre = project / "方案/图表计划.json"
        if not pre.is_file() or value.get("pre_plan_sha256") != hashlib.sha256(pre.read_bytes()).hexdigest():
            result.append("后审计划未绑定真实冻结前审计划的pre_plan_sha256。")
    if value.get("backend") != "R":
        result.append("科研图后端必须为R。")
    items = value.get("items", [])
    if not items:
        result.append("图表计划为空。")
    ids = []
    outputs = []
    for item in items:
        ids.append(item.get("id"))
        if any(not item.get(key) for key in REQUIRED):
            result.append(f"{item.get('id')}: 缺少问题、内容、来源或正文/补充依据。")
        if item.get("placement") not in {"main", "supplement"} or item.get("kind") not in {"figure", "table"}:
            result.append(f"{item.get('id')}: 图表类型或正文/补充位置不合法。")
        if item.get("kind") == "table" and item.get("table_style") != "three_line":
            result.append(f"{item.get('id')}: 必须三线表。")
        for source in item.get("sources", []):
            path = (project / source).resolve()
            if not path.is_relative_to(project.resolve()) or not path.is_file():
                result.append(f"{item.get('id')}: 源文件缺失或越界：{source}")
        if phase == "post":
            if not item.get("result_sources") or not set(item["result_sources"]).issubset(item.get("sources", [])):
                result.append(f"{item.get('id')}: 必须绑定实际R结果result_sources，方案不能代替结果。")
            if not item.get("outputs"):
                result.append(f"{item.get('id')}: 缺少实际输出。")
            for output in item.get("outputs", []):
                path = (project / output).resolve()
                outputs.append(path)
                if not path.is_relative_to(project) or not path.is_file():
                    result.append(f"{item.get('id')}: 输出缺失或越界：{output}")
                if item.get("kind") == "figure":
                    if path.suffix.lower() not in {".tif", ".tiff"}:
                        result.append(f"{item.get('id')}: 必须输出TIFF。")
                    if re.sub(r"[^a-z0-9]", "", path.stem.lower()) != re.sub(r"[^a-z0-9]", "", str(item.get("id", "")).lower()):
                        result.append(f"{item.get('id')}: TIFF编号与计划不一致。")
                    if path.is_file() and path.is_relative_to(project):
                        raw = path.read_bytes()
                        try:
                            order = {b'II': '<', b'MM': '>'}[raw[:2]]
                            if struct.unpack_from(order + 'H', raw, 2)[0] != 42:
                                raise ValueError('只支持经典TIFF的非可视元数据核查')
                            offset = struct.unpack_from(order + 'I', raw, 4)[0]
                            count = struct.unpack_from(order + 'H', raw, offset)[0]
                            tags = [struct.unpack_from(order+'HHII', raw, offset+2+12*i)[0] for i in range(count)]
                            if not {256, 257}.issubset(tags):
                                raise ValueError('缺少宽高标签')
                        except (KeyError, struct.error, ValueError):
                            result.append(f"{item.get('id')}: TIFF结构无法确认，须由R重新导出或独立核查。")
                elif path.suffix.lower() != ".docx":
                    result.append(f"{item.get('id')}: 表须绑定所在DOCX。")
    if len(set(ids)) != len(ids):
        result.append("图表编号重复。")
    if phase == "post":
        if not value.get("manuscripts"):
            result.append("必须绑定最终稿件列表manuscripts。")
        for source in value.get("manuscripts", []):
            path = (project / source).resolve()
            if not path.is_relative_to(project) or not path.is_file():
                result.append(f"最终稿件缺失或越界：{source}")
            elif path.suffix.lower() == '.docx':
                from docx import Document
                planned_tables = sum(source in item.get('outputs', []) for item in items if item.get('kind') == 'table')
                if planned_tables != len(Document(path).tables):
                    result.append(f"{source}: 实际表数量与计划绑定数量不同。")
        for folder in {p.parent for p in outputs if p.suffix.lower() in {".tif", ".tiff"} and p.parent.is_dir()}:
            for path in folder.iterdir():
                if path.suffix.lower() in {".tif", ".tiff"} and path not in outputs:
                    result.append(f"存在未规划TIFF：{path.name}")
    return result


def prepare(root: Path, project_root: Path, output_dir: Path, phase="post") -> dict:
    project_root, output_dir = Path(project_root), Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    problems = issues(project_root, phase)
    result = dict(verdict="PENDING", phase=phase, reviewer="", reviewed_at="", evidence=[],
                  input_sha256=manifest(project_root, phase), input_issues=problems,
                  prepared_at=datetime.now(TZ).isoformat(timespec="seconds"),
                  backend="R", skill="nature-figure", required_fields=list(REQUIRED),
                  rules="先规划证据和主辅位置，再作图；不挑图制造关联，所有表均为三线表。")
    path = output_dir / f"图表规划审查输入_{phase}.json"
    if path.exists():
        raise FileExistsError("图表审查输入已存在，不覆盖。")
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    decision = project_root / f"复核/独立图表规划审查_{phase}.json"
    decision.parent.mkdir(parents=True, exist_ok=True)
    if not decision.exists():
        decision.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return dict(verdict="PENDING", phase=phase, review_input=str(path), decision_file=str(decision),
                input_issues=result["input_issues"], scientific_plotting_executed=False)


def check_plan(project_root: Path, phase="post") -> dict:
    project = Path(project_root)
    problems = issues(project, phase)
    if problems:
        raise ValueError("图表规划未就绪：" + "；".join(problems))
    path = project / f"复核/独立图表规划审查_{phase}.json"
    if not path.exists():
        raise ValueError("缺少独立图表规划审查。")
    review = json.loads(path.read_text(encoding="utf-8-sig"))
    if review.get("phase") != phase or review.get("verdict") != "PASS" or not all(review.get(k) for k in ("reviewer", "reviewed_at", "evidence")):
        raise ValueError("独立图表规划审查尚未通过或缺证据。")
    if review.get("input_sha256") != manifest(project, phase):
        raise ValueError("图表计划或源文件版本改变，旧PASS失效。")
    content_keys = ('main_vs_supplement', 'panel_claims', 'source_consistency', 'numbering',
                    'legend_statistics', 'final_size_visual', 'tables_three_line')
    if phase == 'post':
        check_plan(project, 'pre')
    if phase == 'post' and not all(review.get('content_review', {}).get(k) for k in content_keys):
        raise ValueError("最终图表内容、主辅分配、图例、视觉或三线表的独立审查记录不完整。")
    return dict(verdict="PASS", phase=phase, reviewer=review["reviewer"])
