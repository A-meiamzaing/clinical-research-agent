"""独立R代码关卡；指纹与凭据结构不是外部身份或真实运行的认证。

映射：方案/R代码改写映射.json，另含producer_context_ids（代码作者上下文）。
审签：复核/R代码前审.json、复核/R代码后审.json；prepare只生成PENDING。
后审运行凭据要求：script_sha256、input_versions、clean_session=true、
started_at、finished_at、exit_code=0、command、session_id、execution_context_id、
random_methods、seed（无随机方法填null）、output_files（项目相对路径到SHA256）、
stdout_file、comparison_file。其真实性还需独立审查及外部执行trace。
"""
from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

BASE = ('代码/analysis.R', '方案/输入条件.md', '方案/R代码改写映射.json',
        '方案/R输入文件映射.json', '方案/R输入版本.json')
POST = ('复核/R代码前审.json', '复核/R复现运行凭据.json',
        '复核/R环境版本.txt', '复核/R输入版本.json', '复核/R关键结果对照.csv',
        '复核/R原分析结果清单.json', '复核/首次分析执行记录.json')
DIMENSIONS = ('source_task_mapping', 'ten_percent', 'new_modules', 'beginner_style',
              'no_hidden_iteration', 'short_comments', 'visible_results', 'necessary_checks',
              'reproduction_specification')
POST_DIMENSIONS = ('clean_session_replay', 'input_environment_versions', 'key_result_agreement')


def _read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def _hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _time(value):
    if not isinstance(value, str):
        raise ValueError('时间缺失或格式无效。')
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError('时间必须明确时区。')
    return result


def _input_versions(project):
    paths = _read(project / '方案/R输入文件映射.json')
    versions = _read(project / '方案/R输入版本.json')
    if not isinstance(paths, dict) or not paths or not isinstance(versions, dict) or set(paths) != set(versions):
        raise ValueError('私有输入路径和预冻结输入版本须非空且逐文件对应。')
    for name, expected in versions.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(expected, str) or len(expected) != 64 or any(c not in '0123456789abcdef' for c in expected):
            raise ValueError('输入版本须逐文件提供有效SHA256。')
        path = Path(paths[name])
        if not path.is_absolute() or not path.is_file():
            raise ValueError('输入路径须是存在的明确本机绝对文件路径：' + name)
        if _hash(path) != expected:
            raise ValueError('实际输入与预冻结版本不一致：' + name)
    return versions


def _file(project, relative):
    path = (project / relative).resolve()
    if not path.is_relative_to(project.resolve()) or not path.is_file():
        raise ValueError('证据路径缺失或超出项目：' + str(relative))
    return path


def _phase(phase):
    if phase not in {'pre', 'post'}:
        raise ValueError('R代码审阅阶段只能pre或post。')


def source_manifest(root, project, phase='pre'):
    _phase(phase)
    root, project = Path(root), Path(project)
    versions = _input_versions(project)
    result = {name: _hash(_file(project, name)) for name in BASE + (POST if phase == 'post' else ())}
    result.update({'input:' + name: value for name, value in versions.items()})
    from agent.review.r_code_review import trusted_official_helpers
    result.update({'helper:' + name: sha for name, sha in trusted_official_helpers().items()})
    registry = root / '参考代码/来源.json' 
    result['system:参考代码/来源.json'] = _hash(registry)
    for source in _read(registry).get('sources', []):
        reference = Path(source['reference'])
        if _hash(reference) != source['sha256']:
            raise ValueError('授权原稿指纹改变：' + source['id'])
        result['source:' + source['id']] = source['sha256']
    if phase == 'post':
        receipt = _read(project / '复核/R复现运行凭据.json')
        for relative in receipt.get('output_files', {}):
            result[relative] = _hash(_file(project, relative))
        original = _read(project / '复核/R原分析结果清单.json')
        for relative in original.get('output_files', {}):
            result[relative] = _hash(_file(project, relative))
    return result


def _static(root, project):
    from agent.review.r_code_review import audit_mapping, trusted_official_helpers
    registry = _read(root / '参考代码/来源.json')
    sources = registry.get('sources', [])
    if len(sources) != 2 or len({s['id'] for s in sources}) != 2:
        raise ValueError('需要两份明确登记的授权原稿。')
    allowed = {str(Path(s['reference']).resolve()): s['sha256'] for s in sources}
    mapping = _read(project / '方案/R代码改写映射.json')
    authors = mapping.get('producer_context_ids')
    if not isinstance(authors, list) or not authors or any(not isinstance(a, str) or not a.strip() for a in authors):
        raise ValueError('改写映射缺少代码作者上下文。')
    for module in mapping.get('modules', []):
        if module.get('kind') == 'adapted':
            source = Path(module.get('source_path', ''))
            if not source.is_absolute():
                source = root / source
            if allowed.get(str(source.resolve())) != module.get('source_sha256'):
                raise ValueError('模块来源不是两份已登记原稿。')
    result = audit_mapping(root, project / '代码/analysis.R', project / '方案/R代码改写映射.json',
                           trusted_helpers=trusted_official_helpers())
    if result.get('status') != 'STATIC_OK':
        raise ValueError('R代码静态或10%改写审查未通过：' + json.dumps(result.get('issues'), ensure_ascii=False))
    return result, authors


def _csv_number(project, relative, location):
    import re
    match = re.fullmatch(r'row=([2-9]|[1-9][0-9]+);column=(.+)', location)
    if not match:
        raise ValueError('结果位置必须为row=N;column=列名，行号含表头。')
    with _file(project, relative).open(encoding='utf-8-sig', newline='') as stream:
        rows = csv.DictReader(stream)
        row_number = int(match.group(1))
        for index, row in enumerate(rows, 2):
            if index == row_number:
                try:
                    return float(row[match.group(2)])
                except (KeyError, ValueError, TypeError):
                    raise ValueError('来源结果指定位置不是实际数值。') from None
    raise ValueError('来源结果位置超出实际行范围。')


def _replay(project):
    receipt = _read(project / '复核/R复现运行凭据.json')
    if receipt.get('clean_session') is not True or type(receipt.get('exit_code')) is not int or receipt['exit_code'] != 0:
        raise ValueError('没有成功的干净R会话复跑凭据。')
    for key in ('command', 'session_id', 'execution_context_id', 'started_at', 'finished_at'):
        if not isinstance(receipt.get(key), str) or not receipt[key].strip():
            raise ValueError('复现运行凭据缺少：' + key)
    start, end = (_time(receipt[k]) for k in ('started_at', 'finished_at'))
    if end < start:
        raise ValueError('复跑时间需要明确时区且结束不早于开始。')
    if receipt.get('script_sha256') != _hash(project / '代码/analysis.R'):
        raise ValueError('复跑代码指纹不匹配。')
    versions = _input_versions(project)
    if _read(project / '复核/R输入版本.json') != versions or receipt.get('input_versions') != versions:
        raise ValueError('复跑输入版本缺失或不一致。')
    if any(not isinstance(v, str) or len(v) != 64 or any(c not in '0123456789abcdef' for c in v) for v in versions.values()):
        raise ValueError('输入版本须逐文件提供SHA256，不能用文件名冒充版本。')
    if type(receipt.get('random_methods')) is not bool:
        raise ValueError('必须明确是否使用随机方法。')
    if receipt['random_methods'] and type(receipt.get('seed')) is not int:
        raise ValueError('随机方法缺少实际种子。')
    outputs = receipt.get('output_files')
    if not isinstance(outputs, dict) or not outputs:
        raise ValueError('复跑缺少具体输出文件及指纹。')
    for relative, expected in outputs.items():
        if _hash(_file(project, relative)) != expected:
            raise ValueError('复跑输出指纹不一致：' + relative)
    original = _read(project / '复核/R原分析结果清单.json')
    first = _read(project / '复核/首次分析执行记录.json')
    if original.get('first_analysis_receipt_sha256') != _hash(project / '复核/首次分析执行记录.json'):
        raise ValueError('原分析结果未锚定首次分析执行记录。')
    if original.get('script_sha256') != receipt['script_sha256'] or first.get('r_script_sha256') != receipt['script_sha256'] or original.get('input_versions') != versions:
        raise ValueError('原分析代码或输入版本不一致。')
    if not isinstance(original.get('session_id'), str) or not original['session_id'].strip() or original['session_id'] == receipt['session_id']:
        raise ValueError('原分析和复跑必须来自不同会话。')
    pre_time = _time(_read(project / '复核/R代码前审.json').get('reviewed_at'))
    first_time = _time(first.get('analysis_started_at'))
    original_start = _time(original.get('started_at'))
    original_end = _time(original.get('finished_at'))
    recorded = _time(original.get('recorded_at'))
    if not pre_time <= first_time <= original_start <= original_end <= recorded <= start <= end:
        raise ValueError('前审、原分析与复跑时间链不成立。')
    original_outputs = original.get('output_files')
    if original.get('exit_code') != 0 or type(original.get('exit_code')) is not int or not isinstance(original_outputs, dict) or not original_outputs:
        raise ValueError('缺少成功原分析的实际结果清单。')
    if set(original_outputs) & set(outputs):
        raise ValueError('原分析与复跑输出必须分别保存，不能复用同一文件。')
    for relative, expected in original_outputs.items():
        if _hash(_file(project, relative)) != expected:
            raise ValueError('原分析结果指纹不一致：' + relative)
    required = ['复核/R环境版本.txt', '复核/R关键结果对照.csv', receipt.get('stdout_file')]
    if receipt.get('comparison_file') != '复核/R关键结果对照.csv':
        raise ValueError('复跑缺少明确关键结果对照位置。')
    for name in required:
        if not isinstance(name, str) or name not in outputs or not _file(project, name).read_bytes().strip():
            raise ValueError('复跑缺少环境、输出或结果对照实证。')
    with (project / '复核/R关键结果对照.csv').open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    fields = ('item', 'original_result', 'replayed_result', 'tolerance', 'agrees',
              'original_source_output', 'original_source_sha256', 'original_location',
              'replay_source_output', 'replay_source_sha256', 'replay_location')
    if not rows or any(any(not str(row.get(k, '')).strip() for k in fields) for row in rows):
        raise ValueError('关键结果对照缺少实际数值、容差或来源位置。')
    for row in rows:
        if row['agrees'] != 'TRUE' or row['replay_source_output'] not in outputs or row['original_source_output'] not in original_outputs:
            raise ValueError('关键结果尚未一致或没有绑定复跑输出。')
        try:
            a, b, tolerance = (float(row[k]) for k in ('original_result', 'replayed_result', 'tolerance'))
        except ValueError:
            raise ValueError('关键结果应提供可核对数值。') from None
        import math
        if not all(math.isfinite(x) for x in (a, b, tolerance)) or tolerance < 0 or abs(a - b) > tolerance:
            raise ValueError('关键结果数值超出容差。')
        if row['original_source_sha256'] != original_outputs[row['original_source_output']] or row['replay_source_sha256'] != outputs[row['replay_source_output']]:
            raise ValueError('关键结果来源指纹不匹配。')
        actual_original = _csv_number(project, row['original_source_output'], row['original_location'])
        actual_replay = _csv_number(project, row['replay_source_output'], row['replay_location'])
        if actual_original != a or actual_replay != b:
            raise ValueError('对照数值不是原分析或复跑指定位置的实际结果。')
    return receipt


def check_code_review(root, project, phase='pre'):
    _phase(phase)
    root, project = Path(root), Path(project)
    static, authors = _static(root, project)
    manifest = source_manifest(root, project, phase)
    if phase == 'post':
        check_code_review(root, project, 'pre')
        _replay(project)
    review_file = project / ('复核/R代码前审.json' if phase == 'pre' else '复核/R代码后审.json')
    review = _read(review_file) if review_file.is_file() else {}
    if review.get('phase') != phase or review.get('verdict') != 'PASS' or review.get('role') != 'r_code_review':
        raise ValueError('独立R代码审阅未通过或缺失。')
    for key in ('reviewer', 'reviewed_at', 'context_id', 'harness_trace'):
        if not isinstance(review.get(key), str) or not review[key].strip():
            raise ValueError('R代码审阅缺少实际审阅来源：' + key)
    reviewed = _time(review['reviewed_at'])
    if reviewed > datetime.now(timezone.utc):
        raise ValueError('审阅时间在未来，不能证明已审阅。')
    if phase == 'post':
        pre_time = _time(_read(project / '复核/R代码前审.json')['reviewed_at'])
        receipt = _read(project / '复核/R复现运行凭据.json')
        if not pre_time <= _time(receipt['started_at']) <= _time(receipt['finished_at']) <= reviewed:
            raise ValueError('前审、复跑与后审时间链不成立。')
    if review['context_id'] in authors or review.get('producer_context_ids') != authors:
        raise ValueError('R代码审阅未与实际代码作者分离。')
    if review.get('input_sha256') != manifest or review.get('static_sha256') != hashlib.sha256(
            json.dumps(static, ensure_ascii=False, sort_keys=True).encode()).hexdigest():
        raise ValueError('R代码审阅版本改变，旧PASS失效。')
    for key in DIMENSIONS + (POST_DIMENSIONS if phase == 'post' else ()):
        dimension = review.get('dimensions', {}).get(key, {})
        if dimension.get('status') != 'PASS' or not isinstance(dimension.get('evidence'), list) or not dimension['evidence']:
            raise ValueError('R代码审阅缺少逐维证据：' + key)
        for evidence in dimension['evidence']:
            if not isinstance(evidence, dict) or evidence.get('source') not in manifest or any(
                    not isinstance(evidence.get(k), str) or not evidence[k].strip() for k in ('location', 'observation')):
                raise ValueError('R代码审阅证据缺少输入来源、位置或实际观察。')
    return dict(phase=phase, verdict='PASS', decision_file=str(review_file),
                static_status=static['status'], context_isolation='REQUIRES_EXTERNAL_HARNESS_TRACE',
                note='凭据结构及版本核验；真实性和独立性依赖实际执行及harness trace。')


def prepare_code_review(root, project, output_dir, phase='pre'):
    _phase(phase)
    root, project, output_dir = Path(root), Path(project), Path(output_dir)
    issues, manifest, static, authors = [], {}, {}, []
    try:
        static, authors = _static(root, project)
        manifest = source_manifest(root, project, phase)
    except (ValueError, OSError, KeyError) as exc:
        issues.append(str(exc))
    value = dict(role='r_code_review', phase=phase, verdict='PENDING', reviewer='', reviewed_at='',
                 context_id='', producer_context_ids=authors, harness_trace='', input_sha256=manifest,
                 static_sha256=hashlib.sha256(json.dumps(static, ensure_ascii=False, sort_keys=True).encode()).hexdigest(),
                 input_issues=issues, dimensions={k: {'status': 'PENDING', 'evidence': []} for k in
                 DIMENSIONS + (POST_DIMENSIONS if phase == 'post' else ())},
                 scientific_analysis_executed=False, external_identity_authenticated=False)
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / ('R代码前审输入.json' if phase == 'pre' else 'R代码后审输入.json')
    with target.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
    return dict(verdict='PENDING', phase=phase, review_input=str(target), input_issues=issues,
                scientific_analysis_executed=False)
