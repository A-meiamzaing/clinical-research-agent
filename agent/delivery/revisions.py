"""可继续改稿的内容版本：源文件去重存放，审阅按版本和影响范围绑定。"""
from pathlib import Path
from datetime import datetime, timezone
import re
import shutil

from agent.core.lite import read, write, sha, scientific_sha

BASE = '内部运行/稿件版本'
ACTIVE = BASE + '/当前.json'
FOLDERS = ('方案', '代码', '结果', '文献', '交付', '复核')
RETAIN = ('内部数据', '内部运行/执行', '内部运行/集中审阅', '内部运行/意见协商')


def _label(label):
    if not isinstance(label, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', label):
        raise ValueError('版本名须为1至64位字母、数字、下划线或短横线。')
    return label


def _files(project):
    found = {}
    for folder in FOLDERS:
        for path in sorted((project / folder).rglob('*')):
            if not path.is_file() or '__pycache__' in path.parts or path.suffix == '.pyc':
                continue
            if path.is_symlink() or not path.resolve().is_relative_to(project):
                raise ValueError('稿件源文件不能通过链接越界。')
            found[path.relative_to(project).as_posix()] = sha(path)
    return found


def capture(project, label, reason):
    """记录原稿及可编辑源；不复制个体数据、不覆盖旧版本。"""
    project = Path(project).resolve()
    _label(label)
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError('须简要说明版本用途。')
    target = project / BASE / (label + '.json')
    if target.exists():
        raise FileExistsError('稿件版本已存在，不能覆盖。')
    files = _files(project)
    if not files or '代码/analysis.R' not in files:
        raise ValueError('没有可保存的研究源文件。')
    for name, fingerprint in files.items():
        obj = project / BASE / 'objects' / fingerprint[:2] / fingerprint
        if obj.exists():
            if sha(obj) != fingerprint:
                raise ValueError('保留版本的源对象已损坏。')
        else:
            obj.parent.mkdir(parents=True, exist_ok=True)
            pending = obj.with_suffix('.pending')
            if pending.exists():
                raise FileExistsError('版本复制上次未完成，先核查pending文件。')
            shutil.copy2(project / name, pending)
            if sha(pending) != fingerprint:
                raise ValueError('保存期间源文件改变，旧版本未登记。')
            pending.rename(obj)
    if _files(project) != files:
        raise ValueError('保存期间工作文件改变，请停止编辑后重试。')
    value = dict(version=1, label=label, reason=reason.strip(),
                 created_at=datetime.now(timezone.utc).isoformat(), files=files,
                 scientific_sha256=scientific_sha(project / '代码/analysis.R'),
                 retained_working_paths=[p for p in RETAIN if (project / p).exists()],
                 source_objects_internal_only=True)
    write(target, value)
    return target


def start(project, label, reason, scope='editorial'):
    project = Path(project).resolve()
    if scope not in {'editorial', 'analysis'}:
        raise ValueError('修订范围须为editorial或analysis。')
    previous = read(project / ACTIVE).get('revision_id') if (project / ACTIVE).is_file() else None
    baseline = capture(project, label, reason)
    active = dict(revision_id=label, scope=scope, reason=reason.strip(), parent_revision=previous,
                  baseline=baseline.relative_to(project).as_posix(), baseline_sha256=sha(baseline))
    write(project / ACTIVE, active)
    return dict(status='REVISION_STARTED', **active, models_run=False,
                note='原稿已保存；工作副本可继续编辑，旧交付与原审签保留，不自动启动分析。')


def active(project):
    project = Path(project).resolve()
    path = project / ACTIVE
    if not path.is_file():
        return None
    value = read(path)
    label = _label(value.get('revision_id'))
    expected = BASE + '/' + label + '.json'
    if value.get('scope') not in {'editorial', 'analysis'} or value.get('baseline') != expected:
        raise ValueError('当前修订记录的范围或基线版本无效。')
    if not (project / expected).is_file() or sha(project / expected) != value.get('baseline_sha256'):
        raise ValueError('修订基线记录缺失或改变。')
    return value


def check(project):
    project = Path(project).resolve()
    current = active(project)
    if current is None:
        return dict(status='NO_ACTIVE_REVISION', models_run=False)
    baseline = read(project / current['baseline'])
    old, new = baseline['files'], _files(project)
    changed = sorted(p for p in old.keys() | new.keys() if old.get(p) != new.get(p))
    scientific = []
    for name in changed:
        if name == '代码/analysis.R':
            if not (project / name).is_file() or scientific_sha(project / name) != baseline['scientific_sha256']:
                scientific.append(name)
        elif name.startswith(('结果/', '代码/')) or (
            name.startswith('方案/') and name not in {'方案/证据布局.json', '方案/文稿事实.json'}):
            scientific.append(name)
    for fingerprint in set(old.values()):
        obj = project / BASE / 'objects' / fingerprint[:2] / fingerprint
        if not obj.is_file() or sha(obj) != fingerprint:
            raise ValueError('保留版本的源文件缺失或损坏，不能据此恢复。')
    return dict(status='REVISION_CHECKED', revision_id=current['revision_id'], changed_files=changed,
                scientific_changes=scientific, scope_mismatch=bool(scientific and current['scope'] == 'editorial'),
                review_scope=['results', 'delivery'] if scientific or current['scope'] == 'analysis' else ['delivery'],
                rerun_required=bool(scientific), models_run=False,
                note='分析变更先判受影响块；新增计算须显式执行，文字修订不要求重复全量计算。')


def review_id(project, phase):
    value = active(project)
    return value['revision_id'] if value and (phase == 'delivery' or value['scope'] == 'analysis') else ''


def review_binding(project, phase):
    if not review_id(project, phase):
        return {}
    checked = check(project)
    if checked['scope_mismatch']:
        raise ValueError('文字修订已经改变分析，请先另开analysis范围版本；不能复用旧结果审阅。')
    project = Path(project)
    value = active(project)
    sources = {ACTIVE: sha(project / ACTIVE), value['baseline']: value['baseline_sha256']}
    # 新一轮仍提供原意见，防止通过新版本忘掉尚未解决的问题。
    old_review = read(project / value['baseline'])['files'].get('复核/集中审阅_' + phase + '.json')
    if old_review:
        name = BASE + '/objects/' + old_review[:2] + '/' + old_review
        sources[name] = old_review
    return sources


def restore(project, label, output):
    """恢复到全新内部目录供比对，不覆盖工作副本或已交付文件。"""
    project, output = Path(project).resolve(), Path(output).resolve()
    _label(label)
    allowed = project / BASE / '恢复'
    if not output.is_relative_to(allowed) or output == allowed or output.exists():
        raise ValueError('只能恢复到稿件版本/恢复下的全新目录。')
    record = read(project / BASE / (label + '.json'))
    objects = []
    for name, fingerprint in record['files'].items():
        target = (output / name).resolve()
        if not target.is_relative_to(output) or not re.fullmatch(r'[a-f0-9]{64}', fingerprint):
            raise ValueError('版本中的源路径或指纹无效。')
        source = project / BASE / 'objects' / fingerprint[:2] / fingerprint
        if not source.is_file() or sha(source) != fingerprint:
            raise ValueError('源对象缺失或损坏，不能恢复。')
        objects.append((source, target))
    output.mkdir(parents=True, exist_ok=False)
    for source, target in objects:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    return dict(status='REVISION_RESTORED', directory=str(output), files=len(objects), models_run=False)
