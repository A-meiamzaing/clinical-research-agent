"""从明确聚合CSV定位核对写作数字；不重算个体分析，不判科研PASS。"""
from __future__ import annotations
import csv
import hashlib
import json
import math
from pathlib import Path

LEDGER = '结果/结果数字账本.json'
KINDS = {'hr', 'risk', 'risk_difference', 'estimate', 'p', 'count',
         'interaction_p', 'validated_discrimination', 'validated_calibration', 'validated_net_benefit'}


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('JSON重复键：' + key)
        result[key] = value
    return result


def _read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=_pairs)


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value not in {'PENDING', 'TBD', '待填写'}


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('账本必须保存有限数值，不能以字符串、布尔或空值替代。')
    return float(value)


def _safe(project, relative):
    if not _text(relative) or Path(relative).is_absolute():
        raise ValueError('来源必须是明确项目相对路径。')
    path = (project / relative).resolve()
    if not path.is_relative_to(project.resolve()) or not path.is_file():
        raise ValueError('来源缺失或越界：' + relative)
    return path


def _cell(reference, sources, role):
    if not isinstance(reference, dict) or not _text(reference.get('source_id')) or reference['source_id'] not in sources:
        raise ValueError('数字没有绑定有效来源。')
    rows, columns = sources[reference['source_id']]
    key = reference.get('row_key')
    column = reference.get('column')
    if not isinstance(key, dict) or not key or any(k not in columns or not isinstance(v, str) or not v for k, v in key.items()) or column not in columns:
        raise ValueError('必须用实际列及非空字符串行键定位，不能用推测顺序。')
    found = [row for row in rows if all(row[k] == v for k, v in key.items())]
    if len(found) != 1:
        raise ValueError('数字行键须唯一，当前匹配数：' + str(len(found)))
    try:
        actual = float(found[0][column])
    except (ValueError, TypeError):
        raise ValueError('源单元格不是数值。') from None
    if not math.isfinite(actual):
        raise ValueError('源单元格不是有限数值。')
    declared = _number(reference.get('value'))
    tolerance = _number(reference.get('tolerance', 0))
    ceiling = 0 if role in {'n', 'events'} else 1e-12 if role == 'p' else 1e-8 * max(1, abs(actual))
    if not 0 <= tolerance <= ceiling:
        raise ValueError('容差超出数字核对上限；账本应保留源精度，不用容差隐藏错位。')
    if abs(declared - actual) > tolerance:
        raise ValueError('账本数字与所定位源单元格不一致。')
    return declared


def _validate_numbers(kind, values, unit):
    for role in ('n', 'events'):
        if role in values and (values[role] < 0 or not values[role].is_integer()):
            raise ValueError('样本/事件数须为非负整数。')
    if 'n' in values and 'events' in values and values['events'] > values['n']:
        raise ValueError('首次事件人数不能超过样本人数。')
    if 'p' in values and not 0 <= values['p'] <= 1:
        raise ValueError('P值必须在[0,1]。')
    if kind in {'p', 'interaction_p'} and not 0 <= values['estimate'] <= 1:
        raise ValueError('P值必须在[0,1]。')
    if kind == 'count' and (values['estimate'] < 0 or not values['estimate'].is_integer()):
        raise ValueError('计数须为非负整数。')
    if kind == 'hr' and any(values[k] <= 0 for k in ('estimate', 'lower', 'upper')):
        raise ValueError('HR及区间必须为正数。')
    if 'lower' in values and not values['lower'] <= values['estimate'] <= values['upper']:
        raise ValueError('区间顺序错误或不包含估计值。')
    if kind in {'risk', 'risk_difference'}:
        scales = {'probability': 1, 'percent': 100, 'per1000': 1000}
        if unit not in scales:
            raise ValueError('风险必须明确probability/percent/per1000尺度。')
        scale = scales[unit]
        low = 0 if kind == 'risk' else -scale
        if any(not low <= values[k] <= scale for k in ('estimate', 'lower', 'upper')):
            raise ValueError('风险或风险差超出声明尺度。')


def _claims(project, ledger, results, manifest):
    claims = ledger.get('claims', [])
    if not isinstance(claims, list):
        raise ValueError('claims须为列表。')
    if not claims:
        return
    review_path = _safe(project, '复核/结果主张独立审查.json')
    review = _read(review_path)
    authors = ledger.get('producer_context_ids')
    if not isinstance(authors, list) or not authors or any(not _text(a) for a in authors):
        raise ValueError('主张审查缺实际作者上下文。')
    if review.get('role') != 'independent_review' or review.get('verdict') != 'PASS' or not _text(review.get('context_id')) or review['context_id'] in authors or review.get('producer_context_ids') != authors:
        raise ValueError('主张缺独立审查，作者不能自审。')
    if review.get('input_sha256') != manifest or not _text(review.get('harness_trace')):
        raise ValueError('主张审查未绑定当前输入与实际隔离trace。')
    ids = set()
    for claim in claims:
        if not isinstance(claim, dict) or not _text(claim.get('id')) or claim['id'] in ids:
            raise ValueError('主张id缺失或重复。')
        ids.add(claim['id'])
        support = claim.get('supporting_result_ids')
        if not isinstance(support, list) or not support or any(not _text(x) or x not in results for x in support):
            raise ValueError('主张缺实际支持结果。')
        kinds = {results[x]['kind'] for x in support}
        if claim.get('kind') == 'clinical_prediction_increment':
            needed = {'validated_discrimination', 'validated_calibration', 'validated_net_benefit'}
            if not needed.issubset(kinds) or not _text(claim.get('validation_design')):
                raise ValueError('临床预测增益需要实际验证、判别、校准和效用结果，LRT不足。')
        elif claim.get('kind') == 'synergy':
            if 'interaction_p' not in kinds or claim.get('scale') not in {'additive', 'multiplicative'} or not _text(claim.get('interpretation')):
                raise ValueError('协同主张需要对应尺度的专门交互证据，联合HR不足。')
        else:
            raise ValueError('不支持的额外主张类型。')
        finding = review.get('claims', {}).get(claim['id'], {})
        evidence = finding.get('evidence')
        if finding.get('status') != 'PASS' or not isinstance(evidence, list) or not evidence:
            raise ValueError('额外主张缺逐项独立实质证据。')
        for item in evidence:
            if not isinstance(item, dict) or not _text(item.get('source')) or item['source'] not in manifest or not all(_text(item.get(k)) for k in ('location', 'observation')):
                raise ValueError('主张审查证据缺来源、位置或观察。')


def check_result_ledger(project):
    project = Path(project).resolve()
    path = _safe(project, LEDGER)
    ledger = _read(path)
    if not isinstance(ledger, dict) or ledger.get('version') != 1:
        raise ValueError('结果数字账本版本必须为1。')
    manifest = {LEDGER: _sha(path)}
    sources = {}
    source_rows = ledger.get('sources')
    if not isinstance(source_rows, list) or not source_rows:
        raise ValueError('账本缺聚合源表。')
    for source in source_rows:
        if not isinstance(source, dict) or not _text(source.get('id')) or source['id'] in sources:
            raise ValueError('来源id缺失或重复。')
        relative = source.get('path')
        file = _safe(project, relative)
        if not relative.replace('\\', '/').startswith('结果/') or file.suffix.lower() != '.csv' or source.get('data_level') != 'aggregate':
            raise ValueError('仅允许结果目录的明确聚合CSV。')
        digest = _sha(file)
        if source.get('sha256') != digest:
            raise ValueError('聚合源表SHA改变，旧账本失效。')
        with file.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            columns = reader.fieldnames or []
            rows = list(reader)
        if not rows or not columns or len(columns) != len(set(columns)) or 'eid' in columns or any(None in row or any(v is None for v in row.values()) for row in rows):
            raise ValueError('聚合源表为空、列重复、字段错位或含个体主键。')
        sources[source['id']] = (rows, columns)
        manifest[relative] = digest
    entries = ledger.get('results')
    if not isinstance(entries, list) or not entries:
        raise ValueError('账本无实际结果。')
    results = {}
    for entry in entries:
        if not isinstance(entry, dict) or any(not _text(entry.get(k)) for k in ('id', 'model_id', 'estimand', 'unit', 'population_id')) or entry['id'] in results:
            raise ValueError('结果缺编号、模型、目标量、单位或人群，或编号重复。')
        kind = entry.get('kind')
        if kind not in KINDS:
            raise ValueError('结果统计类型无效。')
        if kind in {'risk', 'risk_difference'}:
            if entry.get('risk_target') not in {'cumulative_incidence', 'net_risk'} or _number(entry.get('time_horizon_years')) <= 0:
                raise ValueError('风险须明确目标是实际累计发生还是净风险，并指定时间窗。')
            if entry.get('risk_target') == 'cumulative_incidence' and entry.get('competing_event_handling') not in {'death_competing', 'no_competing_event_with_evidence'}:
                raise ValueError('实际累计发生风险须明确竞争事件处理，不能用净风险冒充。')
        refs = entry.get('values')
        required = {'estimate'}
        if kind not in {'p', 'interaction_p', 'count'}:
            required |= {'n', 'events'}
        if kind in {'hr', 'risk', 'risk_difference'}:
            required |= {'lower', 'upper'}
        if not isinstance(refs, dict) or not required.issubset(refs) or not set(refs).issubset({'estimate', 'lower', 'upper', 'p', 'n', 'events'}) or (('lower' in refs) != ('upper' in refs)):
            raise ValueError('效应、区间、P及人数等数字定位不完整。')
        values = {role: _cell(reference, sources, role) for role, reference in refs.items()}
        _validate_numbers(kind, values, entry['unit'])
        results[entry['id']] = entry
    _claims(project, ledger, results, manifest)
    return dict(status='MECHANICALLY_VALID', result_count=len(results), input_sha256=manifest,
                semantic_review='PENDING', scientific_acceptance=False,
                note='只核对聚合数字范围、定位与版本；计算正确性、模型适用性及论文主张仍需独立审查。')
