"""两次集中审阅内部的意见回应与一次复核；作者不能自行关闭阻断。"""
from pathlib import Path
from datetime import datetime, timezone
import math

from agent.core.lite import read, sha, write, file

RULES = '规范/选题上下文与意见协商.md'
CATEGORIES = {'scientific_error', 'evidence_gap', 'expression', 'suggestion'}
ACTIONS = {'ACCEPT', 'PARTIAL', 'DECLINE'}
RESOLUTIONS = {'FIXED', 'CLARIFIED', 'WITHDRAWN', 'DEFERRED', 'UNRESOLVED', 'ACCEPTED_LIMITATION'}


def enabled(project):
    version = read(file(project, '方案/研究简表.json')).get('review_policy_version', 0)
    if type(version) is not int or version not in {0, 1, 2}:
        raise ValueError('意见协商策略版本须为0、1或2。')
    return version in {1,2}


def paths(project, phase):
    if phase not in {'results', 'delivery'}:
        raise ValueError('意见协商只属于现有两次集中审阅。')
    from agent.delivery.revisions import review_id
    revision = review_id(project, phase)
    base = Path(project) / '内部运行/意见协商' / phase
    if revision:
        base = base / revision
    suffix = '_' + revision if revision else ''
    return base / '初次意见.json', Path(project) / ('复核/意见回应_' + phase + suffix + '.json')


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _evidence(items, expected):
    if not isinstance(items, list) or not items:
        raise ValueError('回应/复核须提供可定位证据。')
    for item in items:
        if not isinstance(item, dict) or item.get('source') not in expected or any(
                not _text(item.get(k)) for k in ('location', 'observation')):
            raise ValueError('回应/复核证据必须属于受审版本并可定位。')


def findings(review):
    items = review.get('findings')
    if not isinstance(items, list):
        raise ValueError('新版审阅须明确列出findings，允许空列表。')
    ids = set()
    for item in items:
        if not isinstance(item, dict) or not _text(item.get('id')) or item['id'] in ids:
            raise ValueError('审阅意见须有唯一编号。')
        ids.add(item['id'])
        if item.get('category') not in CATEGORIES or item.get('severity') not in {'blocking', 'nonblocking'}:
            raise ValueError('审阅意见须区分错误、缺口、表达、建议及严重性。')
        if any(not _text(item.get(k)) for k in ('source', 'location', 'observation', 'impact', 'requested_action')):
            raise ValueError('意见缺少具体位置、影响或最小解决办法。')
        if item['source'] not in review.get('input_sha256', {}):
            raise ValueError('意见未定位真实受审来源。')
    blocked = review.get('blocking_findings')
    expected = {item['id'] for item in items if item['severity'] == 'blocking'}
    if not isinstance(blocked, list) or set(blocked) != expected or len(blocked) != len(expected):
        raise ValueError('blocking_findings须精确列出阻断意见编号。')
    return items


def prepare(project, phase):
    """在修订前保存原审阅；不生成科学通过，不发起模型或R调用。"""
    if not enabled(project):
        return dict(status='LEGACY_REVIEW_POLICY', models_run=False)
    original, response = paths(project, phase)
    if original.exists():
        initial = read(original)
        value = read(file(project, response.relative_to(project).as_posix()))
        if value.get('initial_review_sha256') != sha(original):
            raise ValueError('初次审阅冻结版本被改写。')
        return dict(status='RESPONSE_PREPARED', response=str(response), reused=True, models_run=False)
    decision = file(project, '复核/集中审阅_' + phase + '.json')
    if response.exists():
        raise FileExistsError('已有意见回应不能覆盖。')
    value = read(decision)
    from agent.review.review_focus import check as check_focus
    check_focus(project,value)
    items = findings(value)
    if not items:
        return dict(status='NO_FINDINGS', models_run=False)
    authors = read(file(project, '方案/研究简表.json')).get('producer_context_ids', [])
    if (value.get('phase') != phase or value.get('role') != 'independent_review'
            or not authors or value.get('producer_context_ids') != authors
            or not _text(value.get('context_id')) or value['context_id'] in authors
            or not _text(value.get('reviewer')) or not _text(value.get('harness_trace'))):
        raise ValueError('须先有真实独立审阅，作者不能创建自己的审阅意见。')
    try:
        stamp = datetime.fromisoformat(value.get('reviewed_at', ''))
    except (TypeError, ValueError):
        raise ValueError('初次审阅缺少有效时间。') from None
    if stamp.tzinfo is None or stamp > datetime.now(timezone.utc):
        raise ValueError('初次审阅时间无效。')
    # 定位原只读快照，允许作者已经修改工作副本，仍不得倒填原始意见。
    import hashlib
    import json
    digest = hashlib.sha256(json.dumps(value['input_sha256'], sort_keys=True).encode()).hexdigest()
    packet = file(project, '内部运行/集中审阅/' + phase + '/' + digest + '/任务.json')
    saved = read(packet)
    if saved.get('input_sha256') != value['input_sha256']:
        raise ValueError('初次意见与原审阅任务版本不符。')
    for name, fingerprint in saved.get('snapshot_sha256', {}).items():
        if sha(file(packet.parent / 'snapshot', name)) != fingerprint:
            raise ValueError('原受审快照被改写。')
    original.parent.mkdir(parents=True, exist_ok=True)
    with original.open('xb') as stream:
        stream.write(decision.read_bytes())
    reply = dict(version=1, phase=phase, round=1, author_context_ids=authors,
                 initial_review_sha256=sha(original), responses=[dict(
                     finding_id=item['id'], action='PENDING', reason='', evidence=[],
                     rerun=dict(required=False, affected_blocks=[], estimated_minutes=0, reason='')) for item in items])
    # 回复草稿可以编辑；原始意见和原快照不得覆盖。
    write(response, reply)
    return dict(status='RESPONSE_PREPARED', response=str(response), reused=False,
                models_run=False, scientific_acceptance=False)


def response_check(project, phase, expected):
    original, response = paths(project, phase)
    initial = read(file(project, original.relative_to(project).as_posix()))
    reply = read(file(project, response.relative_to(project).as_posix()))
    items = findings(initial)
    authors = read(file(project, '方案/研究简表.json')).get('producer_context_ids', [])
    if (reply.get('version') != 1 or type(reply.get('round')) is not int or reply['round'] != 1
            or reply.get('phase') != phase or reply.get('initial_review_sha256') != sha(original)
            or not authors or reply.get('author_context_ids') != authors
            or initial.get('context_id') in authors):
        raise ValueError('意见回应须绑定初次审阅、当前作者和唯一一轮，不能自行续轮。')
    responses = reply.get('responses')
    if not isinstance(responses, list) or {r.get('finding_id') for r in responses} != {i['id'] for i in items} or len(responses) != len(items):
        raise ValueError('每条意见必须恰有一份回应，不能遗漏或添加。')
    for response_item in responses:
        if response_item.get('action') not in ACTIONS or not _text(response_item.get('reason')):
            raise ValueError('回应须明确采纳、部分采纳或不采纳，并说明理由。')
        _evidence(response_item.get('evidence'), expected)
        rerun = response_item.get('rerun', {})
        minutes, blocks = rerun.get('estimated_minutes'), rerun.get('affected_blocks')
        if (type(rerun.get('required')) is not bool or not isinstance(blocks, list)
                or not all(_text(b) for b in blocks) or len(blocks) != len(set(blocks))
                or type(minutes) not in {int, float} or not math.isfinite(minutes) or minutes < 0
                or not _text(rerun.get('reason'))):
            raise ValueError('回应须说明是否重跑、受影响块、预计时间及理由。')
        if rerun['required'] and (not blocks or minutes <= 0):
            raise ValueError('新增计算须有具体块和正数预算。')
        if not rerun['required'] and (blocks or minutes != 0):
            raise ValueError('无需重跑时不能登记计算块或预算。')
        if rerun['required']:
            plan = Path(project) / '方案/R执行计划.json'
            if not plan.is_file() or not set(blocks) <= {b['id'] for b in read(plan)['blocks']}:
                raise ValueError('新增计算须对应现有R执行计划块；本检查不启动计算。')
    return dict(status='RESPONSE_CHECKED', initial=initial, response=reply,
                response_sha256=sha(response), initial_review_sha256=sha(original),
                models_run=False, scientific_acceptance=False)


def check_final(project, phase, review, expected):
    if not enabled(project):
        return
    from agent.review.review_focus import check as check_focus
    check_focus(project,review)
    current = findings(review)
    original, response = paths(project, phase)
    if not original.exists():
        if response.exists() or review.get('discussion_review'):
            raise ValueError('不能缺失原始意见而自行宣布讨论完成。')
        if any(item['severity'] == 'blocking' for item in current):
            raise ValueError('尚有实质阻断。')
        return
    checked = response_check(project, phase, expected)
    conclusion = review.get('discussion_review', {})
    if any(conclusion.get(k) != checked[k] for k in ('response_sha256', 'initial_review_sha256')):
        raise ValueError('独立复核未绑定当前作者回应与初次意见。')
    decisions = conclusion.get('findings')
    items = {i['id']: i for i in checked['initial']['findings']}
    if not isinstance(decisions, list) or len(decisions) != len(items) or {d.get('finding_id') for d in decisions} != set(items):
        raise ValueError('独立复核须逐条处置原意见。')
    replies = {r['finding_id']: r for r in checked['response']['responses']}
    for decision in decisions:
        ident, resolution = decision['finding_id'], decision.get('resolution')
        if resolution not in RESOLUTIONS or not _text(decision.get('reason')):
            raise ValueError('独立复核须明确修复、澄清、撤回、保留或未解决及理由。')
        _evidence(decision.get('evidence'), expected)
        if resolution == 'ACCEPTED_LIMITATION':
            from agent.review.review_focus import enabled as focus_enabled
            if not focus_enabled(project) or items[ident]['category'] not in {'evidence_gap', 'suggestion'}:
                raise ValueError('可接受局限限独立复核后的非事实错误；科学错误不能保留通过。')
        if resolution == 'UNRESOLVED' or resolution == 'DEFERRED' and items[ident]['severity'] == 'blocking':
            raise ValueError('实质问题未解决，预算用尽或意见一致都不能通过。')
        if resolution == 'FIXED' and replies[ident]['action'] == 'DECLINE':
            raise ValueError('不采纳不能登记为已修复；须独立确认澄清或撤回。')


def recheck_packet(project, phase, expected, current_packet):
    """即使科学输入未变，也向独立复核提供本轮实际回应的冻结副本。"""
    if not enabled(project):
        return {}
    original, response = paths(project, phase)
    if not original.is_file():
        return {}
    draft = read(file(project, response.relative_to(project).as_posix()))
    if any(item.get('action') == 'PENDING' for item in draft.get('responses', [])):
        return dict(discussion_status='AWAITING_AUTHOR_RESPONSE', response=str(response))
    checked = response_check(project, phase, expected)
    import hashlib
    import json
    digest = hashlib.sha256(json.dumps(dict(inputs=expected, response=checked['response_sha256'],
        initial=checked['initial_review_sha256']), sort_keys=True).encode()).hexdigest()
    path = original.parent / '复核' / digest / '任务.json'
    value = dict(role='independent_review', phase=phase, input_sha256=expected,
        source_packet=str(Path(current_packet).relative_to(project)), source_packet_sha256=sha(current_packet),
        initial_review=checked['initial'], author_response=checked['response'],
        initial_review_sha256=checked['initial_review_sha256'], response_sha256=checked['response_sha256'],
        instructions=instructions(), scientific_acceptance=False)
    from agent.review.review_focus import enabled as focus_enabled,instructions as focus_instructions
    if focus_enabled(project): value['instructions'] += focus_instructions()
    if path.exists():
        if read(path) != value:
            raise ValueError('意见复核任务快照被改写。')
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('x', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
    return dict(discussion_status='AWAITING_INDEPENDENT_RECHECK', discussion_packet=str(path))


def instructions():
    return ('每条findings须id/category(scientific_error/evidence_gap/expression/suggestion)/'
            'severity(blocking/nonblocking)/source/location/observation/impact/requested_action；'
            'blocking_findings只列阻断id。必改意见需要回应，可选建议无需回应或改动。'
            '有意见时先review-response冻结原审阅，作者一次ACCEPT/PARTIAL/DECLINE并附证据和计算预算。'
            '独立审阅者一次定向复核，在discussion_review绑定初次意见与回应sha256，'
            '逐条给FIXED/CLARIFIED/WITHDRAWN/DEFERRED/UNRESOLVED及证据；策略2可用ACCEPTED_LIMITATION'
            '接纳有证据界定且不影响主要结论的证据局限，不用于错误数字或科学错误。'
            '作者不能关闭自己的阻断；未解决实质问题不因轮次上限通过，不新增第三次集中审阅。')
