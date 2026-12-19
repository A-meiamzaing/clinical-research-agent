"""审阅按未修正后果排序；可选建议不进入强制返工。"""
from agent.core.lite import read,file

DOMAINS={'validity','contribution','traceability','completeness','readability'}


def enabled(project):
    return read(file(project,'方案/研究简表.json')).get('review_policy_version',0)==2


def _text(value):
    return isinstance(value,str) and bool(value.strip()) and value.strip().upper() not in {'PENDING','TODO','TBD'}


def accepted(item):
    """已核查且可接受的局限不等于未完成，也不冒称没有局限。"""
    return item.get('status') == 'PASS' or (
        item.get('status') == 'REVIEWED_ACCEPTABLE' and _text(item.get('reason')))


def check(project,review):
    if not enabled(project): return
    overview=review.get('review_focus',{})
    for key in ('main_judgment',):
        if not _text(overview.get(key)):
            raise ValueError('审阅须先给整体判断、剩余实质风险和结束/返工理由。')
    items=review.get('findings',[])
    causes=set()
    for item in items:
        if item.get('severity')!='blocking':
            raise ValueError('不影响验收的意见放advisory_notes，不进入逐条返工。')
        if item.get('impact_domain') is not None and item.get('impact_domain') not in DOMAINS:
            raise ValueError('阻断须对应结论、贡献、溯源、完整性或实质可读性。')
        if not _text(item.get('if_unchanged') or item.get('impact')) or not _text(item.get('minimum_fix') or item.get('requested_action')):
            raise ValueError('阻断须说明不修改的后果和最小修复。')
        if _text(item.get('root_cause')):
            cause=' '.join(item['root_cause'].lower().split())
            if cause in causes:
                raise ValueError('同一根因须合并，列出全部受影响位置，不重复计错误。')
            causes.add(cause)
    notes=review.get('advisory_notes')
    if not isinstance(notes,list):
        raise ValueError('可选建议须单列advisory_notes，允许空。')
    for note in notes:
        if not isinstance(note,dict) or any(not _text(note.get(k)) for k in ('topic','suggestion','why_nonblocking')):
            raise ValueError('可选建议须说明为何不阻断。')
    if review.get('verdict')=='REVISE' and not items:
        raise ValueError('只有可选建议不能要求返工。')
    # 不限制真错误数量；后续新发现的实质问题仍可阻断，但须说明新证据。
    from agent.review.review_discussion import paths
    phase=review.get('phase')
    if phase in {'results','delivery'}:
        original,_=paths(project,phase)
        if original.is_file():
            known={i['id'] for i in read(original).get('findings',[])}
            for item in items:
                if item.get('id') not in known and not _text(item.get('new_evidence_reason')):
                    raise ValueError('定向复核新增阻断须说明新证据，不能无理由扩大范围。')


def instructions():
    return ('审阅主要精力用于文章问题、论证结构、段落推进、内容充分性、结果意义和读者价值。'
            '代码只核主暴露/结局、纳排、时间零点/随访、单位/参照、连接及缺失、主模型和实际结果对应。'
            '不按代码写法、函数/循环偏好、注释长度或10%原稿改写比例要求科研返工；'
            '无影响的代码整理只进可选建议，关键科学定义错误仍须修。'
            '交付前还须实读首选期刊最近几个月同领域或关键主题的原始研究，核读者问题、证据工作量、写法与本稿适配；'
            '不要求该刊已发表相同具体问题。创新另按全领域文献、重要未知与可区分证据判断，'
            '未研究亚组、跨病种关联和阶段差异须解释为何改变认识，不能仅以换标签或一次零检索宣布创新。'
            '选一个最合适期刊并与备选比较，不能只凭分区/影响因子推荐。'
            '先判断整篇主线/结论可信度/证据闭合，再列必须解决的根因；不得逐句找可优化点凑问题。'
            'review_focus须main_judgment；其余整体判断字段可选，避免重复填表。'
            'findings只放必须修复项，severity=blocking；原source/location/observation/impact/requested_action足够，'
            '用影响和最小动作说明实质后果。impact_domain/if_unchanged/minimum_fix/verification/root_cause均可选，'
            '不要为填写同义字段重复写同一问题。'
            '同根因合并多处影响；不限制真实重大问题数，不因偏好或方法更高级而阻断。'
            '轻微措辞/孤行/颜色/可选扩展单列advisory_notes(topic/suggestion/why_nonblocking)，'
            '无需逐条回应、不触发R重跑、不妨碍PASS。无重大问题直接通过，不强制提出建议。'
            '各checks/writing_review/scientific_reasoning_review/research_quality_review允许'
            'REVIEWED_ACCEPTABLE并用reason说明可接受的局限，仍附真实evidence；'
            '不是要求每个维度完美，不把缺少可选机制验证或更高级模型当必改。'
            '结果可信、主张有界且文件可读完整即可PASS；允许先交付再做后续版本。'
            '定向复核只检查原问题及修订影响；新阻断说明new_evidence_reason。')
