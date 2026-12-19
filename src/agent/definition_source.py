"""唯一结局码表编译为显式R常量；不读取或转换个体诊断数据。"""
from pathlib import Path
import hashlib
import json
import re


SOURCE = '方案/结局码表.json'
BEGIN, END = '# 码表开始', '# 码表结束'
NAMES = ('primary_codes', 'broad_codes', 'candidate_regex')


def _codes(value, key):
    items = value.get(key)
    if not isinstance(items, list) or not items:
        raise ValueError('码表须有非空列表：' + key)
    normalized = []
    for code in items:
        if not isinstance(code, str) or not re.fullmatch(r'[A-Z][0-9]{2}(?:\.?[A-Z0-9]{1,4})?', code):
            raise ValueError('ICD-10码格式非法：' + repr(code))
        normalized.append(code.replace('.', ''))
    if len(normalized) != len(set(normalized)):
        raise ValueError('码表存在重复码（含去点号后重复）：' + key)
    return sorted(normalized)


def normalized_definition(value):
    if (not isinstance(value, dict) or value.get('version') != 1
            or value.get('coding_system') != 'ICD-10'
            or value.get('dot_policy') != 'remove_for_constants_only'):
        raise ValueError('须明确version=1、ICD-10及仅配置常量去点号策略。')
    primary, broad = _codes(value, 'primary_codes'), _codes(value, 'broad_codes')
    if not set(primary).issubset(broad):
        raise ValueError('宽定义必须覆盖全部主定义代码。')
    # 仅明确列出的完整代码匹配；不将A41隐式展开为A410等。
    regex = r'(^|\|)(' + '|'.join(broad) + r')(\||$)'
    return {'primary_codes': primary, 'broad_codes': broad, 'candidate_regex': regex}


def compile_definition(value):
    normalized = normalized_definition(value)
    quote = lambda text: json.dumps(text, ensure_ascii=True)
    lines = [BEGIN]
    for name in ('primary_codes', 'broad_codes'):
        lines.append(name + ' <- c(' + ', '.join(quote(x) for x in normalized[name]) + ')')
    lines.append('candidate_regex <- ' + quote(normalized['candidate_regex']))
    lines.append(END)
    return '\n'.join(lines) + '\n'


def audit_r(code, value):
    expected = compile_definition(value)
    code = code.replace('\r\n', '\n')
    begins = list(re.finditer(r'(?m)^' + re.escape(BEGIN) + r'\s*$', code))
    ends = list(re.finditer(r'(?m)^' + re.escape(END) + r'\s*$', code))
    if len(begins) != 1 or len(ends) != 1 or begins[0].start() >= ends[0].start():
        raise ValueError('R须有唯一完整的单一事实源码表片段。')
    start, finish = begins[0].start(), ends[0].end()
    actual = code[start:finish].rstrip() + '\n'
    if actual != expected:
        raise ValueError('R主/宽代码向量或预筛正则与权威码表不一致。')
    outside = code[:start] + code[finish:]
    for name in NAMES:
        if re.search(r'(?m)(?:^|;)\s*' + name + r'\s*(?:<-|=(?!=)|<<-)', outside):
            raise ValueError('码表常量不得在派生片段外重新赋值：' + name)
    return {'status': 'DEFINITION_BOUND',
            'fragment_sha256': hashlib.sha256(expected.encode('utf-8')).hexdigest(),
            'scientific_acceptance': False}


def validate_project_definition(project, codes):
    base = Path(project).resolve()
    path = (base / SOURCE).resolve()
    if not path.is_relative_to(base):
        raise ValueError('结局码表路径越界。')
    if not path.exists():
        return {'status': 'NOT_CONFIGURED', 'sources': {}}
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(codes, dict) or not all(isinstance(x, str) for x in codes.values()):
        raise ValueError('须传入实际R代码块字典。')
    checked = audit_r('\n'.join(codes.values()), value)
    checked['sources'] = {SOURCE: hashlib.sha256(path.read_bytes()).hexdigest()}
    return checked
