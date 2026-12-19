"""每日 PubMed 雷达。摘要级追踪配额与人工/LLM科学复核严格分开。"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

from agent.literature.pubmed import TZ, node_text, request, write_csv

DAILY_TARGET = 100
# pubmed.request 每个逻辑请求最多重试3次，因此30次逻辑请求最多90次HTTP请求。
LOGICAL_CALL_BUDGET = 30
FIELDS = ["pmid", "doi", "title", "journal", "publication_date_raw", "abstract", "domain",
          "query_id", "pool", "pmcid", "publication_types", "retracted_or_notice", "eligible",
          "accessed_at", "pubmed_url", "evidence_level", "semantic_review_status"]


def _save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


class Budget:
    def __init__(self, limit: int = LOGICAL_CALL_BUDGET):
        self.limit, self.used = limit, 0

    def fetch(self, endpoint: str, params: dict, key: str) -> bytes:
        if self.used >= self.limit:
            raise RuntimeError("本轮API预算已用尽；未完成的日配额不计达标。")
        self.used += 1
        return request(endpoint, params, key)


def parse_articles(raw: bytes, query: dict, pool: str, stamp: str) -> list[dict]:
    tree = ET.fromstring(raw)
    if tree.findall(".//ERROR"):
        raise RuntimeError("PubMed EFetch 返回错误。")
    rows = []
    for article in tree.findall("PubmedArticle") + tree.findall("PubmedBookArticle"):
        pmid = node_text(article.find("./MedlineCitation/PMID")) or node_text(article.find("./BookDocument/PMID"))
        abstract = "\n".join(((p.get("Label", "") + ": ") if p.get("Label") else "") + node_text(p)
                             for p in article.findall(".//Abstract/AbstractText"))
        types = [node_text(p) for p in article.findall(".//PublicationType")]
        related = [p.get("RefType", "") for p in article.findall(".//CommentsCorrections")]
        notice = any(t.lower() in {"retracted publication", "retraction of publication", "published erratum",
                                   "expression of concern"} for t in types) or any(
                                       t in {"RetractionIn", "RetractionOf", "ExpressionOfConcernIn", "ExpressionOfConcernFor"} for t in related)
        title = node_text(article.find(".//ArticleTitle"))
        # 仅有标题、空摘要、过短不可读摘要和撤稿/勘误通知不能凑满每日100篇。
        eligible = bool(title and len(re.findall(r"[A-Za-z]+", abstract)) >= 10 and not notice)
        rows.append(dict(pmid=pmid, doi=node_text(article.find(".//ArticleId[@IdType='doi']")).lower(),
            title=title, journal=node_text(article.find(".//Journal/Title")),
            publication_date_raw=node_text(article.find(".//JournalIssue/PubDate")), abstract=abstract,
            domain=query["domain"], query_id=query["query_id"], pool=pool,
            pmcid=node_text(article.find(".//ArticleId[@IdType='pmc']")),
            publication_types="; ".join(types), retracted_or_notice=notice, eligible=eligible,
            accessed_at=stamp, pubmed_url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            evidence_level="PubMed记录及摘要；未核查全文", semantic_review_status="PENDING"))
    return rows


def accept_records(index: dict, day: str, rows: list[dict], output_dir: Path) -> list[dict]:
    accepted = []
    known_dois = {r.get("doi") for r in index["records"].values() if r.get("doi")}
    today = index["days"].setdefault(day, {"eligible_pmids": [], "new_pmids": [], "history_pmids": []})
    for row in rows:
        pmid, doi = row["pmid"], row["doi"]
        if not pmid or pmid in index["records"] or (doi and doi in known_dois):
            continue
        index["records"][pmid] = dict(doi=doi, first_seen=day, eligible=row["eligible"],
            abstract_sha256=hashlib.sha256(row["abstract"].encode()).hexdigest(), output_dir=str(output_dir))
        if doi:
            known_dois.add(doi)
        accepted.append(row)
        if row["eligible"]:
            today["eligible_pmids"].append(pmid)
            today["new_pmids" if row["pool"] == "recent" else "history_pmids"].append(pmid)
    return accepted


def run(root: Path, output_dir: Path) -> dict:
    root, output_dir = Path(root), Path(output_dir)
    now = datetime.now(TZ)
    day, stamp = now.date().isoformat(), now.isoformat(timespec="seconds")
    key_lines = (root / ".secrets/ncbi_api_key.txt").read_text(encoding="utf-8-sig").splitlines()
    if len(key_lines) != 1 or not key_lines[0].strip():
        raise ValueError("PubMed密钥应为独立配置的一行非空文本。")
    key = key_lines[0]
    with (root / "配置/文献雷达检索式.csv").open(encoding="utf-8-sig", newline="") as stream:
        queries = list(csv.DictReader(stream))
    if len(queries) < 5 or len({q["query_id"] for q in queries}) != len(queries):
        raise ValueError("雷达至少覆盖五个明确领域，查询编号不得重复。")
    if any(not re.fullmatch(r"R\d+", q["query_id"]) or not q["term"].strip() for q in queries):
        raise ValueError("雷达查询编号或检索词无效。")
    index_path = root / "状态/文献雷达索引.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else dict(records={}, days={})
    today = index["days"].setdefault(day, {"eligible_pmids": [], "new_pmids": [], "history_pmids": []})
    output_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = output_dir / "原始响应"
    raw_dir.mkdir(exist_ok=True)
    manifest_path = output_dir / "检索分页.csv"
    existing = []
    records_path = output_dir / "文献记录.json"
    if records_path.exists():
        existing = json.loads(records_path.read_text(encoding="utf-8"))
        accept_records(index, day, existing, output_dir)  # 修复记录已落盘、索引尚未写回时的中断。
    pages = []
    if manifest_path.exists():
        with manifest_path.open(encoding="utf-8-sig", newline="") as stream:
            pages = list(csv.DictReader(stream))
    budget = Budget()
    status = "RUNNING"
    issue = ""
    try:
        # recent 是过去60日发表的新文献池；history 是更早文献补足，二者不混称今日新发表。
        for pool in ("recent", "history"):
            for query in queries:
                if len(today["eligible_pmids"]) >= DAILY_TARGET:
                    break
                domain_count = 0
                for page_number in range(3):
                    params = dict(db="pubmed", retmode="json", sort="pub_date", term=query["term"],
                        datetype="pdat", mindate=((now - timedelta(days=60)).strftime("%Y/%m/%d") if pool == "recent" else "1900/01/01"),
                        maxdate=(now.strftime("%Y/%m/%d") if pool == "recent" else (now - timedelta(days=61)).strftime("%Y/%m/%d")),
                        retstart=page_number * 200, retmax=200)
                    base = f"{query['query_id']}_{pool}_{page_number}"
                    saved_search = raw_dir / f"{base}_search.json"
                    saved_request = raw_dir / f"{base}_request.json"
                    if saved_search.exists() and saved_request.exists() and json.loads(saved_request.read_text(encoding="utf-8")) == params:
                        raw = saved_search.read_bytes()
                    else:
                        raw = budget.fetch("esearch.fcgi", params, key)
                        saved_search.write_bytes(raw.replace(key.encode(), b"[REDACTED]"))
                        _save(saved_request, params)
                    payload = json.loads(raw)
                    found = payload.get("esearchresult", {})
                    if "count" not in found or found.get("errorlist") or payload.get("error"):
                        raise RuntimeError(f"{base} ESearch返回错误，未跳过。")
                    total, ids = int(found["count"]), found.get("idlist", [])
                    if len(ids) != min(200, max(0, total - page_number * 200)):
                        raise RuntimeError(f"{base} 分页条数不一致。")
                    needed = [p for p in ids if p not in index["records"]]
                    # 每领域每池最多30篇新记录，优先覆盖多领域，避免一领域独占日配额。
                    needed = needed[:max(0, 30 - domain_count)]
                    if needed:
                        fetch_hash = hashlib.sha256(",".join(needed).encode()).hexdigest()[:12]
                        saved_fetch = raw_dir / f"{base}_{fetch_hash}_fetch.xml"
                        xml = saved_fetch.read_bytes() if saved_fetch.exists() else budget.fetch(
                            "efetch.fcgi", dict(db="pubmed", retmode="xml", id=",".join(needed)), key)
                        saved_fetch.write_bytes(xml.replace(key.encode(), b"[REDACTED]"))
                        rows = parse_articles(xml, query, pool, stamp)
                        returned = [r["pmid"] for r in rows]
                        if len(returned) != len(set(returned)) or set(returned) != set(needed):
                            raise RuntimeError(f"{base} EFetch PMID不一致。")
                        accepted = accept_records(index, day, rows, output_dir)
                        domain_count += sum(r["eligible"] for r in accepted)
                        existing.extend(accepted)
                        records_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
                        _save(index_path, index)
                    pages.append(dict(query_id=query["query_id"], domain=query["domain"], pool=pool,
                        term=query["term"], retstart=page_number * 200, total_hits=total,
                        returned_ids=len(ids), requested_fetch=len(needed), accessed_at=stamp,
                        exhaustive=False))
                    write_csv(manifest_path, pages)
                    if domain_count >= 20 or len(today["eligible_pmids"]) >= DAILY_TARGET or len(ids) < 200:
                        break
            if len(today["eligible_pmids"]) >= DAILY_TARGET:
                break
        status = "QUOTA_MET" if len(today["eligible_pmids"]) >= DAILY_TARGET else "QUOTA_NOT_MET"
    except Exception as exc:
        status = "FAILED"
        issue = str(exc).replace(key, "[REDACTED]")
    finally:
        _save(index_path, index)
        write_csv(output_dir / "阅读队列.csv", existing, FIELDS)
        review = [dict(pmid=r["pmid"], doi=r["doi"], title=r["title"], domain=r["domain"],
            source=r["pubmed_url"], evidence_level=r["evidence_level"], status="PENDING",
            key_question="", methods="", actual_contribution="", workload="", relevance="",
            journal_quartile="UNVERIFIED", quartile_system="", quartile_year="", quartile_source="")
            for r in existing if r["eligible"]]
        write_csv(output_dir / "语义审查队列.csv", review,
            list(review[0]) if review else ["pmid", "title", "status", "journal_quartile"])
        result = dict(day=day, status=status, target=DAILY_TARGET,
            daily_unique_abstract_records=len(today["eligible_pmids"]),
            recent_unique=len(today["new_pmids"]), historical_unique=len(today["history_pmids"]),
            daily_abstract_quota_met=status == "QUOTA_MET",
            logical_api_calls=budget.used, http_requests_upper_bound=budget.used * 3,
            full_text_review_complete=False, semantic_review_complete=False,
            q2_quality_assessment="PENDING", exhaustive=False, output_dir=str(output_dir), issue=issue)
        _save(output_dir / "日追踪状态.json", result)
        _save(root / "状态/文献雷达最新状态.json", result)
    if status == "FAILED":
        raise RuntimeError(issue)
    return result
