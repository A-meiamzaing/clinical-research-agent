"""明确字段到文档的映射；不计算科研统计量。"""
from __future__ import annotations
import csv
import json
import hashlib
from pathlib import Path

CONTRACTS = {
    'baseline': ('characteristic', 'All', 'Q1', 'Q2', 'Q3', 'Q4'),
    'effects': ('model', 'term', 'measure', 'estimate', 'lower', 'upper', 'p', 'n', 'events'),
    'risks': ('time_horizon', 'population', 'method', 'contrast', 'estimate', 'lower', 'upper', 'unit'),
    'counts': ('step', 'n'),
}


def validate_rows(rows, columns):
    columns = tuple(columns)
    if not columns or len(set(columns)) != len(columns):
        raise ValueError('列名必须非空且唯一。')
    if not rows:
        raise ValueError('表格没有数据，不生成空表冒充结果。')
    for index, row in enumerate(rows, 2):
        if not isinstance(row, dict) or None in row or set(row) != set(columns):
            raise ValueError(f'第{index}行字段不匹配，不能按位置猜测或丢弃列。')
        if row.get(columns[0]) is None or not str(row[columns[0]]).strip():
            raise ValueError(f'第{index}行缺少{columns[0]}标签。')
        if any(value is None or not str(value).strip() for value in row.values()):
            raise ValueError(f'第{index}行字段不足；如不适用须明确填写NA。')
    return rows


def read_table(path, kind='baseline', columns=None):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        expected = tuple(columns) if columns is not None else CONTRACTS[kind]
        if columns is None and kind == 'baseline' and reader.fieldnames:
            if not {'characteristic', 'All'}.issubset(reader.fieldnames):
                raise ValueError('基线表必须有characteristic和All具名字段。')
            expected = ('characteristic', 'All') + tuple(
                name for name in reader.fieldnames if name not in {'characteristic', 'All'})
        if (not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames))
                or any(not name.strip() for name in reader.fieldnames)
                or set(reader.fieldnames) != set(expected)):
            raise ValueError('CSV表头缺失、重复或不匹配；必须明确映射字段。')
        return validate_rows(list(reader), expected)


def add_named_table(document, rows, columns, labels=None):
    """字段查名填表，支持输入字典顺序变化，拒绝缺字段和空行名。"""
    from agent.writing.table_styles import apply_three_line
    columns = tuple(columns)
    validate_rows(rows, columns)
    labels = labels or {}
    if set(labels) - set(columns):
        raise ValueError('显示标签包含不存在的字段。')
    table = document.add_table(rows=1, cols=len(columns))
    for index, name in enumerate(columns):
        table.rows[0].cells[index].text = labels.get(name, name)
    for source in rows:
        cells = table.add_row().cells
        for index, name in enumerate(columns):
            cells[index].text = str(source[name])
    apply_three_line(table)
    return table


def build_frameworks(root):
    """只生成内部空框架，保留用户参考原件和全部历史产物。"""
    from agent.delivery.documents import patch_document
    root = Path(root)
    out = root / '模板/轻量版'
    out.mkdir(parents=True, exist_ok=True)
    reference = root / '模板/Frontiers_指定参考原件.docx'
    if not reference.is_file():
        raise ValueError('缺少用户指定Frontiers参考原件。')
    record_path = out / '框架清单.json'
    reference_hash = hashlib.sha256(reference.read_bytes()).hexdigest()
    if record_path.is_file():
        previous = json.loads(record_path.read_text(encoding='utf-8'))
        if previous.get('source_reference_sha256') != reference_hash:
            raise ValueError('参考模板版本改变，不能把旧框架重新标成新版本。')
    manifests = {}
    common = [('title', '[TEMPLATE] Clinical cohort manuscript'),
              ('author', '[TEMPLATE] Verified authors and affiliations'),
              ('abstract_heading', 'Abstract'),
              ('body', '[TEMPLATE] Background; Methods; Results; Conclusion.'),
              ('body', '[TEMPLATE] Keywords')]
    for name, chinese, rows in (
        ('manuscript', False, common + [(r, t) for title in ('Introduction', 'Methods', 'Results',
            'Discussion', 'Conclusion', 'Declarations', 'References', 'Figure legends')
            for r, t in [('h1', title), ('body', '[TEMPLATE] Insert verified study content.')]]),
        ('中文稿', True, [('title', '[模板] 临床队列研究稿'), ('author', '[模板] 经核实的作者信息')]
            + [(r,t) for title in ('摘要', '引言', '方法', '结果', '讨论与机制', '结论', '声明', '参考文献', '图表说明')
               for r,t in [('h1',title), ('body','[模板] 根据真实研究填写。')]]),
        ('cover_letter', False, [('title','[TEMPLATE] Cover letter'), ('body','[TEMPLATE] Editor and preferred Q2 journal'),
            ('body','[TEMPLATE] Question, evidence and specific contribution.'),
            ('body','[TEMPLATE] Only verified authorship, ethics and submission declarations.')]),
        ('supplementary_material', False, [('title','[TEMPLATE] Supplementary material')]
            + [(r,t) for title in ('Supplementary Methods','Supplementary Tables','Supplementary Figures')
               for r,t in [('h1',title), ('body','[TEMPLATE] Include only applicable verified materials.')]]),
        ('拟投期刊推荐', True, [('title','[模板] 拟投期刊推荐'), ('body','[模板] 二区优先，一区冲刺一至两本。'),
            ('body','[模板] 期刊名称、匹配理由、分区体系及年份、核验来源、日期。')]),
    ):
        path = out / (name + '_框架.docx')
        if not path.exists():
            patch_document(reference, [dict(role=r,text=t) for r,t in rows], path, chinese=chinese)
        manifests[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    for kind, names in CONTRACTS.items():
        path = out / (kind + '_字段.csv')
        if not path.exists():
            with path.open('w', encoding='utf-8-sig', newline='') as stream:
                csv.writer(stream).writerow(names)
    record = dict(kind='TEMPLATE_ONLY', counts_as_completed_paper=False,
        source_reference_sha256=reference_hash,
        documents=manifests, scientific_execution=False, figure_runtime_validation='NOT_RUN')
    record['files'] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                       for p in sorted(out.iterdir()) if p.is_file() and p.name != '框架清单.json'}
    (out / '框架清单.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    return record
