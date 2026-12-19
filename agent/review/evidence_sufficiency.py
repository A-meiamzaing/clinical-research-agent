"""证据充分性结构与溯源核对；科研取舍由现有独立审阅决定。"""
from pathlib import Path
import csv
import hashlib
import json
import math


SOURCE = '方案/证据充分性.json'
DIMENSIONS = ('increment', 'primary_question', 'key_bias', 'necessary_extensions', 'reproducibility')
DECISIONS = {'SUFFICIENT', 'TARGETED_ADDITION', 'UNSUPPORTED'}
REVIEW_ITEMS = ('peer_comparison', 'evidence_sufficiency')


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def enabled(project):
    version = read(Path(project) / '方案/研究简表.json').get('research_quality_version', 0)
    if type(version) is not int or version not in (0, 1):
        raise ValueError('research_quality_version须为0或1。')
    return version == 1


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value.strip().upper() not in {'TBD', 'TODO', 'PENDING'}


def _texts(value):
    return isinstance(value, list) and all(_text(x) for x in value) and len(value) == len(set(value))


def _source(project, item):
    if not isinstance(item, dict) or not _text(item.get('path')):
        raise ValueError('充分性证据须有明确文件来源。')
    name = item['path']
    path = (project / name).resolve()
    if (Path(name).is_absolute() or '..' in Path(name).parts or not path.is_relative_to(project)
            or not path.is_file() or path.relative_to(project).parts[0] not in {'结果', '代码', '复核'}
            or path.suffix.lower() not in {'.csv', '.json', '.r', '.md', '.txt'}):
        raise ValueError('充分性只使用明确聚合结果、代码或复核产物。')
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    if item.get('sha256') != sha or not _text(item.get('location')):
        raise ValueError('充分性来源版本改变或缺少定位。')
    if path.suffix.lower() == '.csv':
        selector = item.get('selector')
        if not isinstance(selector, dict) or not selector or any(not _text(k) or not _text(v) for k, v in selector.items()):
            raise ValueError('聚合CSV证据须明确唯一行条件。')
        with path.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            fields = reader.fieldnames or []
            if 'eid' in fields or len(fields) != len(set(fields)) or not set(selector).issubset(fields):
                raise ValueError('证据不能含个体主键或无效选择条件。')
            if sum(all(row.get(k) == v for k, v in selector.items()) for row in reader) != 1:
                raise ValueError('聚合证据须定位唯一结果行。')
    return name, sha


def check(project):
    project = Path(project).resolve()
    if not enabled(project):
        return {'status': 'LEGACY_POLICY', 'sources': {}, 'scientific_acceptance': False}
    from agent.literature.peer_reference import check as check_peers
    peers = check_peers(project)
    assessment_path = (project / SOURCE).resolve()
    if not assessment_path.is_relative_to(project) or not assessment_path.is_file():
        raise ValueError('证据充分性配置缺失或路径越界。')
    value = read(assessment_path)
    if value.get('version') != 1 or value.get('study_type') not in {
            'association', 'prediction', 'causal', 'mechanistic', 'descriptive', 'replication'}:
        raise ValueError('证据充分性须明确version及研究类型。')
    if any(not _text(value.get(k)) for k in ('positioning', 'primary_question', 'contribution', 'decision_reason')):
        raise ValueError('须说明研究定位、主问题、贡献和判断理由。')
    verdict = value.get('verdict')
    if verdict not in DECISIONS:
        raise ValueError('充分性只能判断足够、针对性补充或当前主张不受支持。')
    evidence = value.get('evidence')
    if not isinstance(evidence, dict) or not evidence or any(not _text(k) for k in evidence):
        raise ValueError('充分性判断须绑定实际证据。')
    sources = dict(peers['sources'])
    for item in evidence.values():
        name, sha = _source(project, item)
        sources[name] = sha
    primary = value.get('primary_evidence_id')
    if primary not in evidence or not evidence[primary]['path'].startswith('结果/') or not evidence[primary]['path'].endswith('.csv'):
        raise ValueError('主要证据必须定位实际主分析聚合CSV。')
    dimensions = value.get('dimensions', {})
    used_gaps, linked_peers = set(), set()
    for name in DIMENSIONS:
        item = dimensions.get(name, {})
        if (item.get('status') not in {'SUPPORTED', 'GAP', 'NOT_APPLICABLE'}
                or not _text(item.get('reason'))):
            raise ValueError('证据充分性维度缺少判断及理由：' + name)
        if name != 'necessary_extensions' and item['status'] == 'NOT_APPLICABLE':
            raise ValueError('核心证据维度不能标为不适用：' + name)
        ids, cards, gaps = item.get('evidence_ids'), item.get('peer_card_ids'), item.get('gap_ids')
        if (not _texts(ids) or not set(ids).issubset(evidence) or not _texts(cards)
                or not set(cards).issubset(peers['card_ids']) or not _texts(gaps)):
            raise ValueError('维度须引用本次证据、同行卡片与明确缺口：' + name)
        if item['status'] == 'SUPPORTED' and not ids:
            raise ValueError('充分性支持判断缺少真实证据：' + name)
        if name == 'primary_question' and primary not in ids:
            raise ValueError('主问题判断必须引用主要结果。')
        if name == 'increment' and not cards:
            raise ValueError('新增信息须对照最相近同行。')
        if item['status'] == 'GAP' and not gaps:
            raise ValueError('证据缺口须有最小补充方案。')
        used_gaps.update(gaps)
        linked_peers.update(cards)
    gaps = value.get('gaps')
    if not isinstance(gaps, list) or any(not isinstance(g, dict) or not _text(g.get('id')) for g in gaps):
        raise ValueError('缺口须为明确对象列表。')
    if len({g['id'] for g in gaps}) != len(gaps) or {g['id'] for g in gaps} != used_gaps:
        raise ValueError('缺口重复、孤立或未定义。')
    open_gaps = []
    for gap in gaps:
        if any(not _text(gap.get(k)) for k in ('question', 'minimum_action', 'distinguishes_explanations',
                                               'stopping_rule', 'if_unresolved')):
            raise ValueError('缺口须说明最少补充、可区分解释和停止条件。')
        if (type(gap.get('data_available')) is not bool or not _texts(gap.get('required_fields'))
                or gap.get('disposition') not in {'ADD_ANALYSIS', 'NARROW_CLAIM', 'ACKNOWLEDGE', 'STOP'}
                or gap.get('status') not in {'OPEN', 'RESOLVED'}):
            raise ValueError('缺口数据条件、处置或状态无效。')
        minutes = gap.get('compute_budget_minutes')
        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not math.isfinite(minutes) or minutes < 0:
            raise ValueError('缺口须明确有限非负计算预算。')
        if gap['disposition'] == 'ADD_ANALYSIS' and (not gap['data_available'] or not gap['required_fields'] or minutes <= 0):
            raise ValueError('不能安排缺少字段/数据或预算的补充分析。')
        if gap['disposition'] == 'NARROW_CLAIM' and not _text(gap.get('revised_claim')):
            raise ValueError('收窄主张须明示修改后的解释，不得偷偷更换主要目标。')
        if gap['status'] == 'RESOLVED':
            if (not _text(gap.get('resolution')) or not _texts(gap.get('resolution_evidence_ids'))
                    or not gap['resolution_evidence_ids'] or not set(gap['resolution_evidence_ids']).issubset(evidence)):
                raise ValueError('已解决缺口须有本次证据和定向说明。')
        else:
            open_gaps.append(gap['id'])
    if verdict == 'SUFFICIENT' and (open_gaps or any(d['status'] == 'GAP' for d in dimensions.values())):
        raise ValueError('关键证据仍缺失，不能将工作量判为足够。')
    if verdict == 'TARGETED_ADDITION' and not open_gaps:
        raise ValueError('针对性补充须明确尚未解决的缺口。')
    sources[SOURCE] = hashlib.sha256((project / SOURCE).read_bytes()).hexdigest()
    return {'status': 'EVIDENCE_BOUND', 'verdict': verdict, 'open_gaps': open_gaps,
            'sources': sources, 'peer_card_ids': sorted(linked_peers), 'scientific_acceptance': False,
            'primary_source': evidence[primary], 'contribution': value['contribution'],
            'peer_sources': [name for name in peers['sources'] if name == '方案/同行对照.json'
                             or Path(name).suffix.lower() in {'.txt', '.md', '.pdf'}]}


def check_writing(project, layout):
    checked = check(project)
    if checked['verdict'] != 'SUFFICIENT':
        raise ValueError('关键证据不足，先定向补充或明确收窄主张。')
    from agent.writing.evidence_layout import LAYOUT
    value = read(Path(project) / LAYOUT)
    primary = next(c for c in value['claims'] if c['id'] == layout['primary_claim_id'])
    if any(primary['source'].get(k) != checked['primary_source'].get(k) for k in ('path', 'sha256', 'selector')):
        raise ValueError('写作主结果与结果审阅的主要证据不同，不能改用更好看的结果。')
    if value['narrative']['contribution'] != checked['contribution']:
        raise ValueError('写作贡献定位与已审充分性判断不同；请更新并定向复核。')
    return checked


def check_review(value, checked, expected):
    """验证现有独立结果审阅的定位记录，不替审阅者做学术判定。"""
    assessment = value.get('research_quality_review', {})
    for key in REVIEW_ITEMS:
        item = assessment.get(key, {})
        evidence = item.get('evidence')
        from agent.review.review_focus import accepted
        if (not accepted(item) or not isinstance(evidence, list) or not evidence
                or any(not isinstance(e, dict) or e.get('source') not in expected
                       or not _text(e.get('location')) or not _text(e.get('observation')) for e in evidence)):
            raise ValueError('结果集中审阅缺少同行对照与充分性语义证据：' + key)
    if not any(e['source'] in checked['peer_sources'] for e in assessment['peer_comparison']['evidence']):
        raise ValueError('同行比较审阅必须定位同行卡片或绑定原文，不能仅引用代码或结果。')
    referenced = {e['source'] for e in assessment['evidence_sufficiency']['evidence']}
    if not {SOURCE, checked['primary_source']['path']}.issubset(referenced):
        raise ValueError('充分性审阅须同时定位判断材料与实际主要结果。')
    choice = assessment['evidence_sufficiency'].get('decision')
    if choice not in DECISIONS:
        raise ValueError('独立充分性审阅须明确证据判断。')
    if value.get('recommendation') == 'WRITE' and (choice != 'SUFFICIENT' or checked['verdict'] != 'SUFFICIENT'):
        raise ValueError('关键证据尚不足，不能进入整稿写作。')
