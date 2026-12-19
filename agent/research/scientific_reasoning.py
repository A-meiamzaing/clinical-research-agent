"""科学论证与结果解释的证据合同；不自动判断创新或因果成立。"""
from datetime import date
import math
from pathlib import Path
from agent.core.lite import read, sha, file

PLAN = '方案/科学论证.json'
INTERPRETATION = '方案/结果解释.json'
REVIEW_ITEMS = {'results': ('contribution_and_strategy', 'mechanism_and_effect_meaning'),
                'delivery': ('discussion_evidence_depth',)}


def enabled(project):
    value = read(file(project, '方案/研究简表.json')).get('scientific_reasoning_version', 0)
    if type(value) is not int or value not in {0, 1}:
        raise ValueError('科学论证版本须为0或1。')
    return value == 1


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value.strip().upper() not in {'PENDING', 'TODO', 'TBD'}


def _fields(value, keys, label):
    if not isinstance(value, dict) or any(not _text(value.get(k)) for k in keys):
        raise ValueError(label + '缺少具体理由或推理。')


def _ids(value, known, label, required=True):
    if (not isinstance(value, list) or not all(_text(x) for x in value)
            or len(value) != len(set(value)) or not set(value) <= set(known) or required and not value):
        raise ValueError(label + '缺失、重复或没有来源。')


def check(project, *, results=False):
    if not enabled(project):
        return dict(status='LEGACY_REASONING_POLICY', sources={}, scientific_acceptance=False)
    from agent.literature.peer_reference import check as check_peers
    peers = check_peers(project)
    value = read(file(project, PLAN))
    if type(value.get('version')) is not int or value['version'] != 1:
        raise ValueError('科学论证版本错误。')
    _fields(value, ('core_question', 'contribution', 'target_reader', 'alternative_explanation',
                    'discriminating_observation', 'scope_decision'), '科学主线')
    learning = value.get('peer_learning')
    if not isinstance(learning, list) or not learning:
        raise ValueError('须说明同行的推理、验证要求及限制如何迁移。')
    for item in learning:
        if item.get('card_id') not in peers['card_ids']:
            raise ValueError('同行学习须定位真实同行卡片。')
        _fields(item, ('transferable_strategy', 'validation_requirement', 'limitation', 'local_adaptation'), '同行学习')
    routes = value.get('routes')
    if not isinstance(routes, list) or not routes:
        raise ValueError('须明确当前主线及分析取舍，不要求额外组学或固定路线数。')
    seen, adopted = set(), []
    modules = {'association', 'metabolic_signature', 'mediation', 'burden', 'effect_modification',
               'clustering', 'infection_spectrum', 'prediction', 'other'}
    for route in routes:
        _fields(route, ('id', 'question', 'scientific_gain', 'reason', 'stopping_rule'), '研究路线')
        if (route['id'] in seen or route.get('module') not in modules
                or route.get('purpose') not in {'CORE', 'NECESSARY', 'STRATEGIC'}
                or route.get('decision') not in {'ADOPT', 'ADAPT', 'DECLINE'}):
            raise ValueError('路线编号、类型或取舍不明确。')
        seen.add(route['id'])
        _ids(route.get('peer_card_ids'), peers['card_ids'], '路线查重')
        if route['decision'] == 'DECLINE':
            continue
        adopted.append(route)
        _ids(route.get('required_fields'), route.get('required_fields', []), '本地字段')
        budget = route.get('compute_budget_minutes')
        if type(budget) not in {int, float} or not math.isfinite(budget) or budget <= 0:
            raise ValueError('采用的路线须有正数计算预算。')
        _fields(route, ('feasibility_evidence', 'validation_plan'), '采用路线')
        req = route.get('requirements', {})
        module = route['module']
        if module == 'mediation':
            if req.get('interpretation') not in {'statistical', 'causal'}:
                raise ValueError('中介须区分统计解释与因果主张。')
            _fields(req, ('exposure_window', 'mediator_window', 'outcome_window', 'confounding_assumptions'), '中介时序')
            if req['interpretation'] == 'causal':
                try:
                    times = [date.fromisoformat(req[k]) for k in ('exposure_end', 'mediator_start', 'outcome_start')]
                except (KeyError, ValueError, TypeError):
                    raise ValueError('因果中介须提供明确日期顺序。') from None
                if not times[0] < times[1] < times[2]:
                    raise ValueError('同访视、逆序或未知时序不能声明因果中介。')
        if module in {'metabolic_signature', 'prediction'}:
            if req.get('split_before_preprocessing') is not True or req.get('heldout_or_oof') is not True:
                raise ValueError('评分须先划分数据并采用样本外或OOF评价，不能同样本自证。')
            _fields(req, ('selection_target', 'batch_plan', 'multiplicity'), '评分验证')
            if module == 'metabolic_signature' and req['selection_target'] != 'exposure':
                raise ValueError('暴露相关代谢特征不能用结局筛选后冒充暴露特征。')
        if module == 'burden':
            _fields(req, ('target_population', 'horizon', 'scenario', 'support', 'causal_assumptions', 'competing_risks'), '归因或情景分析')
            if req.get('scenario_supported') is not True:
                raise ValueError('不能用无数据支持的情景放大人群负担。')
        if module == 'effect_modification':
            _fields(req, ('formal_comparison', 'absolute_contrast', 'causal_boundary'), '效应修饰')
        if module == 'clustering':
            if req.get('outcome_blinded') is not True or req.get('baseline_only') is not True:
                raise ValueError('聚类不能使用未来结局或按最大HR调整分群。')
            _fields(req, ('stability_validation', 'clinical_interpretability', 'formal_comparison'), '聚类')
        if module == 'infection_spectrum':
            _fields(req, ('endpoint_hierarchy', 'multiplicity', 'progression_boundary'), '感染谱')
    if sum(r['purpose'] == 'CORE' for r in adopted) != 1:
        raise ValueError('须有且仅有一条采用的研究主线，附加路线不按数量验收。')
    sources = dict(peers['sources'])
    sources[PLAN] = sha(file(project, PLAN))
    if results:
        sources.update(_interpretation(project, value, peers))
    return dict(status='REASONING_BOUND', sources=sources, adopted_routes=[r['id'] for r in adopted],
                scientific_acceptance=False, models_run=False)


def _interpretation(project, plan, peers):
    value = read(file(project, INTERPRETATION))
    if value.get('version') != 1 or value.get('contribution') != plan['contribution']:
        raise ValueError('结果解释须绑定当前科学贡献。')
    from agent.review.evidence_sufficiency import SOURCE as SUFFICIENCY
    if read(file(project, SUFFICIENCY)).get('contribution') != plan['contribution']:
        raise ValueError('科学主线与充分性判断的贡献不一致。')
    from agent.review.evidence_sufficiency import _source
    evidence = value.get('evidence', {})
    if not isinstance(evidence, dict) or not evidence:
        raise ValueError('结果解释须有实际聚合证据。')
    sources = {INTERPRETATION: sha(file(project, INTERPRETATION))}
    for item in evidence.values():
        path, fingerprint = _source(Path(project).resolve(), item)
        if not path.startswith('结果/') or not path.endswith('.csv'):
            raise ValueError('结果解释须定位实际结果CSV，不能只引用规划或代码。')
        sources[path] = fingerprint
    for lens in ('relative', 'absolute', 'population'):
        item = value.get('effect_meaning', {}).get(lens, {})
        _fields(item, ('interpretation',), '效应意义')
        if item.get('status') not in {'SUPPORTED', 'NOT_ESTIMATED', 'NOT_APPLICABLE'}:
            raise ValueError('须区分效应已估计、未估计和不适用。')
        _ids(item.get('evidence_ids'), evidence, '效应证据', required=item['status'] == 'SUPPORTED')
    _fields(value, ('mechanism_applicability', 'discussion_strategy', 'unresolved_alternative'), '结果论证')
    edges = value.get('mechanism_edges')
    if not isinstance(edges, list):
        raise ValueError('机制边须显式列出；不适用可空并说明。')
    for edge in edges:
        _fields(edge, ('claim', 'prediction', 'alternative', 'boundary'), '机制边')
        kind = edge.get('evidence_type')
        if kind not in {'local_association', 'human', 'animal', 'cell', 'review', 'hypothesis'}:
            raise ValueError('机制证据类型不明确。')
        _ids(edge.get('evidence_ids'), evidence, '机制本地结果', required=kind == 'local_association')
        _ids(edge.get('peer_card_ids'), peers['card_ids'], '机制文献', required=kind not in {'local_association', 'hypothesis'})
        if kind not in {'local_association', 'hypothesis'}:
            cards = {c['id']: c for c in read(file(project, '方案/同行对照.json'))['cards']}
            anchors = edge.get('peer_anchors')
            if not isinstance(anchors, list) or not anchors:
                raise ValueError('机制文献须定位真实全文锚点。')
            for anchor in anchors:
                card = cards.get(anchor.get('card_id'), {})
                if (card.get('id') not in edge['peer_card_ids'] or anchor.get('anchor_id') not in
                        {a['id'] for a in card.get('anchors', [])}):
                    raise ValueError('机制全文锚点未绑定同行原文。')
        if edge.get('cohort_proves_pathway') is not False:
            raise ValueError('外部实验、代谢关联或假说不能冒充本队列证实通路。')
    tasks = value.get('discussion_tasks', {})
    _fields(tasks, ('contribution', 'peer_comparison', 'mechanism', 'implication', 'limitations'), '讨论任务')
    return sources


def check_review(project, phase, review, expected):
    if not enabled(project):
        return
    for name in REVIEW_ITEMS[phase]:
        item = review.get('scientific_reasoning_review', {}).get(name, {})
        evid = item.get('evidence')
        from agent.review.review_focus import accepted
        if not accepted(item) or not isinstance(evid, list) or not evid:
            raise ValueError('缺少独立科学论证语义复核：' + name)
        for e in evid:
            if e.get('source') not in expected or not _text(e.get('location')) or not _text(e.get('observation')):
                raise ValueError('科学论证审阅须定位当前快照。')
        bound = {e['source'] for e in evid}
        if not {PLAN, INTERPRETATION} <= bound:
            raise ValueError('科学论证复核须同时定位规划与实际结果解释。')
        if phase == 'results' and not any(p.startswith('结果/') and p.endswith('.csv') for p in bound):
            raise ValueError('科学论证复核须读取真实结果，不能只审作者解释。')
        if name == 'contribution_and_strategy' and '方案/同行对照.json' not in bound:
            raise ValueError('贡献复核须定位最近似同行比较。')
        if phase == 'delivery' and not any(p.startswith('交付/') and p.endswith('.docx') for p in bound):
            raise ValueError('讨论深度须阅读实际文稿，不能只审规划表。')
