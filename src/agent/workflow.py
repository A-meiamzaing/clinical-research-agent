"""角色与阶段依赖的确定性检查；不派发模型、不认证科学结论。"""
from __future__ import annotations
import json
from pathlib import Path

REQUIRED_ROLES = {
    'orchestrator', 'frontier_literature', 'research_architect', 'data_opportunity',
    'methodology_design', 'mechanism_evidence', 'r_execution', 'figure_tables',
    'manuscript_writing', 'independent_review', 'language_review', 'delivery_audit', 'r_code_review',
}
REVIEW_KINDS = {'design', 'methods_pre', 'methods_results', 'methods_post',
                'result_evidence', 'result_value', 'scientific_quality', 'references', 'figures', 'language',
                'code_pre', 'code_post'}


def _load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def _order(items):
    """依赖必须存在且无循环，不能跳过未知节点。"""
    names = [item.get('id') for item in items]
    if any(not isinstance(name, str) or not name for name in names) or len(set(names)) != len(names):
        raise ValueError('角色或阶段编号缺失/重复。')
    pending = {}
    for item in items:
        dependencies = item.get('depends_on', [])
        if not isinstance(dependencies, list) or any(d not in names for d in dependencies):
            raise ValueError('依赖指向不存在的角色或阶段。')
        pending[item['id']] = set(dependencies)
    result = []
    while pending:
        ready = [name for name, deps in pending.items() if deps.issubset(result)]
        if not ready:
            raise ValueError('阶段或角色依赖形成循环。')
        for name in ready:
            result.append(name)
            del pending[name]
    return result


def _validate_legacy_contracts(root):
    root = Path(root)
    registry = _load(root / '配置/协作角色.json')
    journals = _load(root / '配置/期刊白名单.json')
    roles, stages = registry.get('roles', []), registry.get('stages', [])
    if not isinstance(roles, list) or not roles or not isinstance(stages, list) or not stages:
        raise ValueError('缺少角色契约或阶段依赖。')
    role_ids = {r['id'] for r in roles}
    if not REQUIRED_ROLES.issubset(role_ids):
        raise ValueError('缺少必需的科研职责。')
    role_order = _order(roles)
    for role in roles:
        kind = role.get('kind')
        if kind not in {'producer', 'reviewer', 'executor', 'controller'}:
            raise ValueError('角色类型无效。')
        if role.get('can_decide_pass') is not (kind == 'reviewer'):
            raise ValueError('仅独立审查角色可给出科学PASS，作者和控制器不得自判。')
        if not role.get('inputs') or not role.get('outputs'):
            raise ValueError('角色缺少明确输入或输出。')
    figures = next(r for r in roles if r['id'] == 'figure_tables')
    if 'nature-figure' not in figures.get('skills', []):
        raise ValueError('图表规划必须使用nature-figure。')
    r_role = next(r for r in roles if r['id'] == 'r_execution')
    if r_role.get('execution_language') != 'R':
        raise ValueError('科研执行必须使用R。')
    stage_order = _order(stages)
    by_role = {r['id']: r for r in roles}
    for stage in stages:
        if stage.get('role') not in by_role:
            raise ValueError('阶段使用了不存在的角色。')
        role = by_role[stage['role']]
        if role['kind'] == 'reviewer' and stage.get('review_scope') not in role.get('review_scope', []):
            raise ValueError('审查阶段缺少合法的审查范围。')
    expected = {'architecture', 'mechanism_pre', 'design_review', 'freeze', 'r_analysis',
                'method_results_review', 'result_evidence_review', 'writing',
                'result_alignment_review', 'delivery'}
    if not expected.issubset(stage_order):
        raise ValueError('缺少研究架构、前审、结果证据或最终对齐阶段。')
    _require_ancestor(stages, 'design_review', 'r_analysis')
    _require_ancestor(stages, 'freeze', 'code_pre_review')
    _require_ancestor(stages, 'code_pre_review', 'r_analysis')
    _require_ancestor(stages, 'r_analysis', 'code_post_review')
    _require_ancestor(stages, 'code_post_review', 'method_results_review')
    _require_ancestor(stages, 'code_post_review', 'delivery')
    _require_ancestor(stages, 'result_evidence_review', 'writing')
    _require_ancestor(stages, 'writing', 'result_alignment_review')
    _require_ancestor(stages, 'result_alignment_review', 'delivery')
    phases = registry.get('production_phases')
    phase_ids = ['topic', 'freeze', 'analysis', 'results', 'decision', 'delivery']
    if not isinstance(phases, list) or [p.get('id') for p in phases] != phase_ids:
        raise ValueError('六阶段生产映射缺失或顺序无效。')
    mapped = []
    entry_commands = {'topic-check', 'design-review', 'methods-pre', 'figure-plan:pre',
                      'r-code-check:pre', 'analyze', 'result-ledger', 'r-code-check:post',
                      'methods-results', 'result-evidence', 'writing-ready', 'figure-evidence',
                      'validate', 'package'}
    for phase in phases:
        names, checks = phase.get('stages'), phase.get('entry_checks')
        if not isinstance(names, list) or not names or not isinstance(checks, list) or not checks:
            raise ValueError('六阶段映射须明确子阶段和入口检查。')
        if any(not isinstance(c, str) or c not in entry_commands for c in checks):
            raise ValueError('六阶段入口检查包含未知命令。')
        mapped.extend(names)
    if len(mapped) != len(set(mapped)) or set(mapped) != set(stage_order):
        raise ValueError('六阶段映射遗漏或重复细阶段。')
    entries = journals.get('journals', [])
    if len(entries) != 19 or {j.get('id') for j in entries} != {f'J{i:02}' for i in range(1, 20)}:
        raise ValueError('指定19刊清单缺失或重复。')
    if any(not j.get('title') or not j.get('pubmed_term') for j in entries):
        raise ValueError('期刊缺少规范名称或明确查询词。')
    if journals.get('novelty_search_restricted_to_whitelist') is not False:
        raise ValueError('新颖性查重不得限制在期刊白名单内。')
    for family in journals.get('families', []):
        if not set(family.get('member_journal_ids', [])).issubset({j['id'] for j in entries}):
            raise ValueError('刊群指向未声明的单刊。')
    return dict(status='CONTRACTS_VALID', roles=len(roles), stages=len(stages),
                journals=len(entries), production_phases=len(phases), role_order=role_order, stage_order=stage_order,
                execution_backend=registry.get('dispatch_backend'), model_called=False,
                scientific_acceptance=False)


def validate_contracts(root):
    root = Path(root)
    registry = _load(root / '配置/协作角色.json')
    if registry.get('workflow_profile') != 'lite':
        return _validate_legacy_contracts(root)
    roles, stages = registry.get('roles', []), registry.get('stages', [])
    if {r.get('id') for r in roles} != {'orchestrator', 'executor', 'independent_review'} or len(roles) != 3:
        raise ValueError('轻量化仅允许主控＋两个子角色。')
    if registry.get('max_subagents') != 2 or registry.get('manual_pre_review_required') is not False:
        raise ValueError('轻量化禁止人工前审或扩增子代理。')
    if registry.get('review_phases') != ['results', 'delivery']:
        raise ValueError('仅允许结果后与交付前两次集中审阅。')
    for role in roles:
        if role.get('can_decide_pass') is not (role['id'] == 'independent_review'):
            raise ValueError('作者不得自判PASS。')
        if not role.get('inputs') or not role.get('outputs'):
            raise ValueError('角色缺少输入输出。')
    executor = next(r for r in roles if r['id']=='executor')
    if executor.get('execution_language') != 'R' or 'nature-figure' not in executor.get('skills', []):
        raise ValueError('科学数据工作须R及nature-figure。')
    order = _order(stages)
    expected = ['brief', 'code', 'run', 'results_review', 'decision', 'writing', 'delivery_review', 'delivery']
    if order != expected:
        raise ValueError('轻量化阶段顺序错误或缺少两次审查。')
    for stage in stages:
        index = expected.index(stage['id'])
        if stage.get('depends_on', []) != ([] if index==0 else [expected[index-1]]):
            raise ValueError('轻量化强制交接依赖错误；运行前不加审查。')
        required_role = ('independent_review' if stage['id'].endswith('_review') else
                         'executor' if stage['id'] in {'code','run','writing'} else 'orchestrator')
        if stage.get('role') != required_role:
            raise ValueError('阶段角色错误，不能由作者自审。')
    journals = _load(root / '配置/期刊白名单.json')
    entries = journals.get('journals', [])
    if len(entries)!=19 or len({j['id'] for j in entries})!=19:
        raise ValueError('指定19刊缺失或重复。')
    if journals.get('novelty_search_restricted_to_whitelist') is not False:
        raise ValueError('新颖性查重不得仅限指定期刊。')
    return dict(status='CONTRACTS_VALID', workflow_profile='lite', roles=3,
                subagents=2, stages=len(stages), journals=19, manual_pre_review_required=False,
                review_phases=['results','delivery'], stage_order=order,
                model_called=False, scientific_acceptance=False)


def _require_ancestor(stages, upstream, downstream):
    dependencies = {s['id']: set(s.get('depends_on', [])) for s in stages}
    seen, pending = set(), list(dependencies[downstream])
    while pending:
        name = pending.pop()
        if name not in seen:
            seen.add(name)
            pending.extend(dependencies[name])
    if upstream not in seen:
        raise ValueError(f'缺少强制交接依赖：{upstream} -> {downstream}')


def affected_stages(root, changed_stages):
    """列出需要返工的下游阶段；只给出清单，不删除或覆写真实结果。"""
    validate_contracts(root)
    stages = _load(Path(root) / '配置/协作角色.json')['stages']
    affected = set(changed_stages)
    if not affected.issubset({s['id'] for s in stages}):
        raise ValueError('变更指向未知阶段。')
    while True:
        expanded = affected | {s['id'] for s in stages if set(s.get('depends_on', [])) & affected}
        if expanded == affected:
            break
        affected = expanded
    return [s['id'] for s in stages if s['id'] in affected]
