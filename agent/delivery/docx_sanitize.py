"""保留当前正文、有效图片及引用链接，清理模板遗留OOXML部件。"""
from pathlib import Path
import posixpath
from urllib.parse import unquote
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
from lxml import etree as ET

REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
OFFICE = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
CONTENT = 'http://schemas.openxmlformats.org/package/2006/content-types'
CORE = 'http://schemas.openxmlformats.org/package/2006/metadata/core-properties'
DC = 'http://purl.org/dc/elements/1.1/'
WORD = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'


def deterministic_package(parts, stream):
    """字节确定性，不修改可见正文；源版本仍按完整文件hash核验。"""
    parts = dict(parts)
    if 'docProps/core.xml' in parts:
        tree = ET.fromstring(parts['docProps/core.xml'])
        for tag in ('{http://purl.org/dc/terms/}created', '{http://purl.org/dc/terms/}modified'):
            for node in tree.iter(tag):
                node.text = '2000-01-01T00:00:00Z'
        parts['docProps/core.xml'] = _xml(tree)
    with ZipFile(stream, 'w', ZIP_DEFLATED) as archive:
        for name in sorted(parts):
            info = ZipInfo(name, date_time=(2000, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.create_system = 0
            info.external_attr = 0o600 << 16
            archive.writestr(info, parts[name])


def deterministic_save(document, path):
    from io import BytesIO
    raw = BytesIO()
    document.save(raw)
    raw.seek(0)
    with ZipFile(raw) as source:
        parts = {name: source.read(name) for name in source.namelist()}
    with Path(path).open('xb') as stream:
        deterministic_package(parts, stream)


def _owner(name):
    if name == '_rels/.rels':
        return ''
    folder, filename = name.rsplit('/_rels/', 1)
    return folder + '/' + filename[:-5]


def _target(owner, target):
    value = unquote(target).split('#')[0]
    target = posixpath.normpath(value.lstrip('/') if value.startswith('/')
                              else posixpath.join(posixpath.dirname(owner), value))
    if target.startswith('../') or target == '..':
        raise ValueError('DOCX关系目标越出包根目录。')
    return target


def _parts(path):
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError('DOCX存在重复ZIP部件。')
        return {name: archive.read(name) for name in names}


def _scan(parts):
    issues, unused, mailto = [], set(), {}
    referenced_media = set()
    for name, payload in parts.items():
        if not name.endswith('.rels'):
            continue
        owner = _owner(name)
        owner_tree = ET.fromstring(parts[owner]) if owner and owner in parts else None
        used = {v for node in owner_tree.iter() for k, v in node.attrib.items()
                if k.startswith('{' + OFFICE + '}')} if owner_tree is not None else set()
        for rel in ET.fromstring(payload):
            kind, rid = rel.get('Type', ''), rel.get('Id', '')
            target = rel.get('Target', '')
            external = rel.get('TargetMode') == 'External'
            if external and target.lower().startswith('mailto:'):
                mailto.setdefault(name, set()).add(rid)
                issues.append('残留mailto链接：' + owner)
            if kind.endswith('/image') and rid not in used:
                unused.add((name, rid))
                issues.append('未使用图片关系：' + name + '#' + rid)
                continue
            if not external:
                resolved = _target(owner, target)
                if resolved not in parts:
                    issues.append('关系指向缺失部件：' + name + '#' + rid)
                if resolved.startswith('word/media/'):
                    referenced_media.add(resolved)
    orphaned = {n for n in parts if n.startswith('word/media/') and not n.endswith('/')
                and n not in referenced_media}
    issues.extend('孤立媒体：' + n for n in sorted(orphaned))
    if 'docProps/custom.xml' in parts:
        issues.append('残留自定义属性。')
    if 'docProps/core.xml' in parts:
        core = ET.fromstring(parts['docProps/core.xml'])
        for tag in ('{' + DC + '}creator', '{' + CORE + '}lastModifiedBy'):
            if any((node.text or '').strip() for node in core.iter(tag)):
                issues.append('残留作者元数据：' + tag.rsplit('}', 1)[1])
    return issues, unused, mailto, orphaned


def audit(path):
    """只读检查，不把结构通过当作逐页视觉PASS。"""
    return _scan(_parts(path))[0]


def _xml(tree):
    return ET.tostring(tree, encoding='utf-8', xml_declaration=True)


def sanitize(source, output):
    """显式输出新副本，绝不原位改历史稿或覆盖既有文件。"""
    source, output = Path(source), Path(output)
    if source.resolve() == output.resolve() or output.exists():
        raise FileExistsError('净化必须写入不存在的新副本。')
    parts = _parts(source)
    _, unused, mailto, orphaned = _scan(parts)
    removed = orphaned | ({'docProps/custom.xml'} if 'docProps/custom.xml' in parts else set())
    for name in [n for n in parts if n.endswith('.rels')]:
        owner = _owner(name)
        tree = ET.fromstring(parts[name])
        removed_ids = set()
        for rel in list(tree):
            rid = rel.get('Id', '')
            target = None if rel.get('TargetMode') == 'External' else _target(owner, rel.get('Target', ''))
            if (name, rid) in unused or rid in mailto.get(name, set()) or target in removed:
                tree.remove(rel)
                removed_ids.add(rid)
        parts[name] = _xml(tree)
        if owner in parts and removed_ids:
            content = ET.fromstring(parts[owner])
            # 删除旧mailto关系时保留可见文字，不留下悬空r:id。
            for parent in content.iter():
                for child in list(parent):
                    if child.tag == '{' + WORD + '}hyperlink' and child.get('{' + OFFICE + '}id') in removed_ids:
                        position = list(parent).index(child)
                        parent.remove(child)
                        for offset, run in enumerate(list(child)):
                            parent.insert(position + offset, run)
            for node in content.iter():
                for key, value in list(node.attrib.items()):
                    if key.startswith('{' + OFFICE + '}') and value in removed_ids:
                        del node.attrib[key]
            parts[owner] = _xml(content)
    for name in removed:
        parts.pop(name, None)
    if 'docProps/core.xml' in parts:
        tree = ET.fromstring(parts['docProps/core.xml'])
        for tag in ('{' + DC + '}creator', '{' + CORE + '}lastModifiedBy'):
            for node in tree.iter(tag):
                node.text = None
        parts['docProps/core.xml'] = _xml(tree)
    tree = ET.fromstring(parts['[Content_Types].xml'])
    for node in list(tree):
        if node.get('PartName', '').lstrip('/') in removed:
            tree.remove(node)
    parts['[Content_Types].xml'] = _xml(tree)
    remaining = _scan(parts)[0]
    if remaining:
        raise ValueError('净化后仍有结构问题：' + '；'.join(remaining))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('xb') as stream:
        deterministic_package(parts, stream)
    return {'output': str(output), 'removed_parts': sorted(removed),
            'structure_audit': 'PASS', 'visual_review': 'NOT_RUN'}
