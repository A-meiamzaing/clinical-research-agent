"""Conservative, non-executing R style and source-line provenance checks.

STATIC_OK is only a mechanical result. Task equivalence, readability and real
reproduction require a separate reviewer and actual execution evidence.
"""
from __future__ import annotations

import ast
import difflib
import hashlib
import json
import re
from pathlib import Path


def _lex(text):
    """Return strings-masked code, literal-preserving lines and comments."""
    masked = list(text)
    comments = []
    index = 0
    line = 1
    quote = None
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\" and index + 1 < len(text):
                masked[index] = " "
                index += 1
                if text[index] != "\n":
                    masked[index] = " "
                else:
                    line += 1
            elif char == quote:
                masked[index] = " "
                quote = None
            elif char != "\n":
                masked[index] = " "
            else:
                line += 1
            index += 1
            continue
        # R raw strings can contain quotes, hashes and escape-free delimiters.
        raw = re.match(r'[rR]"(-*)([([{])', text[index:])
        if raw:
            closing = {"(": ")", "[": "]", "{": "}"}[raw.group(2)] + raw.group(1) + '"'
            finish = text.find(closing, index + len(raw.group()))
            if finish < 0:
                raise ValueError(f"第{line}行：未闭合R原始字符串")
            end = finish + len(closing)
            for position in range(index, end):
                if text[position] != "\n":
                    masked[position] = " "
            line += text[index:end].count("\n")
            index = end
            continue
        if char in "\"'":
            quote = char
            masked[index] = " "
        elif char == "#":
            end = text.find("\n", index)
            if end < 0:
                end = len(text)
            comments.append((line, text[index + 1:end]))
            masked[index:end] = " " * (end - index)
            index = end
            continue
        elif char == "\n":
            line += 1
        index += 1
    if quote:
        raise ValueError(f"第{line}行：未闭合字符串")
    # Slice original lines at comments while preserving all literal contents.
    actual = text.splitlines()
    for number, comment in comments:
        actual[number - 1] = actual[number - 1][:-len(comment) - 1] if comment else actual[number - 1][:-1]
    return "".join(masked).replace("`", " "), actual, comments


def trusted_official_helpers():
    """登记当前官方现成工具；仅导入允许，不放宽研究脚本规则。"""
    skill_root = (Path.home() / '.agents/skills/nature-figure').resolve()
    helper = skill_root / 'scripts/panel_alignment.R'
    # 禁止以同名文件链接导入官方目录外的本地替代实现。
    if not helper.is_file():
        return {}
    if helper.resolve() != helper or not helper.resolve().is_relative_to(skill_root):
        raise ValueError('nature-figure官方helper不能链接到替代实现。')
    return {str(helper): hashlib.sha256(helper.read_bytes()).hexdigest()}


def _trusted_helper_call(text, code, found, trusted_helpers):
    """仅信任明确登记的已安装官方helper，不展开或执行被导入代码。"""
    if not trusted_helpers or not found.group().lstrip().startswith('source'):
        return False
    prefix = code[:found.start()].rstrip()
    if prefix.endswith(('$', '@')) or (prefix.endswith('::') and not re.search(r'\bbase::$', prefix)):
        return False
    call = re.match(r'''source\s*\(\s*((?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'))\s*\)''', text[found.start():])
    if not call:
        return False
    try:
        literal = ast.literal_eval(call.group(1))
        path = Path(literal)
        official = (Path.home() / '.agents/skills/nature-figure').resolve() / 'scripts/panel_alignment.R'
        if not path.is_absolute() or path != official or path.resolve() != official or not path.is_file():
            return False
        expected = trusted_helpers.get(str(official))
        return isinstance(expected, str) and hashlib.sha256(path.read_bytes()).hexdigest() == expected
    except (ValueError, SyntaxError, OSError, TypeError, AttributeError):
        return False


def audit_source(text, trusted_helpers=None):
    """Check forbidden constructs and <=10 visible-character comments."""
    issues = []
    try:
        code, _, comments = _lex(text)
    except ValueError as error:
        return _result([{"code": "LEXICAL_ERROR", "line": None, "message": str(error)}])
    patterns = {
        "CUSTOM_FUNCTION": (r"\bfunction\s*\(|\\\s*\(", "不允许自定义函数或匿名函数"),
        "LOOP": (r"\b(?:for|while)\s*\(|\brepeat\b", "不允许循环"),
        "ITERATION": (r"\b(?:[lsvmtre]apply|apply|replicate|Reduce|Filter|Find|Position|Map|Vectorize|walk\w*|p?map\w*|future_\w*(?:apply|map\w*)|par[LS]?apply|parSapply|parApply|clusterApply\w*|clusterMap|mc[lsm]apply|mcMap|foreach|iwalk\w*|imap\w*|across|[cp]walk)\s*\(|%do(?:par)?%", "不允许批量迭代代替循环"),
        "ERROR_WRAPPER": (r"\b(?:tryCatch|try|withCallingHandlers|suppressWarnings|suppressMessages)\s*\(", "不允许异常兼容或吞错封装"),
        "METAPROGRAMMING": (r"\b(?:eval|evalq|parse|do\.call|source|sys\.source|get|mget|assign|match\.fun)\s*\(", "动态执行或选名需展开为明确代码"),
        "PACKED_STATEMENTS": (r";", "不允许分号压缩多个语句，逐行展开"),
        "AUTOMATIC_COLUMNS": (r"\b(?:contains|starts_with|ends_with|matches|where|everything|any_of)\s*\(", "不允许自动选列，逐项明确字段"),
    }
    for name, (pattern, message) in patterns.items():
        for found in re.finditer(pattern, code):
            if name == 'METAPROGRAMMING' and _trusted_helper_call(text, code, found, trusted_helpers):
                continue
            issues.append({"code": name, "line": code.count("\n", 0, found.start()) + 1, "message": message})
    for number, comment in comments:
        count = len(re.sub(r"[\s#]", "", comment))
        if count > 10:
            issues.append({"code": "LONG_COMMENT", "line": number, "message": f"注释{count}字，超过10字"})
    return _result(issues)


def _result(issues, **extra):
    return {"status": "REVISE" if issues else "STATIC_OK", "issues": issues,
            "semantic_review": "PENDING", "scientific_acceptance": False, **extra}


def _range(value, length):
    if (not isinstance(value, list) or len(value) != 2
            or any(type(item) is not int for item in value)
            or not 1 <= value[0] <= value[1] <= length):
        raise ValueError("行范围必须是文件内的[start,end]闭区间")
    return range(value[0], value[1] + 1)


def _lines(text):
    _, actual, _ = _lex(text)
    return {number: line.strip() for number, line in enumerate(actual, 1) if line.strip()}


def _resolve(root, value):
    path = Path(value)
    return path.resolve() if path.is_absolute() else (root / path).resolve()


def audit_mapping(root, script_path, mapping_path, trusted_helpers=None):
    """Audit a complete line mapping; trusted source allowlisting is the gate's job.

    Any insertion/deletion/replacement counts, including field/path changes.
    Whitespace within a code line is retained, to avoid changing literal values.
    Only leading/trailing indentation and standalone comments are ignored.
    """
    root = Path(root).resolve()
    script_path = _resolve(root, script_path)
    mapping_path = _resolve(root, mapping_path)
    issues = []
    reports = []
    try:
        raw = script_path.read_bytes()
        text = raw.decode("utf-8-sig")
        result = audit_source(text, trusted_helpers=trusted_helpers)
        issues.extend(result["issues"])
        mapping = json.loads(mapping_path.read_text(encoding="utf-8-sig"))
        if not isinstance(mapping, dict):
            raise ValueError("映射必须是JSON对象")
        if type(mapping.get("version")) is not int or mapping["version"] != 1:
            raise ValueError("映射版本必须为1")
        if mapping.get("script_sha256") != hashlib.sha256(raw).hexdigest():
            raise ValueError("现稿指纹不匹配")
        modules = mapping.get("modules")
        if not isinstance(modules, list) or not modules:
            raise ValueError("缺少逐模块映射")
        actual = _lines(text)
        coverage = set()
        used_sources = set()
        ids = set()
        for module in modules:
            if not isinstance(module, dict):
                raise ValueError("每个模块必须是JSON对象")
            ident = module.get("id")
            if not isinstance(ident, str) or not ident.strip() or ident in ids:
                raise ValueError("模块id缺失或重复")
            ids.add(ident)
            if not isinstance(module.get("task"), str) or not module["task"].strip():
                raise ValueError(f"模块{ident}缺少具体任务")
            target_range = _range(module.get("target_lines"), len(text.splitlines()))
            target = {number for number in target_range if number in actual}
            if not target or coverage.intersection(target):
                raise ValueError(f"模块{ident}无执行代码或重复覆盖现稿")
            coverage.update(target)
            current = [actual[number] for number in sorted(target)]
            if module.get("kind") == "new":
                if not isinstance(module.get("reason"), str) or not module["reason"].strip():
                    raise ValueError(f"新增模块{ident}缺少原稿不能支持的具体理由")
                if any(module.get(key) for key in ("source_path", "source_lines", "source_sha256")):
                    raise ValueError(f"新增模块{ident}混入原稿来源，应按对应问题比较")
                reports.append({"id": ident, "kind": "new", "target_code_lines": len(current), "semantic_review": "PENDING"})
                continue
            if module.get("kind") != "adapted":
                raise ValueError(f"模块{ident}类型无效")
            if not isinstance(module.get("source_path"), str) or not module["source_path"].strip():
                raise ValueError(f"模块{ident}缺少原稿路径")
            source = _resolve(root, module["source_path"])
            original_raw = source.read_bytes()
            if hashlib.sha256(original_raw).hexdigest() != module.get("source_sha256"):
                raise ValueError(f"模块{ident}原稿指纹不匹配")
            original_text = original_raw.decode("utf-8-sig")
            original_lines = _lines(original_text)
            source_range = _range(module.get("source_lines"), len(original_text.splitlines()))
            selected = {number for number in source_range if number in original_lines}
            source_keys = {(str(source), number) for number in selected}
            if not selected or used_sources.intersection(source_keys):
                raise ValueError(f"模块{ident}原稿无执行行或重复使用原稿段")
            used_sources.update(source_keys)
            original = [original_lines[number] for number in sorted(selected)]
            raw_changed = sum(max(b-a, d-c) for tag, a, b, c, d in
                difflib.SequenceMatcher(None, original, current, autojunk=False).get_opcodes() if tag != 'equal')
            substitutions = module.get("substitutions", [])
            if substitutions:
                from agent.analysis.r_substitutions import normalize
                original = list(_lines(normalize("\n".join(original), substitutions)).values())
            differences = []
            changed = 0
            for tag, start, end, new_start, new_end in difflib.SequenceMatcher(None, original, current, autojunk=False).get_opcodes():
                if tag != "equal":
                    count = max(end - start, new_end - new_start)
                    changed += count
                    differences.append({"kind": tag, "source_code_offsets": [start, end],
                                        "target_code_offsets": [new_start, new_end], "changed_lines": count})
            ratio = changed / len(original)
            reports.append({"id": ident, "kind": "adapted", "original_code_lines": len(original),
                            "changed_code_lines": changed, "change_ratio": ratio,
                            "raw_change_ratio": raw_changed / len(original),
                            "substitutions": substitutions,
                            "differences": differences, "semantic_review": "PENDING"})
            if changed * 10 > len(original):
                issues.append({"code": "OVER_TEN_PERCENT", "module": ident, "line": module["target_lines"][0],
                               "message": f"同问题模块变动{changed}/{len(original)}={ratio:.2%}，超过10%，打回重写"})
        uncovered = sorted(set(actual) - coverage)
        if uncovered:
            issues.append({"code": "UNMAPPED_LINES", "line": uncovered[0], "lines": uncovered,
                           "message": "现稿执行行未全部映射"})
    except (OSError, UnicodeError, ValueError, KeyError, TypeError) as error:
        issues.append({"code": "INVALID_MAPPING", "line": None, "message": str(error)})
    return _result(issues, modules=reports)
