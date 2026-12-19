"""独立审查是交付前必需关卡，不能靠空报告或过期版本通过。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

DOCUMENTS = ("cover_letter.docx", "manuscript.docx", "中文稿.docx",
             "supplementary_material.docx", "拟投期刊推荐.docx")


def check_independent_reviews(project: Path) -> dict:
    digest = {}
    for filename in DOCUMENTS:
        path = project / "交付" / filename
        if not path.is_file():
            raise ValueError(f"待审文件不存在：{filename}")
        digest[filename] = hashlib.sha256(path.read_bytes()).hexdigest()
    reviewers = []
    result = {}
    for role, filename in (("quality", "独立质量审查.json"), ("language", "独立语言审查.json")):
        path = project / "复核" / filename
        if not path.is_file():
            raise ValueError(f"缺少{filename}，不能通过最终交付。")
        review = json.loads(path.read_text(encoding="utf-8-sig"))
        if review.get("verdict") != "PASS":
            raise ValueError(f"{filename}尚未通过。")
        if not all(review.get(field) for field in ("reviewer", "reviewed_at", "evidence")):
            raise ValueError(f"{filename}缺少实际审查者、时间或依据。")
        if role == "quality":
            expected = {p.relative_to(project / "交付").as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in (project / "交付").rglob("*") if p.is_file() and
                        p.suffix.lower() in {".docx", ".tiff", ".r", ".md"}}
        else:
            from agent.review.language_audit import discover, digest as language_digest
            language_delivery, language_files = discover(project)
            expected = {p.relative_to(language_delivery).as_posix(): language_digest(p)
                        for _, p in language_files}
        if review.get("input_sha256") != expected:
            from agent.core.hash_diff import mismatch
            raise mismatch(f"{filename}针对的版本与当前五份文档不一致，需要重新审查。",review.get('input_sha256'),expected)
        reviewers.append(review["reviewer"])
        if role == "quality" and not review.get("benchmark_sources"):
            raise ValueError("质量审查没有可核实的基准来源。")
        if role == "quality":
            dimensions = review.get("dimensions", {})
            for name in ("title", "conclusion", "text", "workload", "statistics", "novelty"):
                if dimensions.get(name, {}).get("status") != "PASS" or not dimensions[name].get("evidence"):
                    raise ValueError(f"质量审查的{name}没有通过及证据。")
        if role == "language" and (review.get("semantic_review_completed") is not True or
                                   review.get("unresolved_protective_language_count") != 0):
            raise ValueError("语言审查尚未完成语义复核，或仍有未解决的保护性语言。")
        if role == "language":
            from agent.review.language_audit import paragraphs, sentences, semantic_verdict
            corpus = []
            for _, manuscript in language_files:
                relative = manuscript.relative_to(language_delivery).as_posix()
                for locator, paragraph in paragraphs(manuscript):
                    corpus.extend({"sentence_id": f"{relative}::{locator}::sentence[{index}]"}
                                  for index, _ in enumerate(sentences(paragraph), 1))
            verdict, reason, _ = semantic_verdict(project, expected, corpus)
            if verdict != "PASS":
                raise ValueError("语言逐句审查不完整：" + reason)
        result[role] = {"verdict": "PASS", "reviewer": review["reviewer"]}
    if len(set(reviewers)) != len(reviewers):
        raise ValueError("质量与语言必须由两个独立审查角色完成。")
    return result
