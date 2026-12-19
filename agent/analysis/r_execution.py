"""按显式依赖执行R块；缓存只复用完整成功且指纹一致的产物。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path


PLAN = '方案/R执行计划.json'


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for piece in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(piece)
    return result.hexdigest()


def local(project, name):
    if not isinstance(name, str) or not name or Path(name).is_absolute():
        raise ValueError('执行计划须使用项目内相对路径。')
    path = (project / name).resolve()
    if not path.is_relative_to(project):
        raise ValueError('执行计划路径越界：' + name)
    return path


def split_blocks(script):
    """只接受完整独占行标记；所有可执行代码必须属于一个块。"""
    blocks, current, lines = {}, None, []
    for line in Path(script).read_text(encoding='utf-8-sig').splitlines(keepends=True):
        start = re.fullmatch(r'# @block ([a-z][a-z0-9_]*)\s*', line.rstrip('\r\n'))
        if start:
            if current is not None or start[1] in blocks:
                raise ValueError('R块标记嵌套或重复。')
            current, lines = start[1], []
        elif line.rstrip('\r\n') == '# @endblock':
            if current is None:
                raise ValueError('R块结束标记没有起点。')
            code = ''.join(lines)
            if not code.strip():
                raise ValueError('R块不能为空。')
            blocks[current], current = code, None
        elif current is not None:
            lines.append(line)
        elif line.strip() and not line.lstrip().startswith('#'):
            raise ValueError('可执行R代码不能放在块标记外。')
    if current is not None or not blocks:
        raise ValueError('R块标记不完整或缺失。')
    return blocks


def load_plan(project, config):
    project = Path(project).resolve()
    plan = read(local(project, PLAN))
    if plan.get('version') != 1 or not isinstance(plan.get('blocks'), list) or not plan['blocks']:
        raise ValueError('R执行计划版本或blocks错误。')
    code = split_blocks(local(project, '代码/analysis.R'))
    ids, producers, ancestors = [], {}, {}
    external = {Path(config['data_root'], p).resolve() for p in config.get('input_files', [])}
    for block in plan['blocks']:
        for value in block.get('outputs', []):
            path = local(project, value)
            if path in producers:
                raise ValueError('块产物重复。')
            producers[path] = block.get('id')
    for block in plan['blocks']:
        name = block.get('id')
        if name not in code or name in ids:
            raise ValueError('计划块缺少代码或编号重复。')
        parents = block.get('depends_on')
        if not isinstance(parents, list) or len(set(parents)) != len(parents) or any(p not in ids for p in parents):
            raise ValueError('依赖必须为前面已定义的块，不能循环。')
        ancestors[name] = set(parents).union(*(ancestors[p] for p in parents))
        if block.get('kind') not in {'setup', 'data', 'model', 'finegray', 'expensive', 'plot', 'summary'}:
            raise ValueError('块kind不明确。')
        if block['kind'] == 'plot':
            from agent.review.r_code_review import _lex
            cleaned, _, _ = _lex(code[name])
            if re.search(r'\b(?:coxph|glm|lm|crr|FGR|finegray|cuminc|survfit)\s*\(', cleaned):
                raise ValueError('绘图块不能拟合统计模型或重算发生率。')
        elif any(parent['kind'] == 'plot' and parent['id'] in ancestors[name] for parent in plan['blocks'][:len(ids)]):
            raise ValueError('科学分析不能依赖绘图块，须分开数值与绘图。')
        seconds = block.get('timeout_seconds')
        if isinstance(seconds, bool) or not isinstance(seconds, (float, int)) or not 0 < seconds <= 86400:
            raise ValueError('每块须明确正数运行预算，最多86400秒。')
        pilot_seconds = block.get('preflight_timeout_seconds', min(120, seconds))
        if isinstance(pilot_seconds, bool) or not isinstance(pilot_seconds, (float, int)) or not 0 < pilot_seconds <= seconds:
            raise ValueError('预检运行预算须为正数且不能超过块预算。')
        for field in ('inputs', 'outputs'):
            values = block.get(field)
            if not isinstance(values, list) or any(not isinstance(p, str) or not p for p in values) or len(set(values)) != len(values):
                raise ValueError('块输入输出必须为明确不重复路径列表。')
        if not block['outputs']:
            raise ValueError('每块必须声明可核验产物。')
        for value in block['inputs']:
            path = Path(value).resolve() if Path(value).is_absolute() else local(project, value)
            if not path.is_relative_to(project) and path not in external:
                raise ValueError('外部输入必须为已配置只读原数据。')
            owner = producers.get(path)
            if owner and owner not in ancestors[name]:
                raise ValueError('读取其他块产物须声明依赖。')
            if owner is None and not path.is_file():
                raise ValueError('外部或静态输入缺失：' + value)
        for value in block['outputs']:
            path = local(project, value)
            if block['kind'] == 'plot' and path.relative_to(project).parts[0] not in {'交付', '图表'}:
                raise ValueError('绘图块只能输出交付或图表文件，不能修改科学结果目录。')
            if path in external or path.relative_to(project).parts[0] not in {'内部数据', '结果', '交付', '图表'}:
                raise ValueError('块产物重复或不是允许的研究输出路径。')
            if any(path == (Path(p).resolve() if Path(p).is_absolute() else local(project, p)) for p in block['inputs']):
                raise ValueError('不能覆写块输入。')
        ids.append(name)
    if set(ids) != set(code):
        raise ValueError('R代码块与计划必须一一对应。')
    return plan, code


def run_script(rscript, script, project, console, timeout, environment):
    """独立进程、UTF-8控制台、有界等待；不自动重试或吞掉R错误。"""
    started = time.monotonic()
    with Path(console).open('w', encoding='utf-8') as output:
        process_options = ({'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt'
                           else {'start_new_session': True})
        process = subprocess.Popen([str(rscript), '--vanilla', str(script)], cwd=project,
                                   env=environment, stdout=output, stderr=subprocess.STDOUT, **process_options)
        try:
            code = process.wait(timeout=timeout)
            status = 'PASS' if code == 0 else 'FAILED'
        except subprocess.TimeoutExpired:
            try:
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   timeout=15, check=False)
                else:
                    import signal
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=15)
            code, status = process.returncode, 'TIMEOUT'
    return {'status': status, 'exit_code': code, 'pid': process.pid,
            'elapsed_seconds': round(time.monotonic() - started, 3)}


def runtime_identity(rscript, environment):
    expression = ('cat(R.version.string, "\\n"); '
                  'write.table(installed.packages()[, c("Package", "Version")], '
                  'row.names=FALSE, col.names=FALSE, quote=FALSE)')
    result = subprocess.run([str(rscript), '--vanilla', '-e', expression],
                            capture_output=True, timeout=60, env=environment)
    if result.returncode:
        raise RuntimeError('R启动与包版本探测失败，未运行分析。')
    return hashlib.sha256(result.stdout).hexdigest()


def execute_plan(project, config, run_dir, *, fresh=False, progress=None):
    project, run_dir = Path(project).resolve(), Path(run_dir).resolve()
    pending = dict(status='STARTING', exit_code=None, run_dir=str(run_dir), scientific_acceptance=False)
    write(project / '复核/R分块执行结果.json', pending)
    try:
        return _execute_plan(project, config, run_dir, fresh=fresh, progress=progress)
    except Exception as error:
        if not (run_dir / '执行结果.json').is_file():
            pending.update(status='FAILED', exit_code=1, error=str(error), all_blocks_executed=False)
            write(project / '复核/R分块执行结果.json', pending)
            write(run_dir / '执行结果.json', pending)
        raise


def _execute_plan(project, config, run_dir, *, fresh=False, progress=None):
    """只由已授权的analyze入口调用；不改变分析条件、不自动换算法。"""
    from agent.analysis.r_preflight import validate_project, prepare_check
    project, run_dir = Path(project).resolve(), Path(run_dir).resolve()
    plan, codes = load_plan(project, config)
    validation = validate_project(project, plan, codes)
    from agent.research.definition_source import validate_project_definition
    definition = validate_project_definition(project, codes)
    validation['sources'].update(definition['sources'])
    version_sources = dict(validation['sources'])
    for block in plan['blocks']:
        if block.get('preflight'):
            version_sources[block['preflight']] = digest(local(project, block['preflight']))
    plan_hash = digest(project / PLAN)
    script_hash = digest(project / '代码/analysis.R')
    environment = os.environ.copy()
    environment.update(LC_ALL='English_United States.utf8', LC_CTYPE='English_United States.utf8')
    runtime = runtime_identity(config['rscript'], environment)
    state_file = project / '内部运行/R分块状态.json'
    state = read(state_file) if state_file.exists() else {}
    result = {'status': 'RUNNING', 'exit_code': None, 'blocks': [], 'fresh_requested': fresh,
              'r_script_sha256': script_hash, 'plan_sha256': plan_hash,
              'runtime_sha256': runtime, 'all_blocks_executed': False,
              'validation_sources': version_sources,
              'scientific_acceptance': False}
    latest = project / '复核/R分块执行结果.json'
    write(latest, result)
    memo, keys = {}, {}
    result['input_sha256'] = {}

    def fingerprint(path):
        path = Path(path)
        stat = path.stat()
        key = (str(path), stat.st_size, stat.st_mtime_ns)
        if key not in memo:
            memo[key] = digest(path)
        return memo[key]

    def finish(status, exit_code):
        result.update(status=status, exit_code=exit_code,
                      all_blocks_executed=(status == 'PASS' and
                                          all(b['status'] == 'PASS' for b in result['blocks'])))
        result['output_sha256'] = {name: digest(project / name)
                                  for block in plan['blocks'] for name in block['outputs']
                                  if (project / name).is_file()}
        if status == 'PASS':
            science = {'status': 'EXECUTED', 'scientific_acceptance': False,
                       'blocks': [{'id': block['id'], 'key': keys[block['id']],
                                   'outputs': {p: result['output_sha256'][p] for p in block['outputs']}}
                                  for block in plan['blocks'] if block['kind'] != 'plot']}
            write(project / '复核/R科学执行凭据.json', science)
            result['scientific_receipt_sha256'] = digest(project / '复核/R科学执行凭据.json')
        write(latest, result)
        write(run_dir / '执行结果.json', result)

    try:
        # 先解析全部块，避免最后一个块的语法错误浪费前面的长时间计算。
        generated = {}
        parser = []
        for block in plan['blocks']:
            name = block['id']
            directory = run_dir / 'blocks' / name
            directory.mkdir(parents=True, exist_ok=False)
            script = directory / 'block.R'
            script.write_text(codes[name], encoding='utf-8')
            generated[name] = (directory, script)
            parser.append('parse(file=' + json.dumps(script.as_posix(), ensure_ascii=False) + ', encoding="UTF-8")')
        parse_script = run_dir / 'parse.R'
        parse_script.write_text('\n'.join(parser), encoding='utf-8')
        syntax = run_script(config['rscript'], parse_script, project, run_dir / 'parse.txt', 60, environment)
        if syntax['status'] != 'PASS':
            raise RuntimeError('R语法预检失败，尚未执行任何分析块。')

        for block in plan['blocks']:
            name = block['id']
            directory, script = generated[name]
            if (digest(project / PLAN) != plan_hash or digest(project / '代码/analysis.R') != script_hash or
                    any(digest(local(project, p)) != sha for p, sha in version_sources.items())):
                raise RuntimeError('执行期间计划或代码改变，停止并保留成功块。')
            inputs = {value: fingerprint(Path(value) if Path(value).is_absolute() else project / value)
                      for value in block['inputs']}
            if any(name in result['input_sha256'] and result['input_sha256'][name] != sha
                   for name, sha in inputs.items()):
                raise RuntimeError('不同块消费了不同版本输入，停止。')
            result['input_sha256'].update(inputs)
            check = prepare_check(project, block, codes[name]) if block.get('preflight') else None
            identity = {'code': codes[name], 'definition': block, 'inputs': inputs,
                        'dependencies': {p: keys[p] for p in block['depends_on']},
                        'runtime': runtime, 'contract': validation['sources'],
                        'preflight': check['sources'] if check else {}}
            if check:
                identity['preflight_code'] = check['script']
            key = hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            keys[name] = key
            old = state.get(name, {})
            outputs = block['outputs']
            intact = (old.get('status') == 'PASS' and old.get('key') == key and
                      set(old.get('outputs', {})) == set(outputs) and
                      all((project / p).is_file() and digest(project / p) == old['outputs'][p] for p in outputs))
            if intact and not fresh:
                item = dict(id=name, status='CACHED', key=key, source_run=old['run_dir'])
                result['blocks'].append(item)
                if progress:
                    progress(name, 'CACHED', directory)
                continue
            state[name] = dict(key=key, status='RUNNING', run_dir=str(directory))
            write(state_file, state)
            item = dict(id=name, key=key, status='RUNNING')
            result['blocks'].append(item)
            write(latest, result)
            if progress:
                progress(name, 'RUNNING', directory)
            if check:
                test = directory / 'preflight.R'
                test.write_text(check['script'], encoding='utf-8')
                checked = run_script(config['rscript'], test, project, directory / 'preflight.txt',
                                     min(block.get('preflight_timeout_seconds', 120), block['timeout_seconds']), environment)
                write(directory / 'preflight.json', dict(**checked, sources=check['sources'],
                                                        checks=check['checks'], key=key))
                if checked['status'] != 'PASS':
                    item.update(status='PREFLIGHT_FAILED', preflight=checked)
                    state[name]['status'] = 'FAILED'
                    write(state_file, state)
                    raise RuntimeError('R技术预检失败：' + name + '；未运行该全量模型。')
            # 备份后移走旧输出，退出0却未产生新文件时不能误用旧结果。
            for value in outputs:
                path = project / value
                if path.exists():
                    if not path.is_file():
                        raise ValueError('声明的产物不是文件：' + value)
                    import shutil
                    backup = directory / 'previous' / value
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, backup)
                    path.unlink()
                path.parent.mkdir(parents=True, exist_ok=True)
            actual = run_script(config['rscript'], script, project, directory / 'console.txt',
                                block['timeout_seconds'], environment)
            item.update({k: v for k, v in actual.items() if k != 'status'})
            if actual['status'] != 'PASS':
                item['status'] = actual['status']
                state[name]['status'] = actual['status']
                write(state_file, state)
                raise RuntimeError('R块失败或超时：' + name + '；成功兄弟模块保留，不自动重试。')
            if any(not (project / p).is_file() for p in outputs):
                raise RuntimeError('R块退出0但缺少声明产物：' + name)
            if any(digest(Path(p) if Path(p).is_absolute() else project / p) != sha for p, sha in inputs.items()):
                raise RuntimeError('R块修改了输入，停止：' + name)
            state[name].update(status='PASS', outputs={p: digest(project / p) for p in outputs})
            item['status'] = 'PASS'
            write(state_file, state)
            write(directory / 'receipt.json', dict(**item, inputs=inputs, outputs=state[name]['outputs']))
            if progress:
                progress(name, 'PASS', directory)
        if (digest(project / PLAN) != plan_hash or digest(project / '代码/analysis.R') != script_hash or
                any(digest(local(project, p)) != sha for p, sha in version_sources.items())):
            raise RuntimeError('执行期间代码或计划改变。')
        if any(digest(Path(p) if Path(p).is_absolute() else project / p) != sha
               for p, sha in result['input_sha256'].items()):
            raise RuntimeError('执行期间已消费的输入改变，结果不完整。')
        finish('PASS', 0)
        return result
    except Exception as error:
        result['error'] = str(error)
        for item in result['blocks']:
            if item['status'] == 'RUNNING':
                item['status'] = 'FAILED'
                state[item['id']]['status'] = 'FAILED'
        write(state_file, state)
        finish('FAILED', 1)
        raise


def check_result(project, config=None):
    project = Path(project).resolve()
    result = read(local(project, '复核/R分块执行结果.json'))
    if (result.get('status') != 'PASS' or result.get('exit_code') != 0 or
            result.get('plan_sha256') != digest(project / PLAN) or
            result.get('r_script_sha256') != digest(project / '代码/analysis.R')):
        raise ValueError('分块执行未完成或代码/计划改变，结果不能进入审阅。')
    if not result.get('output_sha256') or any(not local(project, p).is_file() or
            digest(local(project, p)) != sha for p, sha in result['output_sha256'].items()):
        raise ValueError('分块产物缺失或版本改变。')
    if any(not local(project, p).is_file() or digest(local(project, p)) != sha
           for p, sha in result.get('validation_sources', {}).items()):
        raise ValueError('R输入合同已改变。')
    science_path = local(project, '复核/R科学执行凭据.json')
    if not science_path.is_file() or digest(science_path) != result.get('scientific_receipt_sha256'):
        raise ValueError('科学执行凭据缺失或改变。')
    allowed = {Path(config['data_root'], p).resolve() for p in config.get('input_files', [])} if config else set()
    for name, sha in result.get('input_sha256', {}).items():
        path = Path(name).resolve() if Path(name).is_absolute() else local(project, name)
        if not path.is_relative_to(project) and path not in allowed:
            raise ValueError('执行输入未在原数据配置登记。')
        if not path.is_file() or digest(path) != sha:
            raise ValueError('执行输入内容已改变，须重跑受影响块。')
    if config:
        environment = os.environ.copy()
        environment.update(LC_ALL='English_United States.utf8', LC_CTYPE='English_United States.utf8')
        if runtime_identity(config['rscript'], environment) != result.get('runtime_sha256'):
            raise ValueError('R或包版本已改变，旧执行凭据不能复用。')
    return result
