"""显式路径/变量置换，只用于比较源码，不执行或改变研究代码。"""
from __future__ import annotations

import ast
import ntpath
import re

TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`[^`]*`|[A-Za-z.][A-Za-z0-9._]*|.', re.S)
KEYWORDS = set('if else repeat while function for in next break TRUE FALSE NULL Inf NaN NA NA_integer_ NA_real_ NA_complex_ NA_character_'.split())


def normalize(code, substitutions):
    if not isinstance(substitutions, list):
        raise ValueError('substitutions须为明确列表。')
    tokens = TOKEN.findall(code)
    identifiers = {x for x in tokens if re.fullmatch(r'(?!\.[0-9])[A-Za-z.][A-Za-z0-9._]*', x)}
    callable_names = {x for i, x in enumerate(tokens) if re.fullmatch(r'[A-Za-z.][A-Za-z0-9._]*', x)
                      and next((t for t in tokens[i+1:] if not t.isspace()), None) == '('}
    variables, paths = {}, {}
    seen_targets = set()
    for entry in substitutions:
        if not isinstance(entry, dict) or any(not isinstance(entry.get(k), str) or not entry[k].strip()
                                             for k in ('kind', 'source', 'target', 'reason')):
            raise ValueError('置换缺类型、来源、目标或实际理由。')
        source, target = entry['source'], entry['target']
        if entry['kind'] == 'variable':
            if any(not re.fullmatch(r'(?!\.[0-9])[A-Za-z.][A-Za-z0-9._]*', x) or x in KEYWORDS
                   for x in (source, target)) or source not in identifiers:
                raise ValueError('变量置换只能是原稿已有完整变量名，不能是常量、关键字或公式。')
            if source in callable_names or target in callable_names:
                raise ValueError('不能用变量置换更改函数名称。')
            if source in variables or ('variable', target) in seen_targets:
                raise ValueError('置换重复或将不同变量合并，须独立评议。')
            variables[source] = target
        elif entry['kind'] == 'path':
            try:
                old, new = ast.literal_eval(source), ast.literal_eval(target)
            except (ValueError, SyntaxError):
                raise ValueError('路径须为完整引号字符串。') from None
            if not all(isinstance(x, str) and (x.startswith('/') or ntpath.isabs(x)) for x in (old, new)):
                raise ValueError('路径置换只允许完整绝对文件路径。')
            if ntpath.basename(old).lower() != ntpath.basename(new).lower():
                raise ValueError('路径置换不能偷换输入文件名。')
            if source not in tokens or source in paths or ('path', target) in seen_targets:
                raise ValueError('路径未出现或置换重复。')
            paths[source] = target
        else:
            raise ValueError('只能明确置换variable或path。')
        seen_targets.add((entry['kind'], target))
    output = []
    for token in tokens:
        if token in paths:
            output.append(paths[token])
        elif token in variables:
            output.append(variables[token])
        elif token.startswith(('"', "'")):
            try:
                literal = ast.literal_eval(token)
            except (ValueError, SyntaxError):
                literal = None
            output.append(token[0] + variables[literal] + token[-1] if literal in variables else token)
        else:
            output.append(token)
    return ''.join(output)
