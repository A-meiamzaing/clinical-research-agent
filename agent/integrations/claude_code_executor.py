"""Claude Code原生任务执行入口。

只向全新、无工具、无会话持久化的Claude Code子进程发送任务包中显式列出的
PUBLIC/AGGREGATE/SYNTHETIC文本；不读取原始CSV/RDS、个体记录或密钥。
执行前写凭据，执行后保留真实CLI回包、usage/modelUsage和错误/截断状态。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path


def _read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def _write_new(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def _now():
    return datetime.now(timezone.utc).isoformat()


def _claude_command():
    found = shutil.which('claude')
    if not found:
        raise ValueError('未找到本机Claude Code CLI；不发起伪调用。')
    suffix = Path(found).suffix.lower()
    if os.name == 'nt' and suffix in {'.cmd', '.bat'}:
        return [os.environ.get('COMSPEC', 'cmd.exe'), '/c', found]
    return [found]


def _clean_env():
    env = os.environ.copy()
    for name in ('CLAUDECODE', 'CLAUDE_CODE_ENTRYPOINT', 'CLAUDE_CODE_CHILD_SESSION',
                 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_PID', 'CLAUDE_CODE_EXECPATH'):
        env.pop(name, None)
    env['CLAUDE_CODE_DISABLE_AUTO_MEMORY'] = '1'
    return env


def _text_inputs(task):
    inputs = task.get('inputs')
    if not isinstance(inputs, dict) or not inputs:
        raise ValueError('任务包缺少显式inputs，不能调用Claude。')
    cleaned = {}
    for name, value in inputs.items():
        if (not isinstance(name, str) or not isinstance(value, str)
                or not value.startswith(('PUBLIC: ', 'AGGREGATE: ', 'SYNTHETIC: '))):
            raise ValueError('Claude仅接收显式PUBLIC/AGGREGATE/SYNTHETIC文本。')
        cleaned[name] = value
    return cleaned


def _reject_private(task, inputs):
    text = '\n'.join(inputs.values())
    forbidden = ('数据文件路径', '.secrets', 'ANTHROPIC_AUTH_TOKEN')
    if any(item in text for item in forbidden):
        raise ValueError('任务文本含私有路径或凭据，停止外发。')
    for name in inputs:
        lower = name.lower()
        if lower.endswith(('.rds', '.rdata')) or '原始csv' in lower:
            raise ValueError('Claude不得接收原始个体数据。')


def _schema_instruction():
    return (
        '只返回一个JSON对象，不要Markdown、不要解释、不要工具调用。'
        '审阅JSON至少包含：verdict（PASS/REVISE/INCOMPLETE）、summary、'
        'checks（键为任务包中的检查维度；每项含status和evidence列表）、'
        'blocking_findings（每项含id/location/problem/consequence/minimal_fix）、'
        'recommendation（WRITE/STOP/HOLD）、advisory_notes（列表）。'
        'evidence每项含source/location/observation，source必须是任务包提供的输入名。'
        '不得声称scientific_acceptance=true，不得自签PASS；没有核到的项写REVISE或INCOMPLETE。'
    )



def _review_schema():
    item = {"type": "object", "required": ["status", "evidence"], "properties": {
        "status": {"enum": ["PASS", "REVISE", "INCOMPLETE"]},
        "evidence": {"type": "array", "maxItems": 1, "items": {"type": "object",
            "required": ["source", "location", "observation"], "properties": {
                "source": {"type": "string"}, "location": {"type": "string", "maxLength": 80},
                "observation": {"type": "string", "maxLength": 160}}}}}}
    return {"type": "object", "additionalProperties": False,
        "required": ["verdict", "summary", "checks", "research_quality_review",
                     "scientific_reasoning_review", "review_focus", "blocking_findings",
                     "recommendation", "advisory_notes"],
        "properties": {
            "verdict": {"enum": ["PASS", "REVISE", "INCOMPLETE"]},
            "summary": {"type": "string", "maxLength": 800},
            "checks": {"type": "object", "additionalProperties": False,
                "required": ["key_definitions_and_results", "contribution_and_meaning", "evidence_story"],
                "properties": {k: item for k in ("key_definitions_and_results",
                    "contribution_and_meaning", "evidence_story")}},
            "research_quality_review": {"type": "object", "additionalProperties": False,
                "required": ["peer_comparison", "evidence_sufficiency"],
                "properties": {"peer_comparison": item,
                    "evidence_sufficiency": {"allOf": [item, {"type": "object", "properties": {
                        "decision": {"enum": ["SUFFICIENT", "TARGETED_ADDITION", "UNSUPPORTED"]}},
                        "required": ["decision"]}]}}},
            "scientific_reasoning_review": {"type": "object", "additionalProperties": False,
                "required": ["contribution_and_strategy", "mechanism_and_effect_meaning"],
                "properties": {k: item for k in ("contribution_and_strategy",
                    "mechanism_and_effect_meaning")}},
            "review_focus": {"type": "object", "additionalProperties": False,
                "required": ["main_judgment", "remaining_material_risk", "decision_reason"],
                "properties": {k: {"type": "string", "maxLength": 300} for k in
                    ("main_judgment", "remaining_material_risk", "decision_reason")}},
            "blocking_findings": {"type": "array", "maxItems": 6, "items": {"type": "object",
                "required": ["id", "location", "problem", "consequence", "minimal_fix"],
                "properties": {k: {"type": "string", "maxLength": 240} for k in
                    ("id", "location", "problem", "consequence", "minimal_fix")}}},
            "recommendation": {"enum": ["WRITE", "STOP", "HOLD"]},
            "advisory_notes": {"type": "array", "maxItems": 5, "items": {"type": "string", "maxLength": 160}}
        }}


def execute(root, packet_path, *, apply_review=False, timeout=900):
    root = Path(root).resolve()
    packet_path = Path(packet_path).resolve()
    if not packet_path.is_relative_to(root / '内部运行'):
        raise ValueError('任务包须位于内部运行目录。')
    task = _read(packet_path)
    from agent.delivery.production import authorize_model_task
    authorize_model_task(root, task)
    inputs = _text_inputs(task)
    _reject_private(task, inputs)
    instructions = task.get('instructions')
    if not isinstance(instructions, str) or not instructions.strip():
        raise ValueError('任务包缺少明确instructions。')
    frozen = task.get('input_text_sha256', {})
    if frozen and any(hashlib.sha256(value.encode('utf-8')).hexdigest() != frozen[name]
                      for name, value in inputs.items() if name in frozen):
        raise ValueError('任务包输入文本在冻结后改变，拒绝调用。')
    output_dir = packet_path.parent
    receipt_path = output_dir / '任务_调用凭据.json'
    response_path = output_dir / '任务_回包.json'
    stdout_path = output_dir / '任务_原始输出.json'
    stderr_path = output_dir / '任务_错误.txt'
    if receipt_path.exists() or response_path.exists():
        raise FileExistsError('已有调用凭据或回包，不覆盖、不自动重试。')
    system = (
        '你是全新的独立科研审阅者，不延续任何作者会话。你没有文件、网络或命令工具；'
        '只能阅读本任务显式提供的材料。不要索取个体数据、密钥或未提供文件。'
        '按任务包中的规则逐项核代码、方法、数字、版本和同行充分性；'
        '执行PASS不等于科学通过，不确定或未核项不得写PASS。'
    )
    prompt = (
        system + '\n\n任务：\n' + instructions + '\n\n' + _schema_instruction()
        + '\n\n显式材料：\n'
        + '\n\n'.join(f'[{name}]\n{value}' for name, value in inputs.items())
    )
    command = _claude_command() + [
        '--bare', '--tools=', '--no-session-persistence', '--output-format', 'json',
        '--disallowedTools', 'Bash,Edit,Write,Read,Glob,Grep,WebFetch,WebSearch,Task,NotebookEdit',
        '--effort', 'low',
    ]
    if task.get('json_schema'):
        command += ['--json-schema', json.dumps(task['json_schema'], ensure_ascii=False)]
    command += ['-p']
    receipt = {
        'task_id': task.get('task_id', packet_path.stem),
        'role': task.get('role'), 'phase': task.get('phase'),
        'status': 'REQUEST_STARTED', 'valid_output_received': False,
        'started_at': _now(), 'task_path': str(packet_path.relative_to(root)),
        'task_sha256': _sha(packet_path), 'prompt_sha256': hashlib.sha256(prompt.encode('utf-8')).hexdigest(),
        'input_names': sorted(inputs), 'input_levels': sorted({v.split(':', 1)[0] for v in inputs.values()}),
        'model_requested': 'local-claude-config', 'provider_response_id': 'unknown',
        'command': command[:3] + ['...', '-p'], 'cwd': str(root),
        'data_level': 'PUBLIC/AGGREGATE/SYNTHETIC only', 'scientific_acceptance': False,
        'code_executed': False, 'tools_disabled': True, 'session_persistence': False,
    }
    _write_new(receipt_path, receipt)
    try:
        process = subprocess.run(
            command, input=prompt, text=True, encoding='utf-8', errors='replace',
            capture_output=True, timeout=timeout, cwd=root, env=_clean_env(), shell=False,
        )
    except subprocess.TimeoutExpired as error:
        receipt.update(status='TIMEOUT', failure_kind='TIMEOUT', finished_at=_now(),
                       failure_reason=str(error))
        _save(receipt_path, receipt)
        _write_new(response_path, receipt)
        raise RuntimeError('Claude Code调用超时，未采纳任何输出。') from None
    stdout_path.write_text(process.stdout or '', encoding='utf-8')
    stderr_path.write_text(process.stderr or '', encoding='utf-8')
    receipt.update({'finished_at': _now(), 'exit_code': process.returncode,
                    'stdout_sha256': _sha(stdout_path), 'stderr_sha256': _sha(stderr_path)})
    if process.returncode != 0:
        receipt.update(status='FAILED', failure_kind='CLI_EXIT', failure_reason=str(process.returncode))
        _save(receipt_path, receipt)
        _write_new(response_path, receipt)
        raise RuntimeError('Claude Code命令失败，未采纳任何输出。')
    try:
        cli = json.loads(process.stdout)
    except json.JSONDecodeError:
        receipt.update(status='FAILED', failure_kind='INVALID_CLI_JSON',
                       failure_reason='stdout不是单个JSON对象')
        _save(receipt_path, receipt)
        _write_new(response_path, receipt)
        raise RuntimeError('Claude Code输出不是有效JSON，未采纳。') from None
    receipt.update({
        'session_id': cli.get('session_id'), 'cli_type': cli.get('type'),
        'is_error': cli.get('is_error'), 'stop_reason': cli.get('stop_reason'),
        'num_turns': cli.get('num_turns'), 'total_cost_usd': cli.get('total_cost_usd'),
        'usage': cli.get('usage'), 'modelUsage': cli.get('modelUsage'),
        'api_error_status': cli.get('api_error_status'),
        'provider_response_id': 'unknown',
    })
    model_names = list((cli.get('modelUsage') or {}).keys())
    receipt['model_actual'] = model_names
    structured = cli.get('structured_output')
    structured_used = isinstance(structured, dict)
    if (cli.get('is_error') or cli.get('stop_reason') in {'max_tokens', 'length'}
            or (not cli.get('result') and not structured_used)):
        receipt.update(status='TRUNCATED_OR_ERROR', valid_output_received=False,
                       failure_kind='INVALID_MODEL_OUTPUT')
        _save(receipt_path, receipt)
        _write_new(response_path, receipt)
        raise RuntimeError('Claude Code回包报错、截断或为空，未采纳。')
    if structured_used:
        result = structured
        result_text = json.dumps(structured, ensure_ascii=False)
    else:
        if cli.get('stop_reason') == 'tool_use':
            receipt.update(status='TOOL_USE_NOT_ACCEPTED', valid_output_received=False,
                           failure_kind='TOOL_USE_NOT_ACCEPTED')
            _save(receipt_path, receipt)
            _write_new(response_path, receipt)
            raise RuntimeError('Claude回包使用未允许工具，未采纳。')
        result_text = cli.get('result')
        try:
            result = json.loads(result_text)
        except json.JSONDecodeError:
            receipt.update(status='INVALID_MODEL_JSON', valid_output_received=False,
                           failure_kind='INVALID_MODEL_JSON')
            _save(receipt_path, receipt)
            _write_new(response_path, receipt)
            raise RuntimeError('Claude回包result不是有效JSON，未采纳。') from None
    if result.get('scientific_acceptance') is True:
        result['scientific_acceptance'] = False
    receipt.update(status='VALID_OUTPUT_RECEIVED', valid_output_received=True,
                   result_sha256=hashlib.sha256(result_text.encode('utf-8')).hexdigest(),
                   structured_output_used=structured_used)
    _save(receipt_path, receipt)
    candidates = _write_candidates(root, task, result)
    if candidates:
        receipt['candidate_files'] = candidates
        _save(receipt_path, receipt)
        _write_new(response_path, {'receipt': receipt, 'response': result})
    else:
        _write_new(response_path, {'receipt': receipt, 'response': result})
    if apply_review:
        _apply_review(root, packet_path, receipt, result)
    return {'status': 'VALID_OUTPUT_RECEIVED', 'receipt': str(receipt_path),
            'response': str(response_path), 'model': receipt.get('model_actual'),
            'usage': receipt.get('usage'), 'valid_output_received': True}



def _write_candidates(root, task, result):
    files = result.get('files', [])
    if files is None:
        return None
    if not isinstance(files, list):
        raise ValueError('候选files须为列表。')
    outdir = root / '内部运行/模型任务' / str(task.get('task_id')) / '候选'
    written = []
    for item in files:
        if (not isinstance(item, dict) or not isinstance(item.get('path'), str)
                or not isinstance(item.get('content'), str)):
            raise ValueError('候选文件须含path和content。')
        relative = Path(item['path'])
        if (relative.is_absolute() or '..' in relative.parts
                or not relative.parts or relative.parts[0] not in {'方案', '代码', '结果', '内部运行'}):
            raise ValueError('候选文件路径越界或不在允许目录：' + item['path'])
        target = (outdir / relative).resolve()
        if not target.is_relative_to(outdir):
            raise ValueError('候选文件路径越界。')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(item['content'], encoding='utf-8')
        written.append(str(target.relative_to(root)))
    return written


def _apply_review(root, packet_path, receipt, result):
    packet = _read(packet_path)
    phase = packet.get('phase')
    if phase not in {'results', 'delivery'}:
        raise ValueError('只有结果或交付集中审阅可应用回包。')
    task = _read(packet_path)
    project = Path(task.get('project_path', '')).resolve()
    if not project.is_dir():
        raise ValueError('审阅任务缺少项目路径，不能应用回包。')
    decision_path = project / f'复核/集中审阅_{phase}.json'
    if not decision_path.is_file():
        raise ValueError('缺少集中审阅登记，不能应用回包。')
    decision = _read(decision_path)
    verdict = result.get('verdict')
    if verdict not in {'PASS', 'REVISE', 'INCOMPLETE'}:
        raise ValueError('审阅回包verdict无效，未采纳。')
    blocking = result.get('blocking_findings')
    if not isinstance(blocking, list):
        raise ValueError('审阅回包blocking_findings须为列表。')
    if verdict == 'PASS' and blocking:
        raise ValueError('有实质发现却标PASS，未采纳。')
    checks = result.get('checks')
    if not isinstance(checks, dict) or not checks:
        raise ValueError('审阅回包缺少逐项checks，未采纳。')
    review_rel = task.get('review_packet', '')
    expected = set(_read(root / review_rel).get('checks', {})) if review_rel else set()
    if expected and not expected <= set(checks):
        raise ValueError('审阅回包缺少任务包要求的检查维度，未采纳。')
    input_names = set(task.get('inputs', {}))
    for key, item in checks.items():
        if not isinstance(item, dict) or item.get('status') not in {'PASS', 'REVISE', 'INCOMPLETE'}:
            raise ValueError('检查项状态无效：' + key)
        evidence = item.get('evidence')
        if not isinstance(evidence, list):
            raise ValueError('检查项证据须为列表：' + key)
        if item['status'] == 'PASS' and not evidence:
            raise ValueError('检查项标PASS却没有证据：' + key)
        for ev in evidence:
            if not isinstance(ev, dict) or any(not str(ev.get(k, '')).strip()
                                               for k in ('source', 'location', 'observation')):
                raise ValueError('检查证据缺少来源或定位：' + key)
            if ev['source'] not in input_names:
                raise ValueError('检查证据来源不在任务输入中：' + ev['source'])
    if verdict == 'PASS' and any(item.get('status') != 'PASS' for item in checks.values()):
        raise ValueError('存在未通过检查却标PASS，未采纳。')
    decision.update({
        'verdict': verdict,
        'summary': result.get('summary', ''),
        'reviewer': 'claude-code:' + (receipt.get('model_actual') or ['unknown'])[0],
        'context_id': 'claude-code:' + str(receipt.get('session_id')),
        'reviewed_at': _now(),
        'harness_trace': {
            'packet': str(packet_path), 'receipt': str(packet_path.parent / '任务_调用凭据.json'),
            'response': str(packet_path.parent / '任务_回包.json'),
            'session_id': receipt.get('session_id'),
            'modelUsage': receipt.get('modelUsage'),
            'usage': receipt.get('usage'),
            'provider_response_id': 'unknown',
        },
        'checks': checks,
        'blocking_findings': blocking,
        'advisory_notes': result.get('advisory_notes', []),
        'recommendation': result.get('recommendation', 'HOLD'),
        'scientific_acceptance': False,
    })
    decision_path.write_text(json.dumps(decision, ensure_ascii=False, indent=2), encoding='utf-8')


def prepare_review_task(root, project, phase):
    root, project = Path(root).resolve(), Path(project).resolve()
    if phase not in {'results', 'delivery'}:
        raise ValueError('review-phase须为results或delivery。')
    from agent.core.lite import prepare_review
    prepared = prepare_review(root, project, phase)
    packet_path = Path(prepared['packet'])
    packet = _read(packet_path)
    snapshot = packet_path.parent / 'snapshot'
    inputs, bindings = {}, {}
    for relative in packet.get('input_sha256', {}):
        name = relative.split('#')[0]
        if name.startswith('文献/') and name.lower().endswith('.txt'):
            continue
        path = snapshot / name
        if not path.is_file() or path.suffix.lower() not in {'.json', '.csv', '.md', '.txt', '.xml', '.r'}:
            raise ValueError('审阅快照缺失或不是允许的文本材料：' + name)
        value = path.read_text(encoding='utf-8-sig')
        if path.suffix.lower() == '.csv' and ('eid' in value.splitlines()[0].lower() if value else False):
            raise ValueError('审阅输入含疑似个体CSV，拒绝发送。')
        inputs[name] = 'AGGREGATE: ' + value
        bindings[name] = {'path': name, 'data_level': 'AGGREGATE'}
    task_id = packet_path.parent.name + '_claude'
    base_output = root / '内部运行/模型任务' / task_id
    output, version = base_output, 1
    while output.exists():
        version += 1
        output = base_output.with_name(base_output.name + '_v' + str(version))
    output.mkdir(parents=True)
    task = {
        'task_id': output.name, 'role': 'independent_review', 'phase': phase,
        'project_id': project.name, 'project_path': str(project),
        'producer_context_ids': packet.get('producer_context_ids', []),
        'instructions': packet.get('instructions', '') + '\n\n' + _schema_instruction(),
        'inputs': inputs, 'input_files': bindings,
        'input_sha256': dict(packet.get('input_sha256', {})),
        'input_text_sha256': {name: hashlib.sha256(value.encode('utf-8')).hexdigest() for name, value in inputs.items()},
        'review_packet': str(packet_path.relative_to(root)),
        'evidence_level': 'AGGREGATE_REVIEW',
        'json_schema': _review_schema(),
    }
    task_path = output / '任务.json'
    _write_new(task_path, task)
    return task_path


def run_review(root, project, phase, *, timeout=900):
    task_path = prepare_review_task(root, project, phase)
    return execute(root, task_path, apply_review=True, timeout=timeout)
