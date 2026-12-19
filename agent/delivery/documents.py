"""Python 文档工具：保留用户选定的 Word 参考稿并生成明确标记的内容骨架。"""
from __future__ import annotations

import copy
import csv
import hashlib
import json
import zipfile
from pathlib import Path

from lxml import etree

NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
W = "{" + NS["w"] + "}"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def retain_template(root: Path) -> dict:
    config = json.loads((root / "配置/项目配置.json").read_text(encoding="utf-8"))
    skill = Path(config["template_skill"])
    mapping = json.loads((skill / "artifact-template.json").read_text(encoding="utf-8"))
    reference = skill / mapping["reference"]
    target = root / "模板/Frontiers_指定参考原件.docx"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and sha256(reference) != sha256(target):
        raise ValueError("已保留模板与源模板不同；停止，不自动覆盖。")
    if not target.exists():
        target.write_bytes(reference.read_bytes())
    record = dict(skill=str(skill), reference=str(reference), retained_copy=str(target),
                  sha256=sha256(reference), user_selected=True,
                  counts_as_completed_paper=False,
                  note="仅沿用版式；原稿作者、结果、图表、伦理和综述方法不是本研究事实。")
    (root / "模板/模板来源.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return record


def text(node) -> str:
    return "".join(node.xpath(".//w:t/text()", namespaces=NS))


def patch_document(reference: Path, rows: list[dict], output: Path, chinese: bool = False) -> None:
    with zipfile.ZipFile(reference) as archive:
        tree = etree.fromstring(archive.read("word/document.xml"))
        body = tree.find(W + "body")
        paragraphs = body.findall(W + "p")
        by_text = {text(p): p for p in paragraphs}
        required = ["Abstract", "Introduction", "Protocol and Registration"]
        if any(sum(text(p) == value for p in paragraphs) != 1 for value in required):
            raise ValueError("参考稿结构变化；需要重新定位，不能套通用样式。")
        intro_index = next(i for i, p in enumerate(paragraphs) if text(p) == "Introduction")
        roles = dict(title=paragraphs[0], author=paragraphs[1],
                     abstract_heading=by_text["Abstract"], h1=by_text["Introduction"],
                     h2=by_text["Protocol and Registration"], body=paragraphs[intro_index + 1])
        section = copy.deepcopy(body.find(W + "sectPr"))
        if section is None:
            raise ValueError("参考稿缺少页面节设置。")
        for child in list(body):
            body.remove(child)
        for row in rows:
            if row["role"] not in roles:
                raise ValueError(f"未知文档角色：{row['role']}")
            source = roles[row["role"]]
            paragraph = copy.deepcopy(source)
            # 使用实际文字 run，避免误把作者段落标记的上标格式加到整行。
            runs = source.xpath("./w:r[w:t]", namespaces=NS)
            run_properties = copy.deepcopy(runs[0].find(W + "rPr")) if runs else None
            for child in list(paragraph):
                if child.tag != W + "pPr":
                    paragraph.remove(child)
            run = etree.SubElement(paragraph, W + "r")
            if run_properties is not None:
                run.append(run_properties)
            if chinese:
                rp = run.find(W + "rPr")
                if rp is None:
                    rp = etree.SubElement(run, W + "rPr")
                fonts = rp.find(W + "rFonts")
                if fonts is None:
                    fonts = etree.Element(W + "rFonts")
                    rp.insert(0, fonts)
                fonts.set(W + "eastAsia", "Microsoft YaHei")
            value = etree.SubElement(run, W + "t")
            value.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            value.text = row["text"]
            body.append(paragraph)
        body.append(section)
        output.parent.mkdir(parents=True, exist_ok=True)
        if output.exists():
            raise FileExistsError(f"文档已存在，不覆盖：{output.name}")
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as dest:
            for item in archive.infolist():
                payload = (etree.tostring(tree, xml_declaration=True, encoding="UTF-8", standalone=True)
                           if item.filename == "word/document.xml" else archive.read(item.filename))
                dest.writestr(item, payload)


def make_skeletons(root: Path) -> list[str]:
    record = retain_template(root)
    reference = Path(record["retained_copy"])
    with (root / "模板/文档内容骨架.csv").open(encoding="utf-8-sig", newline="") as stream:
        content = list(csv.DictReader(stream))
    out = root / "模板/交付骨架_Python"
    for name in dict.fromkeys(row["document"] for row in content):
        rows = [row for row in content if row["document"] == name]
        patch_document(reference, rows, out / f"{name}.docx", chinese=name in {"中文稿", "拟投期刊推荐"})
    if sha256(reference) != record["sha256"]:
        raise ValueError("参考原件发生变化。")
    return [str(path) for path in sorted(out.glob("*.docx"))]


def add_result_table(document, csv_path, kind="baseline", columns=None, labels=None):
    """从具名CSV填三线表；不能删除第一列或按位置猜测。"""
    from agent.writing.template_contracts import CONTRACTS, read_table, add_named_table
    names = tuple(columns) if columns is not None else CONTRACTS[kind]
    rows = read_table(csv_path, kind=kind, columns=names)
    return add_named_table(document, rows, names, labels=labels)
