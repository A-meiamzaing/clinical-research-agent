"""PubMed 文献基础设施。只发送文献检索词，不读取 UKB 个体数据。"""
from __future__ import annotations

import csv
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8), "Asia/Shanghai")
BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"


def write_csv(path: Path, rows: list[dict], fields: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = fields or (list(rows[0]) if rows else [])
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def request(endpoint: str, params: dict, key: str) -> bytes:
    data = urllib.parse.urlencode({**params, "api_key": key,
                                  "tool": "UKBClinicalResearchAgent"}).encode()
    req = urllib.request.Request(BASE + endpoint, data=data, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded",
                 "User-Agent": "UKBClinicalResearchAgent/1.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                payload = response.read()
            time.sleep(0.4)
            return payload
        except urllib.error.HTTPError as exc:
            if exc.code not in {429, 500, 502, 503, 504} or attempt == 2:
                raise RuntimeError(f"PubMed {endpoint}: HTTP {exc.code}；本轮停止，未跳过。") from None
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise RuntimeError(f"PubMed {endpoint}: 网络连接失败；本轮停止。") from None
        time.sleep(2 * (attempt + 1))
    raise RuntimeError("PubMed 请求未完成。")


def node_text(node: ET.Element | None) -> str:
    return "" if node is None else "".join(node.itertext()).strip()


def search(root: Path) -> dict:
    key_path = root / ".secrets/ncbi_api_key.txt"
    key_lines = key_path.read_text(encoding="utf-8-sig").splitlines()
    if len(key_lines) != 1 or not key_lines[0].strip():
        raise ValueError("密钥应为一行非空文本；不显示凭据。")
    key = key_lines[0]
    with (root / "配置/PubMed检索式.csv").open(encoding="utf-8-sig", newline="") as stream:
        queries = list(csv.DictReader(stream))
    if not queries or len(queries) > 20:
        raise ValueError("本轮初筛需要 1–20 个明确查询。")
    query_ids = [q["query_id"] for q in queries]
    if len(query_ids) != len(set(query_ids)):
        raise ValueError("检索编号重复。")
    now = datetime.now(TZ)
    query_snapshot = dict(queries=queries, maxdate=now.strftime("%Y/%m/%d"))
    in_progress = root / "资料/PubMed/进行中目录.txt"
    out = root / "资料/PubMed" / now.strftime("%Y%m%d_%H%M%S_python")
    if in_progress.exists():
        previous = Path(in_progress.read_text(encoding="utf-8").strip())
        if not previous.is_relative_to((root / "资料/PubMed").resolve()):
            raise ValueError("进行中目录超出本项目 PubMed 目录。")
        snapshot_path = previous / "本轮配置.json"
        if snapshot_path.exists() and json.loads(snapshot_path.read_text(encoding="utf-8")) == query_snapshot:
            out = previous
    out.mkdir(parents=True, exist_ok=True)
    (out / "本轮配置.json").write_text(json.dumps(query_snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    in_progress.write_text(str(out), encoding="utf-8")
    summaries: list[dict] = []
    records: list[dict] = []
    for query in queries:
        qid = query["query_id"]
        if not qid.startswith("Q") or not qid[1:].isdigit():
            raise ValueError("查询编号必须为 Q 加数字。")
        limit = int(query["retmax"])
        if not 1 <= limit <= 80 or not query["term"].strip():
            raise ValueError("初筛每式上限 80 条，检索词不得为空。")
        params = dict(db="pubmed", retmode="json", sort="relevance", retmax=limit,
                      term=query["term"], datetype="pdat", mindate="1900/01/01",
                      maxdate=now.strftime("%Y/%m/%d"))
        cached_search = out / f"{qid}_esearch.json"
        if cached_search.exists():
            raw = cached_search.read_bytes()
            result = json.loads(raw)
            found = result.get("esearchresult", {})
        else:
            for attempt in range(3):
                raw = request("esearch.fcgi", params, key)
                result = json.loads(raw)
                found = result.get("esearchresult", {})
                if "count" in found and "error" not in result and not found.get("errorlist"):
                    break
                safe = raw.replace(key.encode(), b"[REDACTED]")
                (out / f"{qid}_response_error_{attempt + 1}.json").write_bytes(safe)
                if found.get("errorlist") or attempt == 2:
                    raise RuntimeError(f"{qid}: ESearch 返回错误或缺少总数；本轮未计完成。")
                time.sleep(2 * (attempt + 1))
        if "count" not in found or "error" in result or found.get("errorlist"):
            raise RuntimeError(f"{qid}: 缓存响应无效，不能跳过。")
        ids = found.get("idlist", [])
        count = int(found["count"])
        if len(ids) != min(count, limit):
            raise RuntimeError(f"{qid}: ESearch 条数与请求不符。")
        (out / f"{qid}_esearch.json").write_bytes(raw)
        (out / f"{qid}_request.json").write_text(json.dumps(params, ensure_ascii=False, indent=2), encoding="utf-8")
        fetched: list[str] = []
        if ids:
            cached_fetch = out / f"{qid}_efetch.xml"
            xml = (cached_fetch.read_bytes() if cached_fetch.exists() else
                   request("efetch.fcgi", dict(db="pubmed", retmode="xml", id=",".join(ids)), key))
            tree = ET.fromstring(xml)
            if tree.findall(".//ERROR"):
                raise RuntimeError(f"{qid}: EFetch 返回错误。")
            articles = list(tree.findall("PubmedArticle")) + list(tree.findall("PubmedBookArticle"))
            if len(articles) != len(ids):
                raise RuntimeError(f"{qid}: EFetch 数量不符，不能宣布本轮完成。")
            (out / f"{qid}_efetch.xml").write_bytes(xml)
            for article in articles:
                pmid = node_text(article.find("./MedlineCitation/PMID")) or node_text(article.find("./BookDocument/PMID"))
                fetched.append(pmid)
                abstract = []
                for part in article.findall(".//Abstract/AbstractText"):
                    prefix = part.get("Label", "")
                    abstract.append((prefix + ": " if prefix else "") + node_text(part))
                first_author = article.find(".//AuthorList/Author")
                author = ""
                if first_author is not None:
                    author = " ".join(filter(None, [node_text(first_author.find("ForeName")),
                        node_text(first_author.find("LastName"))])) or node_text(first_author.find("CollectiveName"))
                records.append(dict(query_id=qid, pmid=pmid,
                    title=node_text(article.find(".//ArticleTitle")), first_author=author,
                    journal=node_text(article.find(".//Journal/Title")),
                    publication_date_raw=node_text(article.find(".//JournalIssue/PubDate")),
                    doi=node_text(article.find(".//ArticleId[@IdType='doi']")),
                    pmcid=node_text(article.find(".//ArticleId[@IdType='pmc']")),
                    abstract="\n".join(abstract),
                    publication_types="; ".join(node_text(p) for p in article.findall(".//PublicationType")),
                    pubmed_url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                    evidence_level="PubMed记录及摘要，未核查全文"))
            if len(fetched) != len(set(fetched)) or set(fetched) != set(ids):
                raise RuntimeError(f"{qid}: EFetch PMID 与检索不一致。")
        summaries.append(dict(query_id=qid, purpose=query["purpose"], term=query["term"],
            total_hits=count, requested=len(ids), retrieved=len(fetched), capped=count > len(ids),
            accessed_at=datetime.now(TZ).isoformat(timespec="seconds")))
        write_csv(out / "检索汇总.csv", summaries)
    unique = {row["pmid"]: row for row in reversed(records)}
    write_csv(out / "命中明细.csv", records)
    write_csv(out / "阅读清单.csv", list(reversed(unique.values())))
    summary = dict(directory=str(out), queries=len(queries), hits=len(records),
                   unique_records=len(unique), exhaustive=False,
                   status="初筛完成，正式新颖性仍需扩展检索及全文核对")
    (out / "完成说明.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (root / "资料/PubMed/最近完成目录.txt").write_text(str(out), encoding="utf-8")
    in_progress.unlink(missing_ok=True)
    return summary
