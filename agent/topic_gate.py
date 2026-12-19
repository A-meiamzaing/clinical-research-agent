"""选题论证的证据、版本与独立审查关卡，不替代科学语义审读。"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

TOPIC = '方案/选题论证.json'
REVIEW = '复核/选题论证审查.json'
ROLES = {'confounder', 'effect_modifier', 'mechanism', 'prediction_increment'}
OUTCOMES = {'CONTINUE', 'INSUFFICIENT_EVIDENCE', 'NO_INCREMENT', 'NULL_RESULT', 'TECHNICAL_FAILURE'}
DIMENSIONS = ('clinical_question', 'novelty', 'variable_roles', 'joint_necessity', 'clinical_value')


def _read(path):
    def pairs(values):
        result = {}
        for key, value in values:
            if key in result:
                raise ValueError('选题协议不允许重复JSON键。')
            result[key] = value
        return result
    value = json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=pairs)
    if not isinstance(value, dict):
        raise ValueError('选题协议须为JSON对象。')
    return value


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and not re.search(r'待填写|待补充|\bTBD\b|\[INSERT', value, re.I)


def _file(project, relative, folders):
    if not isinstance(relative, str):
        raise ValueError('选题来源须为明确相对路径。')
    part = Path(relative)
    path = (project / part).resolve()
    if part.is_absolute() or not part.parts or part.parts[0] not in folders or not path.is_relative_to(project):
        raise ValueError('选题来源路径越界或不在公开证据白名单。')
    if any(p.lower() in {'.secrets', '内部数据', '本机异常'} for p in part.parts):
        raise ValueError('不得以凭据或个体数据充当选题公开证据。')
    if not path.is_file() or path.stat().st_size == 0 or path.stat().st_size > 64_000_000:
        raise ValueError('选题来源缺失、为空或超过单文件64MB限制。')
    if path.suffix.lower() not in {'.json', '.md', '.txt', '.xml', '.pdf'}:
        raise ValueError('选题公开证据仅接受文献和元数据文件。')
    return path


def source_manifest(project):
    project = Path(project).resolve()
    topic_file = _file(project, TOPIC, {'方案'})
    topic = _read(topic_file)
    sources = topic.get('sources')
    if not isinstance(sources, list) or not sources:
        raise ValueError('选题缺少已保存的公开源证据。')
    manifest = {TOPIC: _sha(topic_file)}
    ids = set()
    for item in sources:
        if not isinstance(item, dict) or not _text(item.get('id')) or item['id'] in ids:
            raise ValueError('选题证据id缺失或重复。')
        ids.add(item['id'])
        source = _file(project, item.get('path'), {'文献'})
        if item.get('sha256') != _sha(source):
            raise ValueError('选题公开证据SHA256不一致。')
        if not _text(item.get('source_type')) or not _text(item.get('reading_level')) or item['source_type'] not in {'public_literature', 'public_field_metadata'} or item['reading_level'] not in {'metadata', 'abstract', 'full_text'}:
            raise ValueError('选题来源类型或实际阅读层级缺失。')
        if not isinstance(item.get('url'), str) or not item['url'].startswith('https://'):
            raise ValueError('公开来源缺少可核实HTTPS链接。')
        manifest[item['path']] = item['sha256']
    return manifest


def _validate_topic(topic):
    if type(topic.get('schema_version')) is not int or topic['schema_version'] != 1 or topic.get('status') != 'READY':
        raise ValueError('选题论证须为真实READY产物，不能使用PENDING骨架。')
    authors = topic.get('producer_context_ids')
    if not isinstance(authors, list) or not authors or any(not _text(v) for v in authors) or len(set(authors)) != len(authors):
        raise ValueError('选题缺少明确且不重复的作者上下文。')
    if not _text(topic.get('clinical_question')) or not _text(topic.get('objective_type')) or topic['objective_type'] not in {'association', 'prediction', 'heterogeneity', 'mechanism_bridge'}:
        raise ValueError('必须明确一个临床问题及研究目标。')
    sources = {s['id']: s for s in topic['sources']}

    def refs(value):
        if not isinstance(value, list) or not value or any(not _text(v) or v not in sources for v in value):
            raise ValueError('选题论断未绑定有效的公开来源id。')

    exposure = topic.get('primary_exposure')
    if not isinstance(exposure, dict) or any(not _text(exposure.get(k)) for k in ('id', 'definition', 'measurement_time')):
        raise ValueError('选题必须恰有一个明确主暴露对象。')
    refs(exposure.get('evidence_ids'))
    outcome = topic.get('outcome')
    if not isinstance(outcome, dict) or any(not _text(outcome.get(k)) for k in ('definition', 'time_zero', 'horizon')):
        raise ValueError('结局、时间零点和时间窗必须明确。')
    for section, keys in [('gap', ('description',)), ('clinical_value', ('question_answered', 'decision_implication', 'prespecified_criteria'))]:
        value = topic.get(section)
        if not isinstance(value, dict) or any(not _text(value.get(k)) for k in keys):
            raise ValueError('选题缺少具体缺口或预设实质价值标准。')
        refs(value.get('evidence_ids'))
    studies = topic.get('nearest_studies')
    if not isinstance(studies, list) or not studies:
        raise ValueError('缺少最近似原始研究的具体比较。')
    for study in studies:
        if not isinstance(study, dict) or any(not _text(study.get(k)) for k in ('existing_answer', 'remaining_gap')):
            raise ValueError('最近似研究缺少已知答案与真实剩余缺口。')
        refs([study.get('source_id')])
        if sources[study['source_id']]['source_type'] != 'public_literature':
            raise ValueError('字段字典不能代替最近似研究。')
    if not any(sources[s['source_id']]['reading_level'] == 'full_text' for s in studies):
        raise ValueError('最近似研究至少有一份实际取得的全文；仅摘要不能确认独立增量。')
    variables = topic.get('extra_variables')
    if not isinstance(variables, list):
        raise ValueError('额外变量须逐项登记，未使用时明确空列表。')
    ids = {exposure['id']}
    extra_ids = set()
    for variable in variables:
        if not isinstance(variable, dict) or any(not _text(variable.get(k)) for k in ('id', 'definition', 'rationale', 'role')) or variable['role'] not in ROLES:
            raise ValueError('额外变量缺少明确定义、角色或采用理由。')
        if variable['id'] in ids:
            raise ValueError('变量id重复，不能把主暴露重新包装成新增指标。')
        ids.add(variable['id']); extra_ids.add(variable['id'])
        refs(variable.get('evidence_ids'))
    if not _text(topic.get('mainline')) or topic['mainline'] not in {'single', 'joint'}:
        raise ValueError('须明确单主暴露或联合主线。')
    joint = topic.get('joint_rationale')
    if topic['mainline'] == 'joint':
        if not isinstance(joint, dict) or any(not _text(joint.get(k)) for k in ('single_marker_insufficiency', 'falsifiable_hypothesis', 'failure_condition')):
            raise ValueError('联合主线必须说明单指标不足、可证伪联合假设与失败标准。')
        partners = joint.get('joint_variable_ids')
        if not isinstance(partners, list) or not partners or any(not _text(v) for v in partners) or len(set(partners)) != len(partners) or not set(partners).issubset(extra_ids):
            raise ValueError('联合主线没有对应已说明角色的额外变量。')
        refs(joint.get('evidence_ids'))
    elif joint not in (None, {}):
        raise ValueError('单主暴露不能暗藏未经审查的联合主线。')
    return authors


def check_topic(project):
    project = Path(project).resolve()
    manifest = source_manifest(project)
    topic = _read(project / TOPIC)
    authors = _validate_topic(topic)
    review_path = _file(project, REVIEW, {'复核'})
    review = _read(review_path)
    if type(review.get('schema_version')) is not int or review['schema_version'] != 1:
        raise ValueError('选题审查协议版本须为1。')
    if review.get('verdict') != 'PASS' or review.get('role') != 'independent_review' or review.get('outcome_class') != 'CONTINUE':
        if not _text(review.get('outcome_class')) or review['outcome_class'] not in OUTCOMES:
            raise ValueError('选题判定缺少明确的证据不足、无增量、阴性或技术失败分类。')
        raise ValueError('选题未获有依据的继续决定。')
    if not _text(review.get('reviewer')) or not _text(review.get('context_id')) or review['context_id'] in authors or review.get('producer_context_ids') != authors:
        raise ValueError('选题审查者与作者上下文未明确分离。')
    try:
        reviewed = datetime.fromisoformat(review.get('reviewed_at', ''))
    except (ValueError, TypeError):
        raise ValueError('选题审查时间无效。') from None
    if reviewed.tzinfo is None or reviewed > datetime.now(timezone.utc):
        raise ValueError('选题审查须有真实带时区的过去时间。')
    if review.get('input_sha256') != manifest:
        raise ValueError('选题或源证据已改变，旧审查失效。')
    if review.get('findings') != []:
        raise ValueError('选题PASS必须明确没有未解决问题。')
    trace = review.get('harness_trace')
    if not isinstance(trace, dict):
        raise ValueError('缺少实际独立审查调用凭据。')
    trace_path = _file(project, trace.get('path'), {'复核'})
    if trace.get('sha256') != _sha(trace_path):
        raise ValueError('选题审查调用凭据指纹不符。')
    invocation = _read(trace_path)
    if any(invocation.get(k) != review.get(k) for k in ('context_id', 'producer_context_ids', 'input_sha256')) or not _text(invocation.get('provider_response_id')) or not _text(invocation.get('task_id')):
        raise ValueError('调用凭据未绑定实际审查上下文和来源输入。')
    valid_ids = {s['id'] for s in topic['sources']} | {'topic'}
    if not isinstance(review.get('dimensions'), dict):
        raise ValueError('选题审查缺少逐维证据对象。')
    for name in DIMENSIONS:
        value = review.get('dimensions', {}).get(name, {})
        if not isinstance(value, dict) or value.get('status') != 'PASS' or not isinstance(value.get('evidence'), list) or not value['evidence']:
            raise ValueError('选题审查缺少逐维判断及证据：' + name)
        for evidence in value['evidence']:
            if not isinstance(evidence, dict) or not _text(evidence.get('source_id')) or evidence['source_id'] not in valid_ids or any(not _text(evidence.get(k)) for k in ('location', 'observation')):
                raise ValueError('选题审查证据缺来源、位置或实际观察。')
        if name == 'novelty' and not any(e['source_id'] in {s['source_id'] for s in topic['nearest_studies']} for e in value['evidence']):
            raise ValueError('新颖性审查必须定位最近似原始研究，不能只引用自己的论证。')
    return dict(verdict='PASS', outcome_class='CONTINUE', review_file=str(review_path),
                review_sha256=_sha(review_path), input_sha256=manifest,
                context_isolation='REQUIRES_EXTERNAL_HARNESS_TRACE',
                note='仅核验证据结构和版本；真实增量、阅读真实性及身份独立性须由实际审查与外部trace核实。')


def prepare_topic(project, output_dir):
    """只生成PENDING审查材料，不调用模型、不代填PASS。"""
    project, output = Path(project).resolve(), Path(output_dir)
    problems, manifest, authors = [], {}, []
    try:
        manifest = source_manifest(project)
        authors = _validate_topic(_read(project / TOPIC))
    except (ValueError, OSError, KeyError, TypeError) as error:
        problems.append(str(error))
    value = dict(schema_version=1, role='independent_review', verdict='PENDING', outcome_class='INSUFFICIENT_EVIDENCE',
                 reviewer='', context_id='', reviewed_at='', producer_context_ids=authors,
                 input_sha256=manifest, harness_trace={}, input_issues=problems, findings=[],
                 dimensions={k: dict(status='PENDING', evidence=[]) for k in DIMENSIONS},
                 scientific_acceptance=False, model_called=False)
    output.mkdir(parents=True, exist_ok=True)
    path = output / '选题论证审查输入.json'
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
    return dict(verdict='PENDING', review_input=str(path), input_issues=problems, model_called=False)
