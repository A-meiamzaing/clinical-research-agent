"""选题知识库：采集候选与有证据的选题解读分开保存。"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

from agent.literature.pubmed import TZ, request, node_text, write_csv
from agent.literature.literature_radar import parse_articles

KB = '文献/日常知识库'
CACHE = '内部运行/文献采集缓存'
CARD_FIELDS = ('clinical_question', 'main_finding', 'remaining_gap', 'topic_proposal',
               'increment_to_test', 'data_requirements', 'design_and_bias',
               'transfer_decision', 'why_useful', 'limitations', 'conclusion', 'action_reason')


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def connect(base):
    base.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(base / '文献索引.sqlite3')
    db.execute('CREATE TABLE IF NOT EXISTS papers (pmid TEXT PRIMARY KEY, doi TEXT UNIQUE, first_seen TEXT, last_seen TEXT, payload TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS sightings (run_id TEXT, query_id TEXT, pmid TEXT, requested_pmid TEXT, PRIMARY KEY(run_id,query_id,requested_pmid))')
    db.execute('CREATE TABLE IF NOT EXISTS checkpoints (fingerprint TEXT PRIMARY KEY, day TEXT)')
    return db


def date_info(node):
    if node is None:
        return {'value': '', 'precision': 'unknown', 'raw': ''}
    year, month, day = (node_text(node.find(k)) for k in ('Year', 'Month', 'Day'))
    months = dict(zip(('Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'), range(1,13)))
    if month[:3].title() in months:
        month = str(months[month[:3].title()])
    if year and month.isdigit() and day.isdigit():
        try:
            return {'value': datetime(int(year), int(month), int(day)).date().isoformat(), 'precision': 'day', 'raw': node_text(node)}
        except ValueError:
            pass
    if year and month.isdigit() and 1 <= int(month) <= 12:
        return {'value': f'{year}-{int(month):02d}', 'precision': 'month', 'raw': node_text(node)}
    return {'value': year, 'precision': 'year' if year else 'unknown', 'raw': node_text(node)}


def enrich(xml, query, stamp):
    rows = parse_articles(xml, query, 'incremental', stamp)
    nodes = ET.fromstring(xml).findall('PubmedArticle') + ET.fromstring(xml).findall('PubmedBookArticle')
    for row, node in zip(rows, nodes):
        row['authors'] = [node_text(a.find('LastName')) + ' ' + node_text(a.find('Initials'))
                          if a.find('CollectiveName') is None else node_text(a.find('CollectiveName'))
                          for a in node.findall('.//Author')]
        row['publication'] = date_info(node.find('.//JournalIssue/PubDate'))
        row['online_publication'] = date_info(node.find('.//ArticleDate'))
        row['pubmed_entry'] = date_info(node.find(".//PubMedPubDate[@PubStatus='entrez']"))
        row['abstract_status'] = 'available' if row['abstract'] else 'missing'
        row['full_text_status'] = 'NOT_READ'
        row['full_text_url'] = f"https://pmc.ncbi.nlm.nih.gov/articles/{row['pmcid']}/" if row['pmcid'] else ''
    return rows


def upsert(db, row, run_id, query_id):
    doi = row.get('doi') or None
    found = db.execute('SELECT pmid,payload FROM papers WHERE pmid=? OR (doi IS NOT NULL AND doi=?)', (row['pmid'], doi)).fetchall()
    if len(found) > 1:
        raise ValueError('PMID/DOI身份冲突，须核对原记录。')
    pmid = found[0][0] if found else row['pmid']
    # 同一DOI的其他PMID保留独立原始响应和命中关系，不覆盖主记录身份。
    if not found:
        db.execute('INSERT INTO papers VALUES (?,?,?,?,?)', (pmid, doi, row['accessed_at'], row['accessed_at'], json.dumps(row, ensure_ascii=False)))
    elif pmid == row['pmid']:
        db.execute('UPDATE papers SET doi=?,last_seen=?,payload=? WHERE pmid=?', (doi, row['accessed_at'], json.dumps(row, ensure_ascii=False), pmid))
    db.execute('INSERT OR IGNORE INTO sightings VALUES (?,?,?,?)', (run_id, query_id, pmid, row['pmid']))
    return pmid


def queries(root):
    with (root / '配置/文献雷达检索式.csv').open(encoding='utf-8-sig', newline='') as f:
        values = list(csv.DictReader(f))
    journals = read(root / '配置/期刊白名单.json')['journals']
    # 单刊分别检索，确保低产出期刊也有覆盖凭据。
    values += [dict(query_id='K' + j['id'], domain='指定期刊概念发现：' + j['title'], term=j['pubmed_term']) for j in journals]
    if len({q['query_id'] for q in values}) != len(values):
        raise ValueError('检索编号重复。')
    return values


def collect(root, now=None, fetch=request, max_per_query=200):
    root = Path(root).resolve()
    now = now or datetime.now(TZ)
    day, stamp = now.date().isoformat(), now.isoformat(timespec='seconds')
    base = root / CACHE
    output = base / '每日采集' / day / now.strftime('%H%M%S_%f')
    output.mkdir(parents=True, exist_ok=False)
    qs = queries(root)
    fingerprint = hashlib.sha256(json.dumps(qs, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    db = connect(base)
    state = dict(day=day, run_id=output.name, status='RUNNING', collected_at=stamp,
                 evidence_level='PubMed记录及摘要；全文未读', scientific_acceptance=False,
                 output_dir=str(output), queries=[], error='', candidate_count=0)
    selected, key = set(), ''
    try:
        key = (root / '.secrets/ncbi_api_key.txt').read_text(encoding='utf-8-sig').strip()
        if not key or '\n' in key:
            raise ValueError('缺有效的本机PubMed密钥。')
        previous = db.execute('SELECT day FROM checkpoints WHERE fingerprint=?', (fingerprint,)).fetchone()
        start = (datetime.fromisoformat(previous[0]).date() - timedelta(days=3)) if previous else now.date() - timedelta(days=7)
        for q in qs:
            if not re.fullmatch(r'[A-Za-z0-9_]+', q['query_id']):
                raise ValueError('检索编号格式错误。')
            term = f"({q['term']}) AND ({start:%Y/%m/%d}:{now:%Y/%m/%d}[crdt])"
            params = dict(db='pubmed', retmode='json', sort='pub_date', term=term, retmax=max_per_query)
            raw = fetch('esearch.fcgi', params, key)
            (output / (q['query_id'] + '_search.json')).write_bytes(raw.replace(key.encode(), b'[REDACTED]'))
            response = json.loads(raw)
            result = response.get('esearchresult', {})
            if 'count' not in result or result.get('errorlist') or response.get('error'):
                raise ValueError('PubMed检索失败：' + q['query_id'])
            count, ids = int(result['count']), result.get('idlist', [])
            if len(ids) != min(count, max_per_query) or len(ids) != len(set(ids)):
                raise ValueError('检索条数异常：' + q['query_id'])
            receipt = dict(**q, actual_query=term, total_hits=count, fetched=len(ids),
                           complete=count <= max_per_query, accessed_at=stamp)
            state['queries'].append(receipt)
            save(output / (q['query_id'] + '_request.json'), params)
            if ids:
                xml = fetch('efetch.fcgi', dict(db='pubmed', retmode='xml', id=','.join(ids)), key)
                (output / (q['query_id'] + '_fetch.xml')).write_bytes(xml.replace(key.encode(), b'[REDACTED]'))
                rows = enrich(xml, q, stamp)
                if {r['pmid'] for r in rows} != set(ids) or len(rows) != len(ids):
                    raise ValueError('EFetch PMID不一致：' + q['query_id'])
                with db:
                    for row in rows:
                        selected.add(upsert(db, row, stamp, q['query_id']))
            save(output / '采集状态.json', state)
        state['status'] = 'COLLECTED' if all(q['complete'] for q in state['queries']) else 'PARTIAL'
        if state['status'] == 'COLLECTED':
            with db:
                db.execute('INSERT OR REPLACE INTO checkpoints VALUES (?,?)', (fingerprint, day))
    except Exception as exc:
        state['status'], state['error'] = 'FAILED', str(exc).replace(key, '[REDACTED]') if key else str(exc)
    finally:
        records = []
        for pmid in sorted(selected):
            row = json.loads(db.execute('SELECT payload FROM papers WHERE pmid=?', (pmid,)).fetchone()[0])
            row['query_ids'] = [x[0] for x in db.execute('SELECT DISTINCT query_id FROM sightings WHERE run_id=? AND pmid=?', (stamp, pmid))]
            row['first_seen'] = db.execute('SELECT first_seen FROM papers WHERE pmid=?', (pmid,)).fetchone()[0]
            records.append(row)
        state['candidate_count'] = len(records)
        state['new_to_library'] = sum(r['first_seen'].startswith(day) for r in records)
        state['coverage_complete'] = state['status'] == 'COLLECTED'
        state['selection_status'] = 'CACHE_ONLY_NOT_KNOWLEDGE'
        save(output / '候选文献.json', records)
        save(output / '采集状态.json', state)
        save(base / '最新采集.json', state)
        db.close()
    return state


def validate_packet(root, value, check_duplicates=True):
    """核对原文摘录与字段后入库；不把结构校验称为科学通过。"""
    root = Path(root).resolve()
    base = root / KB
    source = Path(value['collection']).resolve()
    if not any(source.is_relative_to(root / CACHE / folder) for folder in ('每日采集', '课题检索')):
        raise ValueError('只能引用内部采集缓存中的记录。')
    original = source / '候选文献.json'
    if hashlib.sha256(original.read_bytes()).hexdigest() != value.get('source_sha256'):
        raise ValueError('候选文献版本变化。')
    records = {r['pmid']: r for r in read(original)}
    state = read(source / '采集状态.json')
    if state['status'] == 'FAILED':
        raise ValueError('采集失败，先处理缺口再发布。')
    cards, rejected = value.get('cards', []), value.get('rejected', [])
    if not isinstance(cards, list) or not isinstance(rejected, list) or not value.get('selection_summary'):
        raise ValueError('须说明筛选范围、无合适文献或选择理由。')
    used = set()
    known = read(base / '知识索引.json') if (base / '知识索引.json').exists() else []
    known_pmids = {item['pmid'] for item in known}
    for card in cards:
        pmid = card.get('pmid')
        if pmid not in records or pmid in used or not records[pmid]['eligible']:
            raise ValueError('引用未知、重复、无有效摘要或撤稿记录。')
        used.add(pmid)
        if check_duplicates and pmid in known_pmids and not card.get('update_reason', '').strip():
            raise ValueError('已入库论文再次推荐须说明新证据和新增价值。')
        if any(not isinstance(card.get(k), str) or not card[k].strip() for k in CARD_FIELDS):
            raise ValueError('缺少问题、缺口、数据条件或设计取舍。')
        if any(re.search(r'待审|待填写|待补充|\bTBD\b|\bPENDING\b', card[k], re.I) for k in CARD_FIELDS):
            raise ValueError('待处理占位内容不能纳入知识库。')
        if (card.get('reading_level') not in {'abstract', 'full_text'}
                or card.get('knowledge_status') != 'RESOLVED' or card.get('novelty_claim') is not False):
            raise ValueError('只纳入有明确结论的已解读记录，不凭日常筛读宣称首次创新。')
        if card['transfer_decision'] not in {'pursue', 'watch', 'avoid_duplicate', 'method_reference'}:
            raise ValueError('选题用途无效。')
        anchors = card.get('anchors', [])
        if not anchors:
            raise ValueError('须给出支持判断的摘要原文证据。')
        content = records[pmid]['abstract']
        if card['reading_level'] == 'full_text':
            evidence = card.get('full_text_source', {})
            path = (source / evidence.get('path', '')).resolve()
            if (not path.is_relative_to(source / '全文') or not path.is_file()
                    or path.suffix.lower() not in {'.txt', '.md'} or not evidence.get('legal_basis')
                    or not re.match(r'^https?://\S+$', evidence.get('url', ''))
                    or hashlib.sha256(path.read_bytes()).hexdigest() != evidence.get('sha256')):
                raise ValueError('全文须有合法来源、集合内文字文件及真实版本指纹。')
            content = path.read_text(encoding='utf-8-sig')
        abstract = ' '.join(content.split()).casefold()
        for a in anchors:
            excerpt = a.get('excerpt', '')
            if len(excerpt) < 20 or ' '.join(excerpt.split()).casefold() not in abstract or not a.get('supports'):
                raise ValueError('证据摘录不在绑定原文中或没有说明用途。')
    for item in rejected:
        if item.get('pmid') not in records or item['pmid'] in used or not item.get('reason'):
            raise ValueError('排除记录重复或缺理由。')
        used.add(item['pmid'])
    return records, state, used


def publish(root, packet):
    root = Path(root).resolve()
    base = root / KB
    value = read(packet)
    records, state, used = validate_packet(root, value)
    cards = value.get('cards', [])
    now = datetime.now(TZ)
    day = state['day']
    out = base / '选题知识' / day / now.strftime('%H%M%S_%f')
    out.mkdir(parents=True, exist_ok=False)
    value.update(published_at=now.isoformat(), scientific_acceptance=False,
                 candidate_count=len(records), content_reviewed=len(used), unreviewed=len(records)-len(used))
    save(out / '研究卡.json', value)
    lines = [f'# {day} 选题知识', '', value['selection_summary'], '',
             f"候选{len(records)}篇；有明确取舍{len(used)}篇；未审读{len(records)-len(used)}篇。", '',
             '逐卡标注摘要/全文依据；设计建议属于推断，创新性及本地字段/时序尚需专项核查。', '']
    for card in cards:
        r = records[card['pmid']]
        lines += [f"## {r['title']}", '', f"{r['journal']} | PMID {r['pmid']} | DOI {r['doi'] or '未提供'}", '',
                  f"采集：{r['accessed_at']}；发表：{r['publication']['raw']}；读取层级：{card['reading_level']}；[原始来源]({r['pubmed_url']})", '']
        labels = ('临床问题','文献发现','未解决问题','建议检验的问题','需要核实的增量','所需数据与时点','设计与偏倚','用途','对我们的价值','局限','明确结论','行动理由')
        lines += [f'**{label}**：{card[field]}\n' for label, field in zip(labels, CARD_FIELDS)]
        lines += ['原文依据：'] + [f"> {a['excerpt']}\n\n用途：{a['supports']}\n" for a in card['anchors']]
    if not cards:
        lines += ['本日已审读范围内没有值得推荐的选题线索。']
    (out / '今日选题.md').write_text('\n'.join(lines), encoding='utf-8')
    save(base / '最新选题.json', dict(day=day, output_dir=str(out), cards=len(cards), scientific_acceptance=False))
    index_path = base / '知识索引.json'
    index = read(index_path) if index_path.exists() else []
    index += [dict(day=day, pmid=c['pmid'], title=records[c['pmid']]['title'],
                   conclusion=c['conclusion'], action=c['transfer_decision'],
                   knowledge_status='RESOLVED', path=str(out / '今日选题.md')) for c in cards]
    save(index_path, index)
    overview = ['# 日常选题知识库', '', '只收录有明确结论与行动理由的已解读知识；采集原文和未读材料保存在内部运行/文献采集缓存。', '',
                '每日北京时间07:10由Codex采集、筛选和解读。知识按采集日和版本保存。', '']
    for item in index:
        relative = Path(item['path']).relative_to(base).as_posix()
        overview += [f"- {item['day']} [PMID {item['pmid']}：{item['title']}]({relative})：{item['conclusion']}"]
    (base / 'README.md').write_text('\n'.join(overview), encoding='utf-8')
    return dict(status='KNOWLEDGE_SAVED', output_dir=str(out), cards=len(cards), scientific_acceptance=False)
