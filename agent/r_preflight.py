"""R输入合同与昂贵模块预检；不读取个体数据，不信任自填PASS。"""
from pathlib import Path
import hashlib
import json
import re


CONTRACT = '方案/R输入合同.json'


def _file(project, relative):
    base = Path(project).resolve()
    path = (base / relative).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise ValueError('预检文件缺失或越界：' + relative)
    return path


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_contract(project):
    """只检元信息结构；实际类型、编码与主键仍由R核查。"""
    path = _file(project, CONTRACT)
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    if value.get('version') != 1 or not isinstance(value.get('files'), list) or not value['files']:
        raise ValueError('R输入合同须version=1及非空files。')
    names = []
    for item in value['files']:
        for key in ('name', 'format', 'encoding', 'record_unit', 'measurement_time'):
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise ValueError('R输入合同缺少：' + key)
        names.append(item['name'])
        fields = item.get('fields')
        if not isinstance(fields, list) or not fields:
            raise ValueError('R输入合同缺少字段合同。')
        field_names = []
        for field in fields:
            for key in ('name', 'type', 'unit', 'coding'):
                if not isinstance(field.get(key), str) or not field[key].strip():
                    raise ValueError('R字段合同缺少：' + key)
            if not isinstance(field.get('missing_values'), list):
                raise ValueError('R字段须明确missing_values列表。')
            if field['type'].lower() in {'date', 'datetime'} and not field.get('date_format'):
                raise ValueError('R日期字段须明确date_format。')
            if field['type'].lower() == 'factor' and not field.get('reference'):
                raise ValueError('R因子字段须明确reference。')
            field_names.append(field['name'])
        if len(field_names) != len(set(field_names)):
            raise ValueError('R输入合同字段重复。')
        key = item.get('primary_key')
        if not isinstance(key, list) or not key or not set(key).issubset(field_names):
            raise ValueError('主键须为已声明字段的非空列表。')
    if len(names) != len(set(names)):
        raise ValueError('R输入合同文件名重复。')
    joins = value.get('joins', [])
    if not isinstance(joins, list):
        raise ValueError('joins须为列表。')
    if len(names) > 1 and not joins:
        raise ValueError('多文件须明确连接关系joins。')
    for join in joins:
        if (join.get('left') not in names or join.get('right') not in names
                or not join.get('keys') or join.get('relationship') not in
                {'one-to-one', 'one-to-many', 'many-to-one'}):
            raise ValueError('连接关系缺少来源、键或基数。')
        for name in (join['left'], join['right']):
            known = next(x for x in value['files'] if x['name'] == name)
            if not set(join['keys']).issubset({x['name'] for x in known['fields']}):
                raise ValueError('连接键不在对应文件字段中。')
    return {'status': 'STRUCTURE_CHECKED', 'sources': {CONTRACT: _sha(path)},
            'files': len(names), 'data_values_checked': False,
            'scientific_acceptance': False}


def _competing_calls(code):
    """只识别直接调用，忽略注释与字符串；不冒充通用R静态证明。"""
    cleaned, quote, escaped, comment = [], None, False, False
    for char in code:
        if comment:
            if char == '\n':
                comment = False
                cleaned.append(char)
            continue
        if quote:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == quote:
                quote = None
            cleaned.append(' ')
        elif char in {'"', "'"}:
            quote = char
            cleaned.append(' ')
        elif char == '#':
            comment = True
        else:
            cleaned.append(char)
    return bool(re.search(r'\b(?:finegray|crr|FGR)\s*\(', ''.join(cleaned)))


def validate_project(project, plan, codes=None):
    result = validate_contract(project)
    expensive = []
    for block in plan.get('blocks', []):
        kind = block.get('kind', '').lower().replace('-', '').replace('_', '')
        code = (codes or {}).get(block.get('id'), '')
        if kind in {'finegray', 'expensive'} or _competing_calls(code):
            if not isinstance(block.get('preflight'), str) or not block['preflight']:
                raise ValueError('昂贵模块须声明实际R预检脚本：' + str(block.get('id')))
            _file(project, block['preflight'])
            expensive.append(block['id'])
    result['expensive_blocks'] = expensive
    return result


R_BEFORE_FIT = '''
# 输入：诊断对象
# 处理：核对状态
# 输出：状态人数
print(table(diagnostic_data$status, useNA = "always"))
if (!is.factor(diagnostic_data$status) ||
    !identical(levels(diagnostic_data$status), c("censor", "sepsis", "death"))) {
  stop("状态须依次为censor/sepsis/death")
}
if (anyNA(diagnostic_data$status) || any(table(diagnostic_data$status) == 0)) {
  stop("诊断样本状态缺失或缺少事件类别")
}
# 输入：诊断公式
# 处理：禁止删行
# 输出：矩阵维度
options(na.action = "na.fail")
options(warn = 2)
diagnostic_matrix <- model.matrix(diagnostic_formula, data = diagnostic_data)
print(dim(diagnostic_matrix))
if (nrow(diagnostic_matrix) != nrow(diagnostic_data) ||
    anyNA(diagnostic_matrix) || any(!is.finite(diagnostic_matrix))) {
  stop("诊断矩阵删行或含缺失与非有限值")
}
# 输入：设计矩阵
# 处理：检查矩阵秩
# 输出：秩与列数
diagnostic_rank <- qr(diagnostic_matrix)$rank
print(c(rank = diagnostic_rank, columns = ncol(diagnostic_matrix)))
if (diagnostic_rank < ncol(diagnostic_matrix)) {
  print(colnames(diagnostic_matrix)[qr(diagnostic_matrix)$pivot[
    seq.int(diagnostic_rank + 1L, ncol(diagnostic_matrix))]])
  stop("设计矩阵不满秩；不得自动删列")
}
'''

R_AFTER_FIT = '''
# 输入：拟合对象
# 处理：核对收敛
# 输出：技术诊断
if (!inherits(diagnostic_fit, "coxph") && !inherits(diagnostic_fit, "crr")) {
  stop("诊断须产生真实coxph或crr模型")
}
if (inherits(diagnostic_fit, "crr") && !isTRUE(diagnostic_fit$converged)) {
  stop("Fine-Gray诊断未收敛")
}
if (!is.null(diagnostic_fit$fail)) stop("模型诊断失败")
if (inherits(diagnostic_fit, "crr")) {
  diagnostic_coef <- diagnostic_fit$coef
  diagnostic_vcov <- diagnostic_fit$var
} else {
  diagnostic_coef <- coef(diagnostic_fit)
  diagnostic_vcov <- vcov(diagnostic_fit)
}
print(c(coefficients = length(diagnostic_coef), variance_rows = nrow(diagnostic_vcov)))
if (!length(diagnostic_coef) || any(!is.finite(diagnostic_coef)) ||
    any(!is.finite(diagnostic_vcov)) || any(diag(diagnostic_vcov) <= 0)) {
  stop("模型系数或方差异常")
}
print("TECHNICAL_PREFLIGHT_COMPLETED")
'''


def prepare_check(project, block, code):
    """主执行器必须实际运行返回脚本；退出码/控制台由主执行器保存。"""
    contract = validate_contract(project)
    relative = block.get('preflight')
    if not isinstance(relative, str) or not relative:
        raise ValueError('缺少实际R预检脚本。')
    path = _file(project, relative)
    source = path.read_text(encoding='utf-8-sig')
    markers = list(re.finditer(r'(?m)^# @fit\s*$', source))
    if len(markers) != 1:
        raise ValueError('预检脚本须有唯一独立行 # @fit。')
    marker = markers[0]
    before, after = source[:marker.start()], source[marker.end():]
    if not re.search(r'\bdiagnostic_data\s*(?:<-|=)', before) or not re.search(
            r'\bdiagnostic_formula\s*(?:<-|=)', before):
        raise ValueError('拟合前须显式建立diagnostic_data与diagnostic_formula。')
    if not re.search(r'\bdiagnostic_fit\s*(?:<-|=)\s*(?:(?:survival|cmprsk)::)?(?:coxph|crr)\s*\(', after):
        raise ValueError('拟合后须由coxph或crr实际建立diagnostic_fit。')
    if re.search(r'\b(?:crr|finegray|FGR|coxph)\s*\(', before):
        raise ValueError('昂贵拟合必须在矩阵秩检查之后。')
    script = before + '\n' + R_BEFORE_FIT + '\n' + after + '\n' + R_AFTER_FIT
    sources = {**contract['sources'], relative: _sha(path),
               'block_code': hashlib.sha256(code.encode('utf-8')).hexdigest()}
    return {'script': script, 'sources': sources,
            'checks': ['status_levels', 'complete_design_matrix', 'matrix_rank',
                       'fit_class', 'convergence', 'finite_coefficients_and_variance'],
            'scientific_acceptance': False}
