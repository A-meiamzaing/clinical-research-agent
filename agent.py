"""Python 控制层。科研数据只交给明确的 R 脚本处理。"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TZ = timezone(timedelta(hours=8), "Asia/Shanghai")
QUALITY_ITEMS = ["临床问题与新增信息", "数据与时间轴", "预设分析", "统计有效性", "稳健性",
                 "可复现性", "论断与数字", "引用", "双语与图表", "DOCX", "TIFF", "期刊", "信息完整"]
DOCS = ["cover_letter.docx", "manuscript.docx", "中文稿.docx",
        "supplementary_material.docx", "拟投期刊推荐.docx"]
_R_PERMIT = ContextVar("approved_r_execution", default=None)


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def project_root(code: str) -> Path:
    from agent.core.paths import project_path
    return project_path(ROOT, code)


def review_task(code, stage, prepare):
    from agent.core.workspace import stage_task
    return stage_task(project_root(code), stage, prepare)


class TaskLock:
    def __enter__(self):
        self.path = ROOT / "状态/任务锁.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self.path.open("x", encoding="utf-8") as stream:
                json.dump(dict(pid=os.getpid(), started_at=datetime.now(TZ).isoformat()), stream)
        except FileExistsError:
            raise RuntimeError("已有任务锁；先核实是否仍在运行，不并发改写同一状态。") from None
        return self

    def __exit__(self, *_):
        self.path.unlink(missing_ok=True)


def require_research_mode(action: str = "科研执行") -> None:
    config = read_json(ROOT / "配置/项目配置.json")
    if config.get("active_work_mode") != "research" or config.get("scientific_execution_enabled") is not True:
        raise ValueError(f"当前为系统优化阶段，禁止{action}；仅在用户明确恢复研究流程后切换工作模式。")


def run_r(script: Path) -> None:
    require_research_mode("运行科研R")
    script = Path(script).resolve()
    permit = _R_PERMIT.get()
    qc_scripts = {(ROOT / "R" / n).resolve() for n in
                  ("00_环境检查.R", "01_数据目录.R", "02_主键检查.R",
                   "03_可行性计数.R", "04_定义对比.R", "05_多自身免疫计数.R")}
    if script not in qc_scripts:
        if not permit or script != permit["script"] or hashlib.sha256(script.read_bytes()).hexdigest() != permit["sha256"]:
            raise ValueError("研究R只能经analyze取得本次执行与脚本版本记录；更名脚本不能绕过。")
    if permit:
        for relative, expected in permit.get("frozen_inputs", {}).items():
            path = (permit["study"] / relative).resolve()
            if (not path.is_relative_to(permit["study"].resolve()) or not path.is_file()
                    or hashlib.sha256(path.read_bytes()).hexdigest() != expected):
                raise ValueError("本次执行准备后输入改变，须重新确认版本。")
    config = read_json(ROOT / "配置/项目配置.json")
    if permit and (permit['study'] / '方案/R执行计划.json').is_file():
        from agent.analysis.r_execution import execute_plan
        from agent.core.lite import record_progress
        execute_plan(permit['study'], config, permit['run_dir'], fresh=permit.get('fresh', False),
                     progress=lambda block, status, directory: record_progress(
                         ROOT, permit['study'], 'run', status, block=block,
                         console=str(directory / 'console.txt'), run_dir=str(permit['run_dir'])))
        return
    environment = os.environ.copy()
    environment.update(LC_ALL="English_United States.utf8", LC_CTYPE="English_United States.utf8")
    from agent.core.lite import enabled as lite_enabled, record_progress
    live_console = bool(permit and lite_enabled(ROOT))
    if live_console:
        from types import SimpleNamespace
        console = permit["run_dir"] / "控制台.txt"
        with console.open("w", encoding="utf-8") as stream:
            process = subprocess.Popen([config["rscript"], "--vanilla", str(script)],
                cwd=permit["study"], env=environment, stdout=stream, stderr=subprocess.STDOUT)
            record_progress(ROOT, permit["study"], "run", "RUNNING", pid=process.pid,
                            console=str(console), run_dir=str(permit["run_dir"]))
            result = SimpleNamespace(returncode=process.wait())
        record_progress(ROOT, permit["study"], "run", "R_FINISHED" if result.returncode == 0 else "R_FAILED",
                        exit_code=result.returncode, console=str(console))
    else:
        result = subprocess.run([config["rscript"], "--vanilla", str(script)],
                                cwd=permit["study"] if permit else ROOT, env=environment, check=False,
                                capture_output=True, text=True, encoding="utf-8")
    if permit:
        run_dir = permit["run_dir"]
        if not live_console:
            (run_dir / "控制台.txt").write_text((result.stdout or "") + "\n" + (result.stderr or ""), encoding="utf-8")
        outputs = {p.relative_to(permit["study"]).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in (permit["study"] / "结果").rglob("*") if p.is_file() and p.suffix.lower() in {".csv", ".json"}}
        write_json(run_dir / "执行结果.json", dict(exit_code=result.returncode, finished_at=datetime.now(TZ).isoformat(),
                   r_script_sha256=permit["sha256"], output_sha256=outputs, scientific_acceptance=False))
    if result.returncode:
        raise RuntimeError(f"R 脚本失败：{script.name}，退出码 {result.returncode}；停止后续步骤。")


def analyze_project(code: str, *, fresh=False) -> dict:
    """正式R模型的前置关卡与不可覆写的首次执行凭据。"""
    require_research_mode("启动正式模型")
    from agent.core.lite import enabled, prepare_execution
    if enabled(ROOT):
        path = project_root(code)
        permit = prepare_execution(ROOT, path)
        permit['fresh'] = fresh
        token = _R_PERMIT.set(permit)
        try:
            run_r(permit["script"])
        finally:
            _R_PERMIT.reset(token)
        if hashlib.sha256(permit["script"].read_bytes()).hexdigest() != permit["sha256"]:
            raise ValueError("运行期间代码改变，结果暂不能用于成稿。")
        return dict(project_id=code, status="结果已运行，等待一次集中结果审阅",
                    run_dir=str(permit["run_dir"]), counts_as_completed_paper=False)
    from agent.research.research_design import check_design
    from agent.review.methodology_review import check_review
    from agent.visualization.figure_plan import check_plan
    from agent.review.result_value import policy_issues
    path = project_root(code)
    design_check = check_design(path)
    from agent.research.topic_gate import check_topic
    topic_check = check_topic(path)
    method_check = check_review(path, "pre")
    figure_check = check_plan(path, phase="pre")
    problems = policy_issues(path, before_analysis=True)
    if problems:
        raise ValueError("结果价值标准尚未在分析前就绪：" + "；".join(problems))
    script = path / "代码/analysis.R"
    if not script.is_file():
        raise ValueError("缺少实际研究R脚本，不能登记正式分析开始。")
    from agent.review.r_review_gate import check_code_review
    code_check = check_code_review(ROOT, path, phase="pre")
    policy = path / "方案/结果价值门槛.json"
    receipt = path / "复核/首次分析执行记录.json"
    script_hash = hashlib.sha256(script.read_bytes()).hexdigest()
    if not receipt.exists() and ((path / "结果/主要结果汇总.csv").exists() or (path / "交付/manuscript.docx").exists()):
        raise ValueError("已有未登记的分析结果或稿件，不能补写首次前审；须保留探索历史另立真实执行版本。")
    if not receipt.exists():
        value = dict(analysis_started_at=datetime.now(TZ).isoformat(),
                     policy_sha256=hashlib.sha256(policy.read_bytes()).hexdigest(),
                     r_script_sha256=script_hash, methodology_pre_check=method_check,
                     figure_pre_check=figure_check, research_design_check=design_check,
                     r_code_pre_check=code_check,
                     topic_check=topic_check,
                     note="登记首次正式调用R之前的版本；不是R执行成功或研究结果通过的证明。")
        receipt.parent.mkdir(parents=True, exist_ok=True)
        with receipt.open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
    run_dir = path / "内部运行/执行" / datetime.now(TZ).strftime("%Y%m%d_%H%M%S_%f")
    run_dir.mkdir(parents=True, exist_ok=False)
    reviews = {p.relative_to(path).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
               for p in (path / "复核").glob("*.json") if p.is_file()}
    frozen_inputs = dict(reviews)
    frozen_inputs.update({p.relative_to(path).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                         for p in (path / "方案").rglob("*") if p.is_file()})
    write_json(run_dir / "执行前授权.json", dict(authorized_at=datetime.now(TZ).isoformat(),
               r_script_sha256=script_hash, review_sha256=reviews, frozen_inputs=frozen_inputs,
               first_receipt_sha256=hashlib.sha256(receipt.read_bytes()).hexdigest()))
    token = _R_PERMIT.set(dict(script=script.resolve(), sha256=script_hash, run_dir=run_dir, study=path, frozen_inputs=frozen_inputs))
    try:
        run_r(script)
    finally:
        _R_PERMIT.reset(token)
    if hashlib.sha256(script.read_bytes()).hexdigest() != script_hash:
        raise RuntimeError("运行期间研究R代码改变，不能把当前代码视为该次结果的复现依据。")
    return dict(project_id=code, status="R分析执行结束，尚需分析后方法学、结果价值及质量复核",
                first_analysis_receipt=str(receipt), counts_as_completed_paper=False)


def fingerprints() -> list[dict]:
    config = read_json(ROOT / "配置/项目配置.json")
    result = []
    for name in config["input_files"]:
        path = Path(config["data_root"]) / name
        info = path.stat()
        result.append(dict(name=name, bytes=info.st_size, mtime_ns=info.st_mtime_ns))
    return result


def check_data() -> dict:
    before = fingerprints()
    for script in ["00_环境检查.R", "01_数据目录.R", "02_主键检查.R",
                   "03_可行性计数.R", "04_定义对比.R", "05_多自身免疫计数.R"]:
        run_r(ROOT / "R" / script)
    if before != fingerprints():
        raise RuntimeError("核查过程中原始文件发生变化，不能登记为通过。")
    counts = ROOT / "资料/可行性计数.csv"
    definition = ROOT / "资料/定义对比计数.csv"
    poly = ROOT / "资料/多自身免疫计数.csv"
    result = dict(checked_at=datetime.now(TZ).isoformat(), fingerprint=before,
                  checks="环境、表头、主键唯一性与连接覆盖；如已配置则含只读可行性/定义对比/多自身免疫计数",
                  feasibility_counts=str(counts) if counts.is_file() else None,
                  definition_counts=str(definition) if definition.is_file() else None,
                  polyautoimmunity_counts=str(poly) if poly.is_file() else None,
                  scientific_validity_complete=False)
    write_json(ROOT / "资料/数据核查凭据.json", result)
    return result


def init_project(code: str) -> dict:
    require_research_mode("新建具体研究")
    rows = [row for row in read_csv(ROOT / "配置/项目队列.csv") if row["project_id"] == code]
    if len(rows) != 1:
        raise ValueError("项目必须已唯一列入队列。")
    path = project_root(code)
    if path.exists():
        return dict(project_id=code, status="既有项目，保留内容，从当前进度继续", directory=str(path))
    from agent.core.paths import make_output, register_project
    path = make_output(ROOT, rows[0]["title"])
    register_project(ROOT, code, path)
    for folder in ["方案", "代码", "结果", "文献", "内部数据", "交付/figures", "交付/code", "复核"]:
        (path / folder).mkdir(parents=True, exist_ok=False)
    from agent.core.lite import enabled
    if enabled(ROOT):
        shutil.copy2(ROOT / "模板/轻量版/analysis_分块框架.R", path / "代码/analysis.R")
        for source, target in [('R执行计划_框架.json', 'R执行计划.json'),
                               ('R输入合同_框架.json', 'R输入合同.json'),
                               ('证据布局_框架.json', '证据布局.json'),
                               ('同行对照_框架.json', '同行对照.json'),
                               ('证据充分性_框架.json', '证据充分性.json'),
                               ('选题过程_框架.json', '选题过程.json'),
                               ('科学论证_框架.json', '科学论证.json'),
                               ('结果解释_框架.json', '结果解释.json')]:
            shutil.copy2(ROOT / '模板/轻量版' / source, path / '方案' / target)
        write_json(path / "方案/研究简表.json", dict(title=rows[0]["title"],
                   exposure="", outcome="", time_zero="", eligibility="", main_model="",
                   producer_context_ids=[], execution_policy_version=2, writing_policy_version=2, writing_matrix_version=1,
                   research_quality_version=1, topic_context_version=1, review_policy_version=2,
                   scientific_reasoning_version=1, assembly_policy_version=1, reproduction_policy_version=2,
                   manuscript_review_version=1,journal_fit_version=1,delivery_flow_version=1))
        shutil.copy2(ROOT / '模板/轻量版/装配清单_框架.json',path / '交付/装配清单.json')
        shutil.copy2(ROOT / '模板/轻量版/文稿事实_框架.json',path / '方案/文稿事实.json')
        return dict(project_id=code, status="已建立轻量研究目录；填写代码与研究简表即可运行",
                    directory=str(path), counts_as_completed_paper=False)
    shutil.copy2(ROOT / "模板/MVX_研究改写底稿.R", path / "代码/analysis.R")
    shutil.copy2(ROOT / "模板/输入条件_研究专用.md", path / "方案/输入条件.md")
    shutil.copy2(ROOT / "模板/结果价值门槛_研究专用.json", path / "方案/结果价值门槛.json")
    shutil.copy2(ROOT / "模板/图表计划_研究专用.json", path / "方案/图表计划.json")
    shutil.copy2(ROOT / "模板/R代码改写映射_研究专用.json", path / "方案/R代码改写映射.json")
    shutil.copy2(ROOT / "模板/R输入文件映射_研究专用.json", path / "方案/R输入文件映射.json")
    shutil.copy2(ROOT / "模板/R输入版本_研究专用.json", path / "方案/R输入版本.json")
    from agent.research.research_design import INPUTS
    for name, dest in (("选题论证_研究专用.json", "方案/选题论证.json"),
                       ("结果数字账本_研究专用.json", "结果/结果数字账本.json"),
                       ("图表执行证据_研究专用.json", "复核/图表执行证据.json")):
        shutil.copy2(ROOT / "模板" / name, path / dest)
    for relative in INPUTS.values():
        name = Path(relative).name
        shutil.copy2(ROOT / "模板" / ("研究设计_" + name), path / relative)
    (path / "方案/研究方案.md").write_text(f"# {rows[0]['title']}\n\n候选，未冻结方案。\n", encoding="utf-8")
    write_csv(path / "复核/验收表.csv", ["item", "status", "evidence", "reviewed_by"],
              [dict(item=item, status="PENDING", evidence="", reviewed_by="") for item in QUALITY_ITEMS])
    return dict(project_id=code, status="候选项目已建立，不计入完成量", directory=str(path))


def docx_text(path: Path) -> str:
    from lxml import etree
    with zipfile.ZipFile(path) as archive:
        parts = [p for p in archive.namelist() if p.startswith("word/") and p.endswith(".xml")
                 and (p == "word/document.xml" or re.search(r"(?:header|footer)[0-9]*\.xml$", p))]
        return "\n".join("".join(etree.fromstring(archive.read(p)).itertext()) for p in parts)


def validate_delivery(code: str) -> dict:
    from PIL import Image
    path = project_root(code)
    delivery = path / "交付"
    from agent.core.lite import enabled
    if enabled(ROOT):
        from agent.core.lite import validate_delivery as lite_validate
        return dict(project_id=code, **lite_validate(ROOT, path))
    required = DOCS + ["code/analysis.R"]
    missing = [name for name in required if not (delivery / name).is_file()]
    if missing:
        raise ValueError("交付不完整：" + "、".join(missing))
    from agent.analysis.result_invariants import issues as result_issues
    invalid_results = result_issues(path)
    if invalid_results:
        raise ValueError("聚合结果数值异常：" + "；".join(invalid_results))
    from agent.research.research_design import check_design
    design_check = check_design(path)
    from agent.review.reference_audit import check_references
    from agent.visualization.figure_plan import check_plan
    from agent.writing.table_styles import audit_three_line
    from agent.review.result_value import check_result_value
    reference_check = check_references(ROOT, path)
    figure_check = check_plan(path)
    value_check = check_result_value(path)
    for document in DOCS:
        table_issues = audit_three_line(delivery / document)
        if table_issues:
            raise ValueError(f"{document} 的三线表检查未通过：{table_issues}")
    for name in DOCS:
        text = docx_text(delivery / name)
        if not text.strip() or re.search(r"待填写|待核实|TBD|PLACEHOLDER|\[INSERT", text, re.I):
            raise ValueError(f"{name} 有占位内容或为空。")
    from agent.review.r_review_gate import check_code_review
    code_check = check_code_review(ROOT, path, phase="post")
    if not (path / "代码/analysis.R").is_file() or (delivery / "code/analysis.R").read_bytes() != (path / "代码/analysis.R").read_bytes():
        raise ValueError("交付R脚本与实际分析及独立审阅的版本不一致。")
    source = (delivery / "code/analysis.R").read_text(encoding="utf-8-sig")
    if not re.search(r"na\.action\s*=\s*['\"]na\.fail['\"]|na\.action\s*=\s*na\.fail", source):
        raise ValueError("研究 R 脚本未明确禁止模型默认删行，需要人工核查。")
    figures = [dict(row, placement="main") for row in read_csv(path / "复核/正文图片清单.csv")]
    if not figures:
        raise ValueError("正文图清单为空。")
    supplements = path / "复核/补充图片清单.csv"
    if supplements.is_file():
        figures += [dict(row, placement="supplement") for row in read_csv(supplements)]
    declared = set()
    for row in figures:
        name = row["file"]
        pattern = r"figures/Figure_[0-9]+\.tiff" if row["placement"] == "main" else r"figures/Figure_S[0-9]+\.tiff"
        if not re.fullmatch(pattern, name) or name in declared:
            raise ValueError("图片路径或编号重复/不合法。")
        declared.add(name)
        with Image.open(delivery / name) as image:
            if image.format != "TIFF":
                raise ValueError(f"{name} 实际不是 TIFF。")
            expected_dpi = float(row["dpi"])
            actual_dpi = image.info.get("dpi", (0, 0))
            if any(abs(float(d) - expected_dpi) > 1 for d in actual_dpi):
                raise ValueError(f"{name} 实际 DPI 与清单不符。")
            for pixels, mm in zip(image.size, [float(row["width_mm"]), float(row["height_mm"])]):
                if abs(pixels / expected_dpi * 25.4 - mm) > 0.5:
                    raise ValueError(f"{name} 实际尺寸与清单不符。")
        if not row["source_result"].strip():
            raise ValueError(f"{name} 未标明来源结果。")
    actual = {p.relative_to(delivery).as_posix() for p in (delivery / "figures").glob("*.tiff")}
    if actual != declared:
        raise ValueError("实际 TIFF 文件与正文图清单不一一对应。")
    review = read_csv(path / "复核/验收表.csv")
    if len(review) != len(QUALITY_ITEMS) or {r["item"] for r in review} != set(QUALITY_ITEMS):
        raise ValueError("质量验收项不完整或重复。")
    pending = [r["item"] for r in review if r["status"] != "PASS"
               or not r["evidence"].strip() or not r["reviewed_by"].strip()]
    if pending:
        raise ValueError("质量验收尚未通过：" + "、".join(pending))
    from agent.review.review_gate import check_independent_reviews
    from agent.review.methodology_review import check_review
    check_review(path, "post")
    independent_reviews = check_independent_reviews(path)
    from agent.delivery.production import check_writing
    from agent.visualization.figure_evidence import check_figure_evidence
    check_writing(path)
    check_figure_evidence(path)
    return dict(project_id=code, file_check_pass=True,
                research_design=design_check, r_code_review=code_check,
                references=reference_check, figure_plan=figure_check, result_value=value_check,
                independent_reviews=independent_reviews,
                note="当前版本的独立质量及语言审查、文件检查已记录通过；审查依据须真实有效。",
                files=required + sorted(declared))


def package_delivery(code: str) -> dict:
    checked = validate_delivery(code)
    path = project_root(code)
    config_path = ROOT / "配置/项目配置.json"
    config = read_json(config_path) if config_path.exists() else {}
    public_root = Path(config.get("public_output_root", ROOT / "成果"))
    folder_name = path.name if re.match(r"^\d{8}_\d{6}_", path.name) else datetime.now(TZ).strftime("%Y%m%d_%H%M%S_") + code
    public = public_root / "优质选题" / folder_name
    from agent.delivery.revisions import active, capture
    revision = active(path)
    if revision:
        public = public.with_name(public.name + '_' + revision['revision_id'])
    public.mkdir(parents=True, exist_ok=True)
    output = public / f"{code}_交付包.zip"
    if output.exists():
        raise FileExistsError("交付包已存在，请显式更新版本号，不覆盖。")
    manifest = {name: hashlib.sha256((path / '交付' / name).read_bytes()).hexdigest() for name in checked['files']}
    staging = output.with_suffix('.zip.pending')
    if staging.exists():
        raise FileExistsError('已有未完成包，先核查上次失败，不覆盖。')
    source_label = 'release_' + datetime.now(TZ).strftime('%Y%m%d_%H%M%S_%f')
    source_record = capture(path, source_label, '统一交付时保留可改稿源文件')
    # 严格白名单打包：排除密钥、内部个体记录、原始 CSV 和模板参考研究。
    with zipfile.ZipFile(staging, "x", zipfile.ZIP_DEFLATED) as archive:
        for name in checked["files"]:
            archive.write(path / "交付" / name, arcname=f"{code}/{name}")
    with zipfile.ZipFile(staging) as archive:
        for name,expected in manifest.items():
            if (hashlib.sha256(archive.read(f'{code}/{name}')).hexdigest()!=expected
                    or hashlib.sha256((path/'交付'/name).read_bytes()).hexdigest()!=expected):
                raise ValueError('打包期间文件改变，保留pending包，不发布。')
    staging.rename(output)
    receipt=dict(project_id=code,package=str(output),package_sha256=hashlib.sha256(output.read_bytes()).hexdigest(),
                 files=manifest,validated=True,published_at=datetime.now(TZ).isoformat(),
                 revision_id=revision['revision_id'] if revision else '',
                 source_record=str(source_record),source_record_sha256=hashlib.sha256(source_record.read_bytes()).hexdigest())
    write_json(ROOT/'状态/交付发布记录'/(code+'_'+output.parent.name+'.json'),receipt)
    return dict(package=str(output), file_check_pass=True,registered=True)


def status() -> dict:
    state = read_json(ROOT / "状态/当前状态.json")
    proof_path = ROOT / "资料/数据核查凭据.json"
    state["language_split"] = "Python 管理 agent；R 整理分析科研数据，基于 MVX 改写"
    state["input_changed_since_check"] = (not proof_path.exists() or
        read_json(proof_path)["fingerprint"] != fingerprints())
    state["candidate_projects"] = read_csv(ROOT / "配置/项目队列.csv")
    state["independent_agents"] = read_json(ROOT / "配置/独立Agent配置.json") if (ROOT / "配置/独立Agent配置.json").exists() else {}
    config = read_json(ROOT / "配置/项目配置.json")
    state["active_work_mode"] = config.get("active_work_mode")
    state["scientific_execution_enabled"] = config.get("scientific_execution_enabled", False)
    state["collaboration_registry"] = config.get("collaboration_registry")
    live = ROOT / "状态/轻量运行状态.json"
    state["live_project_progress"] = read_json(live) if live.exists() else {}
    return state


def main() -> int:
    os.environ['PYTHONIOENCODING']='utf-8'
    os.environ['PYTHONUTF8']='1'
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,'reconfigure'): stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description="UKB 科研 Agent Python 控制层")
    parser.add_argument("command", choices=["review-results", "review-delivery", "template-frameworks", "status", "check-data", "pubmed", "retain-template",
                                            "templates", "render-templates", "init", "validate", "package",
                                            "radar", "opportunities", "quality-review", "language-review",
                                            "methods-pre", "methods-post", "analyze",
                                            "references", "figure-plan", "result-review", "result-evidence",
                                            "methods-results", "design-review", "system-contracts",
                                            "harness-export", "harness-check", "harness-score",
                                            "r-code-review", "r-code-check", "topic-review", "topic-check",
                                            "result-ledger", "writing-ready", "figure-evidence", "execution-check",
                                            "peer-check", "sufficiency-check", "writing-plan-check", "writing-matrix", "writing-matrix-build",
                                            "topic-context", "topic-context-bind", "topic-context-check", "review-response", "review-response-check",
                                            "science-plan-check", "interpretation-check", "assembly-check", "build-delivery", "publication-check",
                                            "revision-start", "revision-check", "revision-restore",
                                            "daily-literature", "knowledge-publish", "knowledge-search",
                                            "literature-plan", "literature-collect", "literature-build", "writing-template",
                                            "journal-collect", "journal-profile", "journal-recommend", "journal-fit-check",
                                            "build-manuscript", "manuscript-freeze", "build-companions", "visual-review-batch", "visual-review-merge",
                                            "execute-task", "review-run"])
    parser.add_argument("project", nargs="?")
    parser.add_argument("--phase", choices=["pre", "post"], default="post",
                        help="figure-plan的审查阶段；默认分析后复审，pre为分析前内容规划")
    parser.add_argument("--packet", help="独立任务JSON路径")
    parser.add_argument("--response", help="实际外部模型响应JSON路径；缺省保持NOT_RUN")
    parser.add_argument("--bundle", help="已导出的harness验证包目录")
    parser.add_argument("--responses", help="外部harness保存的响应目录")
    parser.add_argument("--output", help="明确的本地输出目录；缺省按北京时间和项目名称生成")
    parser.add_argument('--fresh', action='store_true', help='分块analyze禁用缓存，实际执行所有块以供干净复跑')
    parser.add_argument('--version', help='稿件版本名，如v2或reviewer1')
    parser.add_argument('--reason', help='简要说明修订原因')
    parser.add_argument('--scope', choices=['editorial','analysis'], default='editorial', help='改稿范围，默认文字/图表')
    parser.add_argument('--review-phase', choices=['results', 'delivery'], default='results',
                        help='意见回应所属集中审阅，默认results')
    args = parser.parse_args()
    if args.command == "status":
        result = status()
    elif args.command == "system-contracts":
        from agent.core.workflow import validate_contracts
        result = validate_contracts(ROOT)
    else:
        with TaskLock():
            if args.output:
                public = Path(read_json(ROOT / "配置/项目配置.json").get("public_output_root", ROOT / "成果")).resolve()
                if Path(args.output).resolve().is_relative_to(public):
                    raise ValueError("阶段任务不能写入成果目录；仅最终验收后的白名单包可发布。")
            from agent.core.lite import enabled as lite_enabled
            old_reviews = {"topic-review", "topic-check", "r-code-review", "r-code-check", "design-review",
                           "methods-pre", "methods-results", "methods-post", "figure-plan", "result-review",
                           "result-evidence", "quality-review", "language-review", "references", "figure-evidence"}
            if lite_enabled(ROOT) and args.command in old_reviews:
                result = dict(status="MOVED_TO_CONSOLIDATED_REVIEW", manual_pre_review_required=False,
                              use="review-results（结果后）或review-delivery（交付前）",
                              note="旧分项审阅不再自动派发，不影响先运行代码。")
            elif args.command in {'revision-start', 'revision-check', 'revision-restore'}:
                if not args.project:
                    raise ValueError('稿件版本操作须明确项目编号。')
                from agent.delivery.revisions import start, check, restore
                if args.command == 'revision-check':
                    result = check(project_root(args.project))
                elif args.command == 'revision-start':
                    result = start(project_root(args.project), args.version, args.reason, args.scope)
                else:
                    if not args.output:
                        raise ValueError('恢复须--output指定全新内部目录。')
                    result = restore(project_root(args.project), args.version, args.output)
            elif args.command == "template-frameworks":
                from agent.writing.template_contracts import build_frameworks
                result = build_frameworks(ROOT)
            elif args.command in {'build-manuscript','manuscript-freeze','build-companions'}:
                if not args.project or not args.packet:raise ValueError('分阶段交付须项目与--packet。')
                from agent.delivery import delivery_flow
                project=project_root(args.project)
                if args.command=='build-manuscript':result=delivery_flow.build_manuscript(project,args.packet)
                elif args.command=='manuscript-freeze':result=delivery_flow.freeze(project,args.packet)
                else:result=delivery_flow.build_companions(ROOT,project,args.packet)
            elif args.command=='visual-review-merge':
                if not args.bundle or not args.packet:raise ValueError('视觉回包合并须--bundle批次目录和--packet回包JSON数组。')
                from agent.review.visual_review import merge_review_results
                result=merge_review_results(args.bundle,read_json(Path(args.packet)),output=args.output)
            elif args.command=='visual-review-batch':
                if not args.project or not args.output:raise ValueError('视觉并行任务须项目与全新--output目录。')
                from agent.review.visual_review import prepare_review_batch
                result=prepare_review_batch(project_root(args.project),args.output)
            elif args.command in {'assembly-check','build-delivery'}:
                if not args.project:
                    raise ValueError('装配操作须明确项目编号。')
                from agent.delivery.delivery_assembly import check,build_all
                if args.command=='build-delivery' and not args.packet:
                    raise ValueError('构建须--packet指定显式块清单。')
                project=project_root(args.project)
                if args.command=='build-delivery':
                    from agent.delivery.delivery_flow import enabled as staged,build_companions
                    result=build_companions(ROOT,project,args.packet) if staged(project) else build_all(project,args.packet)
                else:result=check(project,raise_errors=False)
            elif args.command=='publication-check':
                if not args.project or not args.packet: raise ValueError('发布核验须项目及--packet交付包。')
                from agent.delivery.publication import verify
                result=verify(ROOT,args.project,args.packet)
            elif args.command == 'topic-context':
                if not args.packet or not args.output:
                    raise ValueError('topic-context须--packet指定材料清单，--output指定全新内部目录。')
                from agent.research.topic_context import prepare
                result = prepare(ROOT, args.packet, args.output)
            elif args.command == 'topic-context-check':
                if not args.project:
                    raise ValueError('选题过程检查须指定项目。')
                from agent.research.topic_context import check
                result = check(project_root(args.project), ROOT)
            elif args.command in {'science-plan-check', 'interpretation-check'}:
                if not args.project:
                    raise ValueError('科学论证检查须明确项目编号。')
                from agent.research.scientific_reasoning import check
                result = check(project_root(args.project), results=args.command == 'interpretation-check')
            elif args.command == 'topic-context-bind':
                if not args.project or not args.packet:
                    raise ValueError('绑定须指定项目和--packet实现任务。')
                from agent.research.topic_context import bind
                result = bind(project_root(args.project), ROOT, args.packet)
            elif args.command in {'review-response', 'review-response-check'}:
                if not args.project:
                    raise ValueError('意见回应须指定项目。')
                from agent.review.review_discussion import prepare, response_check
                from agent.core.lite import manifest
                # 此处使用独立参数，保留旧--phase的分析前后语义。
                if args.command == 'review-response':
                    result = prepare(project_root(args.project), args.review_phase)
                else:
                    checked = response_check(project_root(args.project), args.review_phase,
                                             manifest(project_root(args.project), args.review_phase, root=ROOT))
                    result = {k: v for k, v in checked.items() if k not in {'initial', 'response'}}
            elif args.command in {"review-results", "review-delivery"}:
                if not args.project:
                    raise ValueError("集中审阅需要明确项目编号。")
                from agent.core.lite import prepare_review
                result = prepare_review(ROOT, project_root(args.project), args.command.split("-")[1])
            elif args.command == "execute-task":
                if not args.packet:
                    raise ValueError("execute-task须--packet指定冻结任务包。")
                from agent.integrations.claude_code_executor import execute
                result = execute(ROOT, args.packet)
            elif args.command == "review-run":
                if not args.project:
                    raise ValueError("review-run须指定项目编号。")
                from agent.integrations.claude_code_executor import run_review
                result = run_review(ROOT, project_root(args.project), args.review_phase)
            elif args.command in {"topic-review", "topic-check", "result-ledger", "writing-ready", "figure-evidence"}:
                if not args.project:
                    raise ValueError("该关卡需要明确已有项目编号。")
                path = project_root(args.project)
                if args.command.startswith("topic-"):
                    from agent.research.topic_gate import check_topic, prepare_topic
                    result = (check_topic(path) if args.command == "topic-check" else
                              review_task(args.project, "topic", lambda output: prepare_topic(path, output)))
                elif args.command == "result-ledger":
                    if lite_enabled(ROOT):
                        from agent.core.lite import result_checks
                        result = result_checks(path)
                    else:
                        from agent.analysis.result_ledger import check_result_ledger
                        result = check_result_ledger(path)
                elif args.command == "figure-evidence":
                    from agent.visualization.figure_evidence import check_figure_evidence
                    result = check_figure_evidence(path)
                else:
                    from agent.delivery.production import check_writing
                    result = check_writing(path)
                    write_json(path / "复核/写作准入.json", result)
            elif args.command in {"harness-export", "harness-check", "harness-score"}:
                from agent.integrations.harness import export_bundle, check_response, score_bundle
                from agent.core.paths import make_output
                if args.command == "harness-export":
                    from agent.core.workflow import validate_contracts
                    validate_contracts(ROOT)
                    output = Path(args.output) if args.output else make_output(ROOT, "多Agent体系_DeepSeek验证包")
                    result = export_bundle(ROOT, output)
                    write_json(ROOT / "状态/harness最新状态.json", result)
                elif args.command == "harness-check":
                    if not args.packet:
                        raise ValueError("harness-check需要--packet指定真实任务文件。")
                    result = check_response(Path(args.packet), Path(args.response) if args.response else None)
                else:
                    if not args.bundle:
                        raise ValueError("harness-score需要--bundle指定导出的任务包。")
                    output = Path(args.output) if args.output else make_output(ROOT, "多Agent体系_harness响应验收")
                    result = score_bundle(Path(args.bundle), Path(args.responses) if args.responses else None, output)
            elif args.command in {"r-code-review", "r-code-check"}:
                if not args.project:
                    raise ValueError("代码审阅必须明确已有项目编号，不自动运行R。")
                from agent.review.r_review_gate import prepare_code_review, check_code_review
                if args.command == "r-code-check":
                    result = check_code_review(ROOT, project_root(args.project), phase=args.phase)
                else:
                    from agent.core.paths import make_output
                    result = review_task(args.project, "code-" + args.phase,
                        lambda output: prepare_code_review(ROOT, project_root(args.project), output, phase=args.phase))
            elif args.command == "design-review":
                if not args.project:
                    raise ValueError("研究设计前审需要明确已有项目编号；不自动选择或新建题目。")
                from agent.core.paths import make_output
                from agent.research.research_design import prepare
                result = review_task(args.project, "design", lambda output: prepare(ROOT, project_root(args.project), output))
            elif args.command == "check-data":
                result = check_data()
            elif args.command == 'execution-check':
                from agent.analysis.r_execution import load_plan
                from agent.analysis.r_preflight import validate_project
                if not args.project:
                    raise ValueError('执行计划检查须明确项目编号。')
                project = project_root(args.project)
                plan, codes = load_plan(project, read_json(ROOT / '配置/项目配置.json'))
                result = validate_project(project, plan, codes)
                from agent.research.definition_source import validate_project_definition
                result['definition'] = validate_project_definition(project, codes)
                result.update(blocks=[b['id'] for b in plan['blocks']], models_run=False)
            elif args.command in {'peer-check', 'sufficiency-check', 'writing-plan-check'}:
                if not args.project:
                    raise ValueError('机器质量检查须明确项目编号，不自动选题或运行模型。')
                if args.command == 'peer-check':
                    from agent.literature.peer_reference import check
                elif args.command == 'sufficiency-check':
                    from agent.review.evidence_sufficiency import check
                else:
                    from agent.writing.evidence_layout import check
                result = check(project_root(args.project))
                result['models_run'] = False
            elif args.command in {"references", "figure-plan", "result-review", "result-evidence"}:
                if not args.project:
                    raise ValueError("该审查必须明确研究编号。")
                from agent.core.paths import make_output
                path = project_root(args.project)
                label = {"references": "引用审查", "figure-plan": "图表规划", "result-review": "结果价值审查", "result-evidence": "结果证据价值审查"}[args.command]
                if args.command == "references":
                    from agent.review.reference_audit import audit
                    result = review_task(args.project, "references", lambda output: audit(ROOT, path, output))
                elif args.command == "figure-plan":
                    from agent.visualization.figure_plan import prepare
                    result = review_task(args.project, "figures-" + args.phase,
                                        lambda output: prepare(ROOT, path, output, phase=args.phase))
                else:
                    from agent.review.result_value import prepare
                    phase = "evidence" if args.command == "result-evidence" else "delivery"
                    result = review_task(args.project, "result-" + phase,
                                        lambda output: prepare(ROOT, path, output, phase=phase))
                write_json(ROOT / "状态" / f"{label}最新状态.json", result)
            elif args.command in {"methods-pre", "methods-results", "methods-post"}:
                if not args.project:
                    raise ValueError("方法学审查必须明确研究编号。")
                from agent.core.paths import make_output
                from agent.review.methodology_review import prepare
                phase = {"methods-pre": "pre", "methods-results": "results", "methods-post": "post"}[args.command]
                if phase in {"results", "post"}:
                    from agent.review.r_review_gate import check_code_review
                    check_code_review(ROOT, project_root(args.project), phase="post")
                label = {"pre": "分析前", "results": "结果阶段", "post": "最终稿对齐"}[phase]
                result = review_task(args.project, "methods-" + phase,
                                    lambda output: prepare(ROOT, project_root(args.project), output, phase=phase))
                write_json(ROOT / "状态/方法学Agent当前状态.json", {"updated_at": datetime.now(TZ).isoformat(), "phase": phase, "result": result})
            elif args.command == "analyze":
                if not args.project:
                    raise ValueError("正式分析必须明确研究编号。")
                result = analyze_project(args.project, fresh=args.fresh)
            elif args.command in {'journal-collect','journal-profile','journal-recommend','journal-fit-check'}:
                from agent.writing import journal_focus
                if args.command=='journal-fit-check':
                    if not args.project:raise ValueError('须指定项目。')
                    result=journal_focus.check(ROOT,project_root(args.project))
                else:
                    if not args.packet:raise ValueError('须--packet指定期刊材料。')
                    if args.command=='journal-collect':result=journal_focus.collect(ROOT,args.packet,reuse=not args.fresh)
                    elif args.command=='journal-profile':
                        if not args.output:raise ValueError('须指定全新期刊画像目录。')
                        result=journal_focus.publish(ROOT,args.packet,args.output)
                    else:
                        if not args.project:raise ValueError('须指定待推荐期刊的项目。')
                        result=journal_focus.recommend(ROOT,project_root(args.project),args.packet)
            elif args.command in {'writing-matrix', 'writing-matrix-build'}:
                if not args.project:
                    raise ValueError('证据矩阵须指定已有项目编号。')
                from agent.writing import writing_matrix
                action = writing_matrix.prepare if args.command == 'writing-matrix' else writing_matrix.build
                result = action(project_root(args.project))
            elif args.command=='writing-template':
                if not args.packet or not args.output:
                    raise ValueError('writing-template须--packet研究类型及事实、--output全新内部目录。')
                from agent.writing.writing_templates import prepare
                result=prepare(ROOT,args.packet,args.output)
            elif args.command in {'knowledge-search','literature-plan','literature-collect','literature-build'}:
                if not args.packet:
                    raise ValueError('文献路径须--packet指定明确材料。')
                from agent.literature import topic_literature
                if args.command=='knowledge-search':
                    spec=read_json(Path(args.packet))
                    result=topic_literature.search(ROOT,spec.get('keywords'),spec.get('limit',20))
                elif args.command=='literature-collect':
                    result=topic_literature.collect(ROOT,args.packet)
                else:
                    if not args.output:
                        raise ValueError('文献计划或交接须指定全新--output目录。')
                    operation=topic_literature.prepare if args.command=='literature-plan' else topic_literature.build
                    result=operation(ROOT,args.packet,args.output)
            elif args.command == 'daily-literature':
                from agent.literature.daily_knowledge import collect
                result = collect(ROOT)
            elif args.command == 'knowledge-publish':
                if not args.packet:
                    raise ValueError('knowledge-publish须--packet指定实际审读研究卡。')
                from agent.literature.daily_knowledge import publish
                result = publish(ROOT, args.packet)
            elif args.command == "radar":
                from agent.core.paths import make_output
                from agent.literature.literature_radar import run
                previous_file = ROOT / "状态/文献雷达最新状态.json"
                previous = read_json(previous_file) if previous_file.exists() else {}
                if (previous.get("day") == datetime.now(TZ).date().isoformat() and
                    previous.get("daily_abstract_quota_met") is True and
                    (Path(previous.get("output_dir", "")) / "阅读队列.csv").is_file()):
                    result = {**previous, "reused_today_completed_run": True, "new_logical_api_calls": 0}
                    output = Path(previous["output_dir"])
                else:
                    output = make_output(ROOT, "文献追踪与质量审查")
                    result = run(ROOT, output)
                write_json(ROOT / "状态/文献Agent当前状态.json", {"updated_at": datetime.now(TZ).isoformat(), "output_dir": str(output), "result": result})
            elif args.command == "opportunities":
                require_research_mode("开展具体选题挖掘")
                from agent.core.paths import make_output
                from agent.research.opportunity_miner import run
                output = make_output(ROOT, "数据价值与选题挖掘")
                result = run(ROOT, output)
                write_json(ROOT / "状态/选题Agent当前状态.json", {"updated_at": datetime.now(TZ).isoformat(), "output_dir": str(output), "result": result})
            elif args.command in {"quality-review", "language-review"}:
                if not args.project:
                    raise ValueError("审查必须明确研究编号。")
                from agent.core.paths import make_output
                path = project_root(args.project)
                if args.command == "quality-review":
                    from agent.review.quality_review import prepare_review
                    result = review_task(args.project, "quality", lambda output: prepare_review(ROOT, path, output))
                else:
                    from agent.review.language_audit import audit
                    if not any((path / "交付").glob("manuscript.*")):
                        result = dict(status="WAITING_FOR_MANUSCRIPT", verdict="PENDING",
                                      reason="没有真实完整英文稿，不能审查空模板或给出通过。",
                                      project_root=str(path))
                    else:
                        result = review_task(args.project, "language", lambda output: audit(ROOT, path, output))
                    write_json(ROOT / "状态/语言Agent当前状态.json", result)
            elif args.command == "pubmed":
                from agent.literature.pubmed import search
                result = search(ROOT)
            elif args.command == "retain-template":
                from agent.delivery.documents import retain_template
                result = retain_template(ROOT)
            elif args.command == "templates":
                from agent.delivery.documents import make_skeletons
                result = dict(skeletons=make_skeletons(ROOT), counts_as_completed_paper=False)
            elif args.command == "render-templates":
                from agent.visualization.render import render_docx
                files = sorted((ROOT / "模板/交付骨架_Python").glob("*.docx"))
                if len(files) != len(DOCS):
                    raise ValueError("五份 Python 文档骨架尚未齐全。")
                result = dict(documents=[render_docx(p, ROOT / "_qa/Python骨架" / p.stem) for p in files])
            else:
                if args.project is None:
                    raise ValueError("该命令需要明确项目编号。")
                result = {"init": init_project, "validate": validate_delivery,
                          "package": package_delivery}[args.command](args.project)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if ((result.get('status') == 'ASSEMBLY_INVALID')
                 or (args.command == "harness-check" and result.get("status") == "INVALID")
                 or (args.command in {'daily-literature','literature-collect','journal-collect'} and result.get('status') == 'FAILED')) else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, OSError, KeyError, zipfile.BadZipFile) as exc:
        # 这里只处理 agent 技术错误，不改变研究数据，也不吞掉 R 的失败。
        if hasattr(exc,'issues'):
            print(json.dumps(getattr(exc,'report',{'status':'ASSEMBLY_INVALID','issues':exc.issues}),ensure_ascii=False,indent=2))
        print(f"停止：{exc}", file=sys.stderr)
        raise SystemExit(1)
