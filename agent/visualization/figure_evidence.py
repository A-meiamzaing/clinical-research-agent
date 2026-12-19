"""绑定nature-figure实际执行和最终版本证据，不绘图、不判科学质量。"""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path

TOOLS = {'text': 'audit_pdf_text.py', 'collision': 'audit_figure_collisions.py',
         'alignment': 'audit_panel_alignment.py', 'source': 'validate_figure.py'}


def _read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _time(value):
    if not isinstance(value, str) or not value:
        raise ValueError('图表证据缺少真实时间。')
    result = datetime.fromisoformat(value)
    if result.tzinfo is None or result > datetime.now(timezone.utc):
        raise ValueError('图表证据时间缺少时区或在未来。')
    return result


def _file(project, relative):
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError('图表材料必须是明确项目相对路径。')
    path = (project / relative).resolve()
    if not path.is_relative_to(project) or not path.is_file() or not path.stat().st_size:
        raise ValueError('图表材料缺失、为空或越界：' + relative)
    return path


def _bound(project, item):
    if not isinstance(item, dict):
        raise ValueError('图表材料缺少路径与指纹。')
    path = _file(project, item.get('path'))
    if _sha(path) != item.get('sha256'):
        raise ValueError('图表材料版本不一致：' + item['path'])
    return path


def _audit(project, evidence, kind, pdf_hash, script_hash, skill_root):
    receipt = _read(_bound(project, evidence))
    if receipt.get('tool') != TOOLS[kind] or receipt.get('tool_sha256') != _sha(skill_root / 'scripts' / TOOLS[kind]):
        raise ValueError('图表QA必须使用对应官方工具，不能替换本地兼容包装。')
    input_hash = script_hash if kind == 'source' else pdf_hash
    if receipt.get('input_sha256') != input_hash or type(receipt.get('exit_code')) is not int or receipt['exit_code'] != 0:
        raise ValueError('QA未绑定当前绘图源码/最终PDF或执行失败。')
    if _time(receipt.get('finished_at')) < _time(receipt.get('started_at')):
        raise ValueError('QA执行时间顺序不成立。')
    report = _read(_bound(project, receipt.get('report')))
    if kind == 'text':
        if (report.get('auditable') is not True or report.get('below_minimum_count') != 0
            or not isinstance(report.get('minimum_found_pt'), (int, float))
            or not math.isfinite(report['minimum_found_pt'])
            or report['minimum_found_pt'] < 5 or report.get('minimum_required_pt', 0) < 5
            or report.get('warnings')):
            raise ValueError('PDF字高检查未通过或不能完全审计。')
    elif kind in {'collision', 'alignment'}:
        if report.get('verdict') != 'PASS' or report.get('auditable') is not True:
            raise ValueError('碰撞或面板对齐检查没有通过。')
        if any(type(report.get('summary', {}).get(k)) is not int or report['summary'][k] != 0 for k in ('fail', 'warn')):
            raise ValueError('QA仍有未解决的FAIL/WARN。')
        if kind == 'alignment' and report.get('summary', {}).get('comparisons', 0) < 1:
            raise ValueError('多面板对齐没有实际比较。')
        if kind == 'alignment' and any(not isinstance(report.get('tolerances', {}).get(k), (int, float))
                or not 0 < report['tolerances'][k] <= 1.5 for k in ('alignment_pt', 'gutter_pt')):
            raise ValueError('不能放宽多面板对齐容差绕过检查。')
    elif report.get('summary', {}).get('ready') is not True or report.get('backend') != 'r':
        raise ValueError('R绘图源码检查未通过。')
    return receipt['report']['sha256']


def check_figure_evidence(project, skill_root=None):
    """只核对证据结构/版本，真实执行与视觉判断仍须独立审阅。"""
    project = Path(project).resolve()
    skill_root = Path(skill_root) if skill_root else Path.home() / '.agents/skills/nature-figure'
    manifest = _read(_file(project, '复核/图表执行证据.json'))
    if manifest.get('version') != 1 or manifest.get('skill') != 'nature-figure' or manifest.get('backend') != 'R':
        raise ValueError('缺少nature-figure的R实际执行证据。')
    authors = manifest.get('producer_context_ids')
    if not isinstance(authors, list) or not authors or any(not isinstance(a, str) or not a.strip() for a in authors):
        raise ValueError('图表证据缺少实际作者上下文。')
    note = _bound(project, manifest.get('application_note'))
    if len(note.read_text(encoding='utf-8-sig').strip()) < 80:
        raise ValueError('skill应用说明需具体说明科学问题、主辅分配与执行过程。')
    script = _bound(project, manifest.get('script'))
    if script != _file(project, '交付/code/analysis.R') or script.read_bytes() != _file(project, '代码/analysis.R').read_bytes():
        raise ValueError('图表源码必须属于同一份实际分析和交付R。')
    script_hash = _sha(script)
    from agent.review.r_code_review import audit_source, trusted_official_helpers
    helper = (skill_root / 'scripts/panel_alignment.R').resolve()
    trusted_helpers = trusted_official_helpers()
    if helper.is_file() and str(helper) not in trusted_helpers:
        raise ValueError('只能导入本机官方nature-figure helper，不能替换skill路径。')
    static = audit_source(script.read_text(encoding='utf-8-sig'), trusted_helpers=trusted_helpers)
    if static['status'] != 'STATIC_OK':
        raise ValueError('交付绘图R含禁用构造，不能用内部兼容包装豁免。')
    execution = _read(_bound(project, manifest.get('execution')))
    if execution.get('script_sha256') != script_hash or type(execution.get('exit_code')) is not int or execution['exit_code'] != 0:
        raise ValueError('缺少当前交付R成功执行的图表回执。')
    if _time(execution.get('finished_at')) < _time(execution.get('started_at')):
        raise ValueError('图表运行时间顺序错误。')
    plan = _read(_file(project, '复核/图表计划_post.json'))
    planned = {x['id']: x for x in plan.get('items', []) if x.get('kind') == 'figure'}
    figures = manifest.get('figures', [])
    if not figures or len({x.get('id') for x in figures}) != len(figures) or {x.get('id') for x in figures} != set(planned):
        raise ValueError('实际图表与后审规划不完整对应。')
    hashes = {}; code_lines = script.read_text(encoding='utf-8-sig').splitlines()
    for figure in figures:
        ident = figure['id']; placement = figure.get('placement')
        if placement not in {'main', 'supplement'} or placement != planned[ident].get('placement'):
            raise ValueError('正文与补图位置不一致。')
        pdf = _bound(project, figure.get('pdf')); tiff = _bound(project, figure.get('tiff'))
        pattern = r'Figure_[0-9]+\.tiff' if placement == 'main' else r'Figure_S[0-9]+\.tiff'
        if not re.fullmatch(pattern, tiff.name) or pdf.suffix.lower() != '.pdf' or pdf.read_bytes()[:5] != b'%PDF-':
            raise ValueError('图表编号、位置或PDF格式不符合要求。')
        if str(tiff.relative_to(project)).replace('\\', '/') not in planned[ident].get('outputs', []):
            raise ValueError('TIFF未在后审计划中登记。')
        lines = figure.get('plotting_lines')
        if not isinstance(lines, list) or len(lines) != 2 or any(type(x) is not int for x in lines) or not 1 <= lines[0] <= lines[1] <= len(code_lines):
            raise ValueError('缺少交付R内的真实绘图代码行范围。')
        code = '\n'.join(code_lines[lines[0]-1:lines[1]])
        if tiff.name not in code or pdf.name not in code:
            raise ValueError('指定交付R行段没有生成当前图表。')
        if not re.search(r'\b(tiff|agg_tiff|ggsave)\s*\(', code) or not re.search(r'\b(pdf|cairo_pdf|ggsave)\s*\(', code):
            raise ValueError('绘图源码缺少PDF和TIFF实际导出调用。')
        count = figure.get('panel_count')
        if type(count) is not int or count < 1:
            raise ValueError('必须说明实际面板数。')
        panels = planned[ident].get('panels', [])
        if isinstance(panels, list) and len(panels) > count:
            raise ValueError('实际面板数不能少报以绕过规划的多面板检查。')
        if re.search(r'\bfacet_|\bwrap_plots\s*\(|\bplot_layout\s*\(', code) and count < 2:
            raise ValueError('分面/patchwork不能伪装为单面板绕过对齐检查。')
        sources = figure.get('result_sources')
        if not isinstance(sources, list) or not sources:
            raise ValueError('图表未绑定真实聚合源结果。')
        assets = [pdf, tiff]
        for source in sources:
            path = _bound(project, source)
            if path.suffix.lower() != '.csv' or not path.is_relative_to(project / '结果'):
                raise ValueError('图表源结果须是结果目录的聚合CSV。')
            assets.append(path)
        for path in assets:
            relative = path.relative_to(project).as_posix()
            if execution.get('artifact_sha256', {}).get(relative) != _sha(path):
                raise ValueError('当前图/源结果不属于声明的R运行版本。')
            hashes[relative] = _sha(path)
        reports = figure.get('reports', {})
        for kind in ['source', 'text', 'collision'] + (['alignment'] if count > 1 else []):
            _audit(project, reports.get(kind), kind, _sha(pdf), script_hash, skill_root)
        visual = figure.get('visual_review', {})
        if (visual.get('verdict') != 'PASS' or visual.get('context_id') in authors
            or any(not isinstance(visual.get(k), str) or not visual[k].strip() for k in ('context_id', 'reviewer', 'harness_trace', 'observation'))
            or visual.get('pdf_sha256') != _sha(pdf) or visual.get('tiff_sha256') != _sha(tiff)
            or visual.get('inspected_panels') != list(range(1, count + 1))):
            raise ValueError('缺少绑定最终文件且逐面板的独立视觉审阅。')
        if _time(visual.get('reviewed_at')) < _time(execution.get('finished_at')):
            raise ValueError('视觉审阅早于最终图表运行。')
    actual = {p.relative_to(project).as_posix() for p in (project / '交付/figures').glob('*.tiff')}
    if actual != {f['tiff']['path'] for f in figures}:
        raise ValueError('交付TIFF存在未验收或缺失文件。')
    return {'status': 'EVIDENCE_BOUND', 'figures': len(figures), 'artifact_sha256': hashes,
            'scientific_acceptance': False, 'actual_execution_authenticated': False,
            'note': '文件与报告版本闭合；真实执行、会话隔离及图的科学解释需独立语义核查。'}
