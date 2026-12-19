"""检查既有聚合结果的数值范围；不分析个体科研数据。"""
import csv
import math
import re
from pathlib import Path


def issues(project):
    path = Path(project) / '结果/主要结果汇总.csv'
    if not path.is_file():
        return []
    problems = []
    values = {}
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if not {'metric', 'value'}.issubset(reader.fieldnames or []):
            return ['主要结果汇总缺metric/value列。']
        for line, row in enumerate(reader, 2):
            name = row.get('metric', '')
            if None in row or not name or name in values:
                problems.append(f'{path.name}:{line}记录错位或指标名称重复/缺失')
                continue
            try:
                value = float(row.get('value', ''))
            except (ValueError, TypeError):
                problems.append(f'{path.name}:{line} {name}不是可核对的数值')
                continue
            values[name] = value
            if not math.isfinite(value):
                problems.append(f'{path.name}:{line} {name}不是有限数值')
            if re.search(r'^p_|_p$|_p_|^ph_global_p', name) and not 0 <= value <= 1:
                problems.append(f'{path.name}:{line} {name}={value}，P值须在[0,1]')
            if name in {'analytic_n', 'sepsis_events', 'model3_parameters'} and (value < 0 or not value.is_integer()):
                problems.append(f'{path.name}:{line} {name}须为非负整数')
            if name.endswith('_hr') and value <= 0:
                problems.append(f'{path.name}:{line} {name}风险比须为正数')
    if 'analytic_n' in values and 'sepsis_events' in values and values['sepsis_events'] > values['analytic_n']:
        problems.append('首次事件人数超过分析人数。')
    for name, value in values.items():
        if name.endswith('_hr'):
            lower, upper = values.get(name[:-3] + '_lower'), values.get(name[:-3] + '_upper')
            if lower is not None and upper is not None and not 0 < lower <= value <= upper:
                problems.append(name + '的区间顺序错误或不包含估计值。')
    return problems
