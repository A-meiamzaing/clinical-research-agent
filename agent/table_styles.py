"""三线表的显式OOXML样式及保守审计；不更改数值和文本。"""
from __future__ import annotations
import zipfile
from pathlib import Path
from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
EDGES = ("top", "bottom", "left", "right", "start", "end", "insideH", "insideV")


def _child(parent, name):
    node = parent.find(W + name)
    if node is None:
        node = etree.SubElement(parent, W + name)
    return node


def _border(parent, edge, visible):
    node = _child(parent, edge)
    node.attrib.clear()
    node.set(W + "val", "single" if visible else "nil")
    if visible:
        node.set(W + "sz", "8")
        node.set(W + "color", "000000")


def apply_three_line(table, header_rows=1):
    """显式顶线、表头底线、底线；清除网格/竖线，不保存文档。"""
    element = getattr(table, "_tbl", table)
    rows = element.findall(W + "tr")
    if len(rows) < 2 or not 1 <= header_rows < len(rows):
        raise ValueError("三线表至少需要表头和一行数据，header_rows必须有效。")
    if any(cell.find('.//' + W + 'vMerge') is not None for row in rows for cell in row.findall(W + 'tc')):
        raise ValueError("纵向合并单元格可能跨越表头底线；请先人工确认并重排，未修改表格。")
    if any(row.find(W + 'tblPrEx') is not None for row in rows):
        raise ValueError("存在行级表格属性例外，须先人工解析，未修改表格。")
    props = _child(element, "tblPr")
    for old in list(props):
        if old.tag in {W + "tblStyle", W + "tblLook"}:
            props.remove(old)
    borders = _child(props, "tblBorders")
    _child(props, "tblCellSpacing").set(W + "w", "0")
    _child(props, "tblCellSpacing").set(W + "type", "dxa")
    for edge in EDGES:
        _border(borders, edge, False)
    for i, row in enumerate(rows):
        for cell in row.findall(W + "tc"):
            cell_borders = _child(_child(cell, "tcPr"), "tcBorders")
            for edge in EDGES + ("tl2br", "tr2bl"):
                _border(cell_borders, edge, (i == 0 and edge == "top") or
                        (i in {header_rows - 1, len(rows) - 1} and edge == "bottom"))
    return table


def _visible(node):
    return node is not None and node.get(W + "val", "single") not in {"nil", "none"} and node.get(W + "sz", "1") != "0"


def audit_three_line(docx_path: Path) -> list[dict]:
    """返回问题列表；缺显式规则或潜在继承样式也不视为通过。"""
    issues = []
    with zipfile.ZipFile(docx_path) as archive:
        parts = [n for n in archive.namelist() if n == "word/document.xml" or
                 n.startswith("word/header") and n.endswith(".xml") or
                 n.startswith("word/footer") and n.endswith(".xml")]
        for part in parts:
            xml = etree.fromstring(archive.read(part))
            for index, table in enumerate(xml.iter(W + "tbl"), 1):
                base = dict(file=Path(docx_path).name, part=part, table=index)
                rows = table.findall(W + "tr")
                if any(cell.find('.//' + W + 'vMerge') is not None for row in rows for cell in row.findall(W + 'tc')):
                    issues.append({**base, "issue": "存在纵向合并单元格，须人工核查表头边界"})
                if any(row.find(W + 'tblPrEx') is not None for row in rows):
                    issues.append({**base, "issue": "存在行级边框例外，不能确认三线表"})
                if len(rows) < 2:
                    issues.append({**base, "issue": "表头和数据不足，无法形成三条边界线"})
                    continue
                props = table.find(W + "tblPr")
                borders = props.find(W + "tblBorders") if props is not None else None
                if borders is None or any(borders.find(W + edge) is None for edge in EDGES):
                    issues.append({**base, "issue": "边框继承或默认样式未显式解析，不能确认三线表"})
                    continue
                if any(_visible(borders.find(W + edge)) for edge in ("top", "bottom")):
                    issues.append({**base, "issue": "表级顶底线可能与单元格顶底线重复；应以单元格显式边界形成三条线"})
                if any(_visible(borders.find(W + edge)) for edge in EDGES if edge not in {"top", "bottom"}):
                    issues.append({**base, "issue": "存在竖线或内部网格"})
                header_boundaries = []
                explicit_cells = True
                for ri, row in enumerate(rows):
                    cells = row.findall(W + "tc")
                    bottom = []
                    for cell in cells:
                        cp = cell.find(W + "tcPr")
                        cb = cp.find(W + "tcBorders") if cp is not None else None
                        if cb is None or any(cb.find(W + edge) is None for edge in EDGES):
                            explicit_cells = False
                        if ri == 0 and (cb is None or not _visible(cb.find(W + 'top'))):
                            issues.append({**base, "issue": "缺少单元格显式表顶线"})
                        if ri == len(rows)-1 and (cb is None or not _visible(cb.find(W + 'bottom'))):
                            issues.append({**base, "issue": "缺少单元格显式表底线"})
                        for edge in EDGES + ("tl2br", "tr2bl"):
                            if edge != "bottom" and not (edge == "top" and ri == 0) and cb is not None and _visible(cb.find(W + edge)):
                                issues.append({**base, "row": ri + 1, "issue": "单元格存在额外边线或竖线"})
                        bottom.append(cb is not None and _visible(cb.find(W + "bottom")))
                    if any(bottom) and ri != len(rows) - 1:
                        if not all(bottom):
                            issues.append({**base, "row": ri + 1, "issue": "表头分隔线不连续"})
                        header_boundaries.append(ri)
                if len(header_boundaries) != 1 or header_boundaries[0] >= len(rows) - 1:
                    issues.append({**base, "issue": "必须只有一条表头底线，且不能位于最后数据行"})
                if not explicit_cells:
                    issues.append({**base, "issue": "单元格样式未显式覆盖，存在继承边框不确定性"})
    return issues
