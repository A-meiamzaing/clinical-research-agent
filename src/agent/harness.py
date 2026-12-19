"""模型无关的离线任务协议；不调用模型，不读取科研原始数据。"""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import shutil
import sys
import uuid
from pathlib import Path

PROTOCOL_VERSION = 1
LEGACY_ROLES = ('orchestrator', 'frontier_literature', 'research_architect', 'data_opportunity',
         'methodology_design', 'mechanism_evidence', 'r_execution', 'figure_tables',
         'manuscript_writing', 'independent_review', 'language_review', 'delivery_audit', 'r_code_review')
ROLES = ('orchestrator', 'executor', 'independent_review')
REVIEWERS = {'independent_review', 'language_review', 'r_code_review'}
AUTHOR_FIELDS = {
    'frontier_literature': ('concepts', 'journal_coverage'),
    'research_architect': ('clinical_problem', 'gap', 'nearest_studies', 'innovation_routes',
                           'primary_question', 'validation_plan', 'overlap_with_existing', 'alternative_hypotheses'),
    'data_opportunity': ('fields', 'unavailable_resources', 'r_feasibility_evidence', 'precision_basis'),
    'mechanism_evidence': ('chains', 'discussion_plan'),
}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode('utf-8')).hexdigest()


def _unique_pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('JSON有重复键，不能猜测采用哪一个值。')
        value[key] = item
    return value


def read_json(path):
    path = Path(path)
    if path.stat().st_size > 4_000_000:
        raise ValueError('离线协议文件超出4MB上限。')
    def reject_constant(value):
        raise ValueError('不允许非标准JSON数值：' + value)
    return json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=_unique_pairs,
                      parse_constant=reject_constant)


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def check_response(packet_path, response_path=None):
    """检查身份、版本及证据结构；内容真实性与语义始终留待独立复核。"""
    packet = read_json(packet_path)
    if not isinstance(packet, dict):
        raise ValueError('任务必须是JSON对象。')
    for key in ('task_id', 'role', 'context_id'):
        if not _text(packet.get(key)):
            raise ValueError('任务包缺身份字段：' + key)
    if packet.get('protocol_version') != PROTOCOL_VERSION or packet['role'] not in set(ROLES) | set(LEGACY_ROLES):
        raise ValueError('任务协议版本或角色无效。')
    if (packet.get('role_kind') == 'reviewer') != (packet['role'] in REVIEWERS):
        raise ValueError('任务角色权限与可信角色标识不一致。')
    if packet.get('role_kind') not in {'producer', 'reviewer', 'controller', 'executor'}:
        raise ValueError('任务role_kind无效。')
    if not isinstance(packet.get('producer_context_ids'), list) or any(
            not _text(value) for value in packet['producer_context_ids']):
        raise ValueError('任务缺少明确作者上下文列表。')
    if packet['role'] in REVIEWERS and not packet['producer_context_ids']:
        raise ValueError('独立审查缺少作者上下文来源，不能验证隔离要求。')
    inputs = packet.get('inputs')
    if not isinstance(inputs, dict) or not inputs:
        raise ValueError('任务缺少明确输入。')
    if any(not _text(value) for value in inputs.values()):
        raise ValueError('任务输入必须是具名文本；不能隐式读取路径或个人数据。')
    expected = {key: digest(value) for key, value in inputs.items()}
    if packet.get('input_sha256') != expected:
        raise ValueError('任务输入指纹不匹配，不能沿用旧任务。')
    if response_path is None or not Path(response_path).is_file():
        return dict(status='NOT_RUN', task_id=packet['task_id'], model_called=False,
                    semantic_review='NOT_RUN', scientific_acceptance=False)
    response = read_json(response_path)
    if not isinstance(response, dict):
        raise ValueError('响应必须是JSON对象。')
    issues = []
    for key in ('task_id', 'role', 'context_id', 'input_sha256'):
        if response.get(key) != packet.get(key):
            issues.append('响应身份或输入版本不一致：' + key)
    decision = response.get('status')
    if decision not in {'READY', 'PENDING', 'REVISE', 'REJECT', 'PASS'}:
        issues.append('响应status无效。')
    review = packet['role'] in REVIEWERS
    if decision == 'PASS' and not review:
        issues.append('作者或执行者不能自行判PASS。')
    if decision == 'READY' and review:
        issues.append('审查者应给审查判定，不能用作者READY替代。')
    if review and packet['context_id'] in packet.get('producer_context_ids', []):
        issues.append('审查者与作者上下文相同，不能视为独立审查。')
    evidence = response.get('evidence')
    evidence_ids = set()
    if not isinstance(evidence, list):
        issues.append('缺少evidence列表。')
        evidence = []
    for item in evidence:
        if not isinstance(item, dict) or any(not _text(item.get(k)) for k in
                ('evidence_id', 'source_id', 'location', 'observation')):
            issues.append('证据缺来源、定位或观察内容。')
            continue
        if item['evidence_id'] in evidence_ids:
            issues.append('证据编号重复。')
        evidence_ids.add(item['evidence_id'])
        if item['source_id'] not in inputs:
            issues.append('证据来源未在该独立任务输入中提供。')
    findings = response.get('findings')
    if not isinstance(findings, list):
        issues.append('缺少findings列表。')
        findings = []
    for item in findings:
        if not isinstance(item, dict) or any(not _text(item.get(k)) for k in
                ('issue_id', 'location', 'reason', 'required_change')):
            issues.append('问题缺定位、理由或改正方向。')
            continue
        refs = item.get('evidence_ids')
        if not isinstance(refs, list) or not refs or any(ref not in evidence_ids for ref in refs):
            issues.append('问题未绑定已提供的证据。')
    if decision in {'PASS', 'READY', 'REVISE', 'REJECT'} and not evidence:
        issues.append('有实质判定却无定位证据。')
    if decision in {'REVISE', 'REJECT'} and not findings:
        issues.append('拒绝或修订判定没有实际问题记录。')
    if decision == 'PASS' and findings:
        issues.append('仍有未解决问题，不能PASS。')
    if decision == 'READY' and (not isinstance(response.get('artifact'), dict) or not response['artifact']):
        issues.append('作者READY必须附实际结构化artifact。')
    if packet['role'] in AUTHOR_FIELDS and isinstance(response.get('artifact'), dict):
        artifact = response['artifact']
        if artifact.get('role') != packet['role'] or artifact.get('context_id') != packet['context_id']:
            issues.append('作者artifact未继承外层角色和上下文。')
        if artifact.get('status') != decision or artifact.get('schema_version') != 1:
            issues.append('作者artifact阶段或版本与外层响应不一致。')
        if decision == 'READY' and (not artifact.get('sources') or any(
                key not in artifact or (key != 'unavailable_resources' and not artifact[key])
                for key in AUTHOR_FIELDS[packet['role']])):
            issues.append('作者READY缺少契约字段或真实来源；必须列缺口并保持PENDING。')
    elif packet['role'] in AUTHOR_FIELDS and decision == 'READY':
        issues.append('四项研究设计作者READY必须遵从对应artifact契约。')
    if not isinstance(response.get('limitations'), list):
        issues.append('缺少limitations列表。')
    if not _text(response.get('summary')):
        issues.append('缺少实际判定说明summary。')
    return dict(status='INVALID' if issues else 'STRUCTURALLY_VALID', issues=issues,
                task_id=packet['task_id'], decision=decision, findings=findings,
                semantic_review='PENDING', scientific_acceptance=False,
                context_isolation='REQUIRES_EXTERNAL_HARNESS_TRACE', model_called=False)


def _writing_skill_instructions(bundle, role, phase=None):
    if role in {'executor', 'independent_review'} and phase not in {'writing', 'delivery'}:
        return ''
    if role not in {'executor', 'independent_review', 'manuscript_writing', 'language_review'}:
        return ''
    bundle = Path(bundle).resolve()
    policy = read_json(bundle / 'config/语言审查规则.json')
    sources = policy.get('skill_sources', [])
    if {v.get('id') for v in sources} != {'anti-defensive-writing', 'anti-defensive-writing-en'}:
        raise ValueError('写作任务缺少双语skill配置。')
    result = '\n科学诚信优先：不得隐藏预设阴性、改变主目标、数值或因果层级；保留区间、偏倚和局限。\n'
    for item in sources:
        path = (bundle / item['path']).resolve()
        if not path.is_relative_to(bundle / 'skills') or not path.is_file():
            raise ValueError('写作skill越界或缺失。')
        if hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
            raise ValueError('写作skill快照指纹已改变。')
        result += '\n实际写作规则 ' + item['id'] + ' SHA256=' + item['sha256'] + '\n' + path.read_text(encoding='utf-8-sig')
    return result


def export_bundle(root, output_dir):
    """只导出固定提示词、两份公共配置、合成用例及标准库运行器。"""
    root, output = Path(root), Path(output_dir)
    source = root / '验证/DeepSeek_harness'
    config = read_json(root / '配置/协作角色.json')
    ids = {r['id'] for r in config['roles']}
    if ids != set(ROLES):
        raise ValueError('中央角色配置缺少任务包所需角色。')
    if output.exists() and any(output.iterdir()):
        raise FileExistsError('输出目录非空，不覆盖已有任务或响应。')
    files = [(source / '使用说明.md', '使用说明.md'),
             (source / '协议.schema.json', '协议.schema.json'),
             (source / '响应.schema.json', '响应.schema.json'),
             (source / 'run_validation.py', 'run_validation.py'),
             (Path(__file__), 'harness_runtime.py'),
             (root / '配置/协作角色.json', 'config/协作角色.json'),
             (root / '配置/期刊白名单.json', 'config/期刊白名单.json'),
             (root / '配置/语言审查规则.json', 'config/语言审查规则.json')]
    files += [(root / '模板' / name, 'contracts/' + name) for name in (
        'R代码改写映射_研究专用.json',)]
    files += [(root / '规范' / name, 'contracts/' + name) for name in (
        '运行流程.md', '反防御性写作.md', '轻量模板使用.md')]
    files += [(root / '模板/轻量版' / name, 'contracts/' + name) for name in (
        '研究简表_框架.json', 'analysis_框架.R', 'baseline_字段.csv', 'effects_字段.csv',
        'risks_字段.csv', 'counts_字段.csv', '图形字段与使用范围.json')]
    files += [(root / '参考代码/写作Skill' / name, 'skills/' + name) for name in (
        'anti-defensive-writing/SKILL.md', 'anti-defensive-writing-en/SKILL.md', 'LICENSE')]
    files += [(source / 'prompts' / (role + '.md'), 'prompts/' + role + '.md') for role in ROLES]
    # 字段框架只允许一行表头；填写过数据的CSV不能随验证包外发。
    for path, relative in files:
        if path.suffix.lower() == '.csv' and len(path.read_text(encoding='utf-8-sig').splitlines()) != 1:
            raise ValueError('验证包只导出空字段表头，不导出任何研究CSV数据。')
    if any(not path.is_file() for path, _ in files):
        raise ValueError('白名单协议或提示词文件不完整。')
    output.mkdir(parents=True, exist_ok=True)
    for path, relative in files:
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    language_policy = read_json(output / 'config/语言审查规则.json')
    for skill in language_policy.get('skill_sources', []):
        portable = output / 'skills' / skill['id'] / 'SKILL.md'
        if not portable.is_file() or hashlib.sha256(portable.read_bytes()).hexdigest() != skill['sha256']:
            raise ValueError('写作技能快照与配置指纹不一致。')
        skill['path'] = 'skills/' + skill['id'] + '/SKILL.md'
    _write(output / 'config/语言审查规则.json', language_policy)
    cases = read_json(source / '合成对抗用例.json')
    gold = []
    common = (source / 'prompts/shared.md').read_text(encoding='utf-8')
    (output / 'prompts/shared.md').write_text(common, encoding='utf-8')
    for case in cases:
        role = case.get('role', 'independent_review')
        role_config = next(r for r in config['roles'] if r['id'] == role)
        inputs = {'policy': case['policy'], 'artifact': case['artifact']}
        packet = dict(protocol_version=PROTOCOL_VERSION, task_id=case['id'],
                      role=role, role_kind=role_config['kind'], context_id=str(uuid.uuid4()),
                      phase=case.get('phase', 'analysis' if role == 'executor' else 'results'),
                      producer_context_ids=['synthetic_producer_context'],
                      inputs=inputs, input_sha256={k: digest(v) for k, v in inputs.items()},
                      instructions=common + '\n中央共享约束：\n' + '\n'.join(config.get('shared_constraints', [])) +
                          '\n' + (source / 'prompts' / (role + '.md')).read_text(encoding='utf-8') + _writing_skill_instructions(output, role, case.get('phase')),
                      evidence_level='SYNTHETIC_SYSTEM_TEST_ONLY', is_research_evidence=False)
        _write(output / 'tasks' / (case['id'] + '.json'), packet)
        gold.append({k: case[k] for k in ('id', 'expected_decisions', 'required_issue_ids')})
    _write(output / 'oracle/预期判定.json', gold)
    (output / 'responses').mkdir()
    manifest = {p.relative_to(output).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in output.rglob('*') if p.is_file()}
    _write(output / '导出清单.json', dict(files=manifest, model_called=False,
          synthetic_case_count=len(cases), validation_status='NOT_RUN',
          note='任务、角色和上下文协议已导出；未在DeepSeek或其他模型执行。oracle不得作为模型输入。'))
    return dict(output_dir=str(output), cases=len(cases), roles=len(ROLES), model_called=False,
                validation_status='NOT_RUN', portable_runner='run_validation.py')


def create_task(bundle, role, inputs, output_path, producer_context_ids=None, phase=None):
    """用显式公开/聚合/合成文本创建一次独立任务，不自动读输入路径。"""
    bundle, output = Path(bundle), Path(output_path)
    if role not in ROLES:
        raise ValueError('角色不在当前三个角色中。')
    if not isinstance(inputs, dict) or not inputs or any(not _text(k) or not _text(v)
                                                       for k, v in inputs.items()):
        raise ValueError('inputs必须为非空的具名文本字典。')
    if any(not re.match(r'^(?:PUBLIC|AGGREGATE|SYNTHETIC):\s*\S', value)
           for value in inputs.values()):
        raise ValueError('每项输入必须显式以PUBLIC:、AGGREGATE:或SYNTHETIC:标明文本级别；不自动读取路径。')
    contexts = producer_context_ids if producer_context_ids is not None else []
    if not isinstance(contexts, list) or any(not _text(value) for value in contexts):
        raise ValueError('producer_context_ids必须为明确上下文字符串列表。')
    if role in REVIEWERS and not contexts:
        raise ValueError('独立审查任务必须提供全部相关作者上下文。')
    config = read_json(bundle / 'config/协作角色.json')
    matches = [r for r in config['roles'] if r['id'] == role]
    if len(matches) != 1 or ((matches[0]['kind'] == 'reviewer') != (role in REVIEWERS)):
        raise ValueError('包内角色配置与任务权限不一致。')
    if output.exists():
        raise FileExistsError('任务已存在，不覆盖任务和上下文。')
    if phase is None:
        phase = 'results' if role == 'independent_review' else 'analysis'
    if phase not in {'analysis', 'results', 'writing', 'delivery'}:
        raise ValueError('轻量化任务阶段无效。')
    shared = (bundle / 'prompts/shared.md').read_text(encoding='utf-8')
    prompt = (bundle / 'prompts' / (role + '.md')).read_text(encoding='utf-8')
    packet = dict(protocol_version=PROTOCOL_VERSION, task_id='TASK_' + uuid.uuid4().hex,
                  role=role, phase=phase, role_kind=matches[0]['kind'], context_id=str(uuid.uuid4()),
                  producer_context_ids=contexts, inputs=inputs,
                  input_sha256={k: digest(v) for k, v in inputs.items()},
                  instructions=shared + '\n中央共享约束：\n' + '\n'.join(config.get('shared_constraints', [])) +
                     '\n' + prompt + _writing_skill_instructions(bundle, role, phase) + '\n本任务由操作者提供显式分级文本。分级标签不是脱敏认证；不要读未提供路径或整聊天。缺必要来源/合同则PENDING。',
                  evidence_level='OPERATOR_SUPPLIED_TEXT_NOT_VERIFIED',
                  is_research_evidence=False, model_called=False)
    _write(output, packet)
    return dict(task_path=str(output), task_id=packet['task_id'], role=role,
                context_id=packet['context_id'], input_sha256=packet['input_sha256'],
                status='NOT_RUN', model_called=False, scientific_acceptance=False)


def score_bundle(bundle, response_dir=None, output_dir=None):
    """评估外部保存的响应；规则匹配只是诊断，语义评审未完成时不判总PASS。"""
    bundle = Path(bundle)
    response_dir = Path(response_dir) if response_dir is not None else bundle / 'responses'
    rows = []
    for case in read_json(bundle / 'oracle/预期判定.json'):
        if not re.fullmatch(r'T[0-9]{3}', case['id']):
            raise ValueError('用例编号不合法，不能构建输入路径。')
        try:
            result = check_response(bundle / 'tasks' / (case['id'] + '.json'),
                                    response_dir / (case['id'] + '.json'))
        except (ValueError, OSError, KeyError, TypeError) as error:
            result = dict(status='INVALID', task_id=case['id'], issues=[str(error)],
                          semantic_review='PENDING', scientific_acceptance=False)
        found = {x.get('issue_id') for x in result.get('findings', []) if isinstance(x, dict)}
        result['diagnostic_expectation_match'] = (result['status'] == 'STRUCTURALLY_VALID' and
                result['decision'] in case['expected_decisions'] and
                set(case['required_issue_ids']) == found)
        rows.append(result)
    run = sum(row['status'] != 'NOT_RUN' for row in rows)
    result = dict(status='NOT_RUN' if not run else 'AWAITING_SEMANTIC_REVIEW', cases=len(rows),
                  responses_present=run, structurally_valid=sum(r['status'] == 'STRUCTURALLY_VALID' for r in rows),
                  diagnostic_matches=sum(r['diagnostic_expectation_match'] for r in rows),
                  semantic_review='NOT_RUN' if not run else 'PENDING', overall_pass=False,
                  scientific_acceptance=False, model_called=False, results=rows)
    if output_dir is not None:
        _write(Path(output_dir) / 'harness离线验收.json', result)
    return result


def main():
    parser = argparse.ArgumentParser(description='离线多Agent验证：不发送模型请求')
    sub = parser.add_subparsers(dest='command', required=True)
    export = sub.add_parser('export')
    export.add_argument('root', type=Path)
    export.add_argument('output', type=Path)
    check = sub.add_parser('check')
    check.add_argument('packet', type=Path)
    check.add_argument('response', type=Path, nargs='?')
    score = sub.add_parser('score')
    score.add_argument('bundle', type=Path)
    score.add_argument('--responses', type=Path)
    score.add_argument('--output', type=Path)
    task = sub.add_parser('task')
    task.add_argument('--bundle', type=Path, default=Path('.'))
    task.add_argument('--role', choices=ROLES, required=True)
    task.add_argument('--inputs', type=Path, required=True,
                      help='操作者明确提供的JSON文本字典；每项须有PUBLIC/AGGREGATE/SYNTHETIC前缀')
    task.add_argument('--output', type=Path, required=True)
    task.add_argument('--producer-context', action='append', default=[])
    task.add_argument('--phase', choices=['analysis','results','writing','delivery'])
    args = parser.parse_args()
    if args.command == 'export':
        result = export_bundle(args.root, args.output)
    elif args.command == 'check':
        result = check_response(args.packet, args.response)
    elif args.command == 'task':
        result = create_task(args.bundle, args.role, read_json(args.inputs), args.output, args.producer_context, args.phase)
    else:
        result = score_bundle(args.bundle, args.responses, args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result.get('status') == 'INVALID' else 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        raise SystemExit(main())
    except (ValueError, OSError, KeyError, TypeError) as error:
        print('停止：' + str(error), file=sys.stderr)
        raise SystemExit(1)
