"""写作证据布局：绑定实际聚合结果，不自动判断贡献或按P值排序。"""
from pathlib import Path
import csv
import hashlib
import json

LAYOUT = '方案/证据布局.json'
REVIEW_ITEMS = ('primary_display_matches_claim', 'abstract_priority_and_clarity',
                'discussion_comparison_and_boundaries')
MATURE_REVIEW_ITEMS = ('contribution_and_peer_increment', 'paragraph_progression_and_redundancy',
                       'factual_consistency_after_edit')
FACT_CHECK_TARGETS = {'population', 'outcome', 'time_window', 'measure', 'unit',
                      'reference', 'uncertainty', 'citations'}
GUIDANCE = (
    '写正文前先按研究问题和证据可信度形成证据布局，不能按P值挑结果。'
    '主要论点须有正文主分析图或表承载，文字仅提关键比较，避免逐格重复数据。'
    '摘要在正文和图表稳定后定稿，先问题与贡献、关键设计、主要估计及区间、'
    '一项最有信息量的支持结果、适用边界；避免堆每单位/每IQR/全部分位数字和无关亚组。'
    'Discussion先回答新增知识，再与最直接文献比较尺度、人群、时序和结局，'
    '随后解释机制、替代解释和影响结论的局限。无交互不等于机制证据。'
    '必要事实、阴性和影响结论的不确定性保留，不能把关联改成因果。'
)


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def enabled(project):
    value = read(Path(project) / '方案/研究简表.json').get('writing_policy_version', 1)
    if type(value) is not int or value not in (1, 2):
        raise ValueError('writing_policy_version须为1或2。')
    if mature_enabled(project) and value != 2:
        raise ValueError('research_quality_version=1的写作须同时采用writing_policy_version=2。')
    return value == 2


def _text(value):
    return (isinstance(value, str) and bool(value.strip()) and
            not any(marker in value for marker in ('待填写', '待补充', '[INSERT', 'TBD')))


def mature_enabled(project):
    from agent.review.evidence_sufficiency import enabled as quality_enabled
    return quality_enabled(project)


def review_items(project):
    return REVIEW_ITEMS + MATURE_REVIEW_ITEMS if mature_enabled(project) else REVIEW_ITEMS


def _ids(value, known, label, required=False):
    if (not isinstance(value, list) or any(not _text(item) for item in value) or
            len(value) != len(set(value)) or not set(value).issubset(known) or required and not value):
        raise ValueError('写作规划的' + label + '为空、重复或无来源。')
    return set(value)


def _peer_check(project):
    from agent.literature.peer_reference import check as check_peers
    return check_peers(project)


def _check_narrative(project, value, claim_ids, primary):
    peers = _peer_check(project)
    peer_ids = set(peers['card_ids'])
    narrative = value.get('narrative', {})
    if not isinstance(narrative, dict) or any(not _text(narrative.get(k)) for k in
            ('contribution', 'peer_increment')):
        raise ValueError('全文须明确一句贡献及相对同行的增量。')
    _ids(narrative.get('peer_card_ids'), peer_ids, '贡献同行卡片', required=True)
    sections = value.get('sections')
    if not isinstance(sections, list) or any(not isinstance(item, dict) for item in sections):
        raise ValueError('须先明确章节任务。')
    section_ids = [item.get('id') for item in sections]
    if (any(not _text(item) for item in section_ids) or len(section_ids) != len(set(section_ids)) or
            not {'introduction', 'results', 'discussion'}.issubset(section_ids) or
            any(not _text(item.get('task')) for item in sections)):
        raise ValueError('引言、结果和讨论须有独立的章节任务。')
    paragraphs = value.get('paragraphs')
    if not isinstance(paragraphs, list) or not paragraphs:
        raise ValueError('须明确段落任务，而非直接全篇润色。')
    paragraph_ids, used_claims, used_sections = set(), set(), set()
    roles = {section: set() for section in section_ids}
    primary_presented = False
    for paragraph in paragraphs:
        if not isinstance(paragraph, dict) or any(not _text(paragraph.get(k)) for k in
                ('id', 'section', 'question', 'topic_sentence', 'interpretation', 'transition')):
            raise ValueError('段落须明确问题、主题句、解释及衔接。')
        if paragraph['id'] in paragraph_ids or paragraph['section'] not in section_ids:
            raise ValueError('段落ID重复或没有对应章节。')
        paragraph_ids.add(paragraph['id'])
        local_claims = _ids(paragraph.get('claim_ids'), claim_ids, '段落研究论点')
        local_peers = _ids(paragraph.get('peer_card_ids'), peer_ids, '段落同行卡片')
        if not local_claims and not local_peers:
            raise ValueError('段落必须绑定实际结果论点或同行证据。')
        functions = paragraph.get('functions')
        if (not isinstance(functions, list) or not functions or
                any(not _text(role) for role in functions) or len(set(functions)) != len(functions)):
            raise ValueError('段落须明确论证任务functions。')
        section = paragraph['section']
        if section == 'results' and not local_claims:
            raise ValueError('结果段不能只有外部同行材料而无本研究结果。')
        if section == 'introduction' and 'gap' in functions and not local_peers:
            raise ValueError('引言缺口段须绑定实际同行卡片。')
        if section == 'discussion' and 'comparison' in functions and not local_peers:
            raise ValueError('讨论比较段须绑定实际同行卡片。')
        if section == 'results' and 'main_result' in functions and primary in local_claims:
            primary_presented = True
        used_claims.update(local_claims)
        used_sections.add(section)
        roles[section].update(functions)
    required = {'introduction': {'context', 'gap', 'objective'},
                'results': {'main_result'},
                'discussion': {'contribution', 'comparison', 'limitations'}}
    if (not primary_presented or set(section_ids) != used_sections or used_claims != claim_ids or
            any(not functions.issubset(roles[section]) for section, functions in required.items())):
        raise ValueError('章节/段落任务有缺口，或主要及其他论点没有实际段落承载。')
    process = value.get('writing_process', {})
    if (not isinstance(process, dict) or
            process.get('sequence') != ['structure', 'language', 'abstract', 'fact_check']):
        raise ValueError('写作须先结构后语言、最后摘要与事实回核。')
    _ids(process.get('fact_check_targets'), FACT_CHECK_TARGETS, '事实回核项目', required=True)
    if set(process['fact_check_targets']) != FACT_CHECK_TARGETS:
        raise ValueError('事实回核须覆盖人群、结局、时窗、估计量、单位、参照、区间及引用。')
    return peers['sources']


def _file(project, relative, suffix):
    if not isinstance(relative, str) or Path(relative).is_absolute() or '..' in Path(relative).parts:
        raise ValueError('布局来源须为项目内明确相对路径。')
    path = (project / relative).resolve()
    if not path.is_relative_to(project) or not path.is_file() or path.suffix != suffix:
        raise ValueError('布局来源不存在、类型错误或越界：' + relative)
    return path


def check(project, delivery=False):
    project = Path(project).resolve()
    if not enabled(project):
        return {'status': 'LEGACY_POLICY', 'scientific_acceptance': False}
    path = _file(project, LAYOUT, '.json')
    value = read(path)
    if value.get('version') != 1:
        raise ValueError('证据布局须version=1。')
    claims, displays = value.get('claims'), value.get('displays')
    if not isinstance(claims, list) or not claims or not isinstance(displays, list) or not displays:
        raise ValueError('证据布局缺少论点或图表。')
    ids, source_hashes = set(), {}
    for claim in claims:
        if not isinstance(claim, dict) or any(not _text(claim.get(k)) for k in
                ('id', 'question', 'claim', 'population', 'measure', 'unit', 'reference')):
            raise ValueError('论点须明确问题、结论、人群、估计量、单位和参照。')
        if claim['id'] in ids:
            raise ValueError('论点ID重复。')
        ids.add(claim['id'])
        source = claim.get('source', {})
        if not isinstance(source, dict) or not str(source.get('path', '')).startswith('结果/'):
            raise ValueError('论点须绑定结果目录中的聚合CSV。')
        result = _file(project, source.get('path'), '.csv')
        actual = hashlib.sha256(result.read_bytes()).hexdigest()
        if source.get('sha256') != actual:
            raise ValueError('布局绑定的结果版本已改变：' + source['path'])
        selector = source.get('selector')
        if not isinstance(selector, dict) or not selector or any(
                not _text(k) or not _text(v) for k, v in selector.items()):
            raise ValueError('每个论点须有明确CSV行选择条件。')
        with result.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            fields = reader.fieldnames or []
            if 'eid' in fields or len(fields) != len(set(fields)) or not set(selector).issubset(fields):
                raise ValueError('布局来源非聚合结果或选择字段不存在。')
            rows = [r for r in reader if all(r.get(k) == v for k, v in selector.items())]
        if len(rows) != 1:
            raise ValueError('论点来源必须定位唯一结果行。')
        # 已有结果提供语义字段时必须逐项相同，不能用另一单位或参照包装。
        for key in ('population', 'measure', 'unit', 'reference'):
            if key in fields and rows[0][key] != claim[key]:
                raise ValueError('论点与来源语义字段不同：' + key)
        source_hashes[source['path']] = actual
    primary = value.get('primary_claim_id')
    if primary not in ids:
        raise ValueError('缺少明确的主要论点。')
    display_ids, main_primary = set(), False
    for display in displays:
        if not isinstance(display, dict) or any(not _text(display.get(k)) for k in
                ('id', 'kind', 'placement', 'role', 'section', 'caption', 'output')):
            raise ValueError('图表须明确编号、类型、主辅位置、证据角色、段落与图注。')
        if display['id'] in display_ids:
            raise ValueError('图表ID重复。')
        display_ids.add(display['id'])
        linked = display.get('claim_ids')
        if (display['kind'] not in ('figure', 'table') or display['placement'] not in ('main', 'supplement')
                or not isinstance(linked, list) or not linked or not set(linked).issubset(ids)):
            raise ValueError('图表位置、类型或论点绑定无效。')
        if not display['output'].startswith('交付/') or '..' in Path(display['output']).parts:
            raise ValueError('图表输出须定位交付内的明确文件。')
        if delivery:
            suffix = '.tiff' if display['kind'] == 'figure' else '.docx'
            _file(project, display['output'], suffix)
        if (display['placement'] == 'main' and display['role'] == 'primary_analysis'
                and primary in linked):
            main_primary = True
    if not main_primary:
        raise ValueError('主要论点必须绑定正文主分析图或表。')
    abstract = value.get('abstract', {})
    selected = abstract.get('claim_ids', [])
    if (not isinstance(selected, list) or not selected or selected[0] != primary
            or len(selected) != len(set(selected)) or not set(selected).issubset(ids)
            or any(not _text(abstract.get(k)) for k in ('primary_scale', 'ordering_reason', 'conclusion_boundary'))):
        raise ValueError('摘要须主要论点优先，明确主尺度、排序理由与结论边界。')
    primary_claim = next(claim for claim in claims if claim['id'] == primary)
    if abstract['primary_scale'] != primary_claim['unit']:
        raise ValueError('摘要主尺度须与主要论点的单位一致。')
    discussion = value.get('discussion', {})
    if any(not _text(discussion.get(k)) for k in
            ('new_information', 'nearest_literature_comparison', 'alternative_explanations', 'limitations')):
        raise ValueError('Discussion须先新增信息、直接文献比较，再替代解释和局限。')
    sources = {LAYOUT: hashlib.sha256(path.read_bytes()).hexdigest(), **source_hashes}
    if mature_enabled(project):
        sources.update(_check_narrative(project, value, ids, primary))
    return {'status': 'LAYOUT_BOUND', 'primary_claim_id': primary,
            'primary_source': dict(primary_claim['source']), 'sources': sources,
            'source_sha256': source_hashes, 'scientific_acceptance': False,
            'semantic_review_required': list(review_items(project))}


def review_instructions(project=None):
    items = review_items(project) if project is not None else REVIEW_ITEMS
    guidance = GUIDANCE
    if project is not None and mature_enabled(project):
        guidance += ('核对全文贡献和同行增量是否一致，章节与段落是否围绕问题推进、避免重复；'
                     '结构先于语言，摘要最后定稿，润色后逐项回核人群/结局/时窗/尺度/参照/区间/引用。'
                     '机器检查不证明论证成熟，须阅读本次全文并给出具体位置和定向修正。')
    return guidance + '交付审阅须在writing_review中对以下项目记录status及可定位evidence：' + ', '.join(items)


def check_review(value, project=None):
    for key in review_items(project) if project is not None else REVIEW_ITEMS:
        item = value.get('writing_review', {}).get(key, {})
        evidence = item.get('evidence')
        from agent.review.review_focus import accepted
        if (not accepted(item) or not isinstance(evidence, list) or not evidence
                or any(not isinstance(e, dict) or any(not _text(e.get(k)) for k in
                       ('source', 'location', 'observation')) for e in evidence)):
            raise ValueError('交付审阅缺少证据布局与写作语义复核：' + key)
