"""指定课题文献检索、知识复用及带来源的设计材料交接。"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from agent.literature.daily_knowledge import KB, CACHE, connect, enrich, read, save, upsert, validate_packet
from agent.literature.pubmed import TZ, request

PURPOSES = ('background', 'nearest', 'definitions', 'methods', 'contrast')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def text(value):
    return isinstance(value, str) and bool(value.strip())


def inside(root, relative, prefix):
    if not text(relative) or Path(relative).is_absolute() or ':' in relative or '..' in Path(relative).parts:
        raise ValueError('须使用系统内相对路径。')
    path = (root / relative).resolve()
    if not path.is_relative_to(root / prefix) or not path.is_file():
        raise ValueError('文献输入越界或不存在。')
    return path


def library(root):
    """从真实归档卡读取，索引只用于定位，检索前复核版本和摘录。"""
    root = Path(root).resolve()
    base = root / KB
    index = base / '知识索引.json'
    if not index.exists():
        return []
    latest = {}
    cache = {}
    for entry in read(index):
        report = Path(entry['path']).resolve()
        if not report.is_relative_to(base / '选题知识'):
            raise ValueError('知识索引指向库外。')
        packet = report.parent / '研究卡.json'
        if packet not in cache:
            value = read(packet)
            records, _, _ = validate_packet(root, value, check_duplicates=False)
            cache[packet] = value, records
        value, records = cache[packet]
        card = next((c for c in value['cards'] if c['pmid'] == entry['pmid']), None)
        if card is None or entry.get('conclusion') != card['conclusion']:
            raise ValueError('知识索引与归档结论不一致。')
        latest[entry['pmid']] = dict(pmid=entry['pmid'], card=card, record=records[entry['pmid']],
                                    packet=str(packet), sha256=sha(packet), collection=value['collection'],
                                    source_sha256=value['source_sha256'], report=str(report))
    return list(latest.values())


def search(root, keywords, limit=20):
    if not isinstance(keywords, list) or not keywords or not all(text(k) for k in keywords):
        raise ValueError('知识检索须提供非空关键词列表，支持中英文同义词。')
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('返回上限须为1–100。')
    matches = []
    for item in library(root):
        haystack = json.dumps([item['card'], item['record']['title']], ensure_ascii=False).casefold()
        hits = sorted({k for k in keywords if k.casefold() in haystack})
        if hits:
            matches.append(dict(pmid=item['pmid'], title=item['record']['title'],
                                conclusion=item['card']['conclusion'], action=item['card']['transfer_decision'],
                                matched_keywords=hits, reading_level=item['card']['reading_level'],
                                packet=item['packet'], sha256=item['sha256'], report=item['report']))
    matches.sort(key=lambda x: (-len(x['matched_keywords']), x['pmid']))
    return dict(status='KNOWLEDGE_RETRIEVED', matches=matches[:limit], total_matches=len(matches),
                ranking='明确关键词命中数，仅用于定位；不代表科学价值或完整召回', scientific_acceptance=False)


def prepare(root, specification, output):
    root = Path(root).resolve()
    value = read(specification)
    if not text(value.get('question')) or any(k in value['question'].casefold() for k in ('骨不连', 'nonunion')):
        raise ValueError('须指定有效研究问题，骨不连已排除。')
    qs = value.get('queries')
    if not isinstance(qs, list) or not 5 <= len(qs) <= 20 or not all(isinstance(q,dict) for q in qs):
        raise ValueError('课题检索须5–20条明确检索式，覆盖五类证据任务。')
    ids = set()
    for q in qs:
        if (not re.fullmatch(r'[A-Za-z0-9_]+', q.get('query_id', ''))
                or q['query_id'] in ids or q.get('purpose') not in PURPOSES
                or not text(q.get('term')) or not text(q.get('rationale'))):
            raise ValueError('检索编号、用途、检索式或理由无效。')
        ids.add(q['query_id'])
    if {q['purpose'] for q in qs} != set(PURPOSES):
        raise ValueError('须覆盖背景、最近似研究、定义、方法和冲突证据。')
    for name in ('search_scope', 'stopping_rule'):
        if not text(value.get(name)):
            raise ValueError('须明确检索范围和停止条件。')
    if value.get('data_level') not in {'PUBLIC', 'SYNTHETIC'}:
        raise ValueError('检索问题仅接受操作者声明的PUBLIC或SYNTHETIC。')
    out = Path(output).resolve()
    if not out.is_relative_to(root / '内部运行') or out.exists():
        raise ValueError('检索计划须写入全新内部运行目录。')
    # 查询按人工/模型实际生成的内容冻结，不从旧题库或R模板拼接。
    value.update(version=1, route='specified_topic', created_at=datetime.now(TZ).isoformat(),
                 status='PLAN_PREPARED', scientific_acceptance=False)
    out.mkdir(parents=True)
    save(out / '检索计划.json', value)
    return dict(status='LITERATURE_PLAN_PREPARED', packet=str(out / '检索计划.json'),
                retrieval_run=False, scientific_acceptance=False)


def collect(root, plan_path, fetch=request, page_size=200, max_pages=5, call_budget=60):
    root = Path(root).resolve()
    plan_path = Path(plan_path).resolve()
    if not plan_path.is_relative_to(root / '内部运行'):
        raise ValueError('课题检索计划须在内部运行目录。')
    plan = read(plan_path)
    if plan.get('route') != 'specified_topic' or plan.get('version') != 1:
        raise ValueError('须使用literature-plan生成的明确课题计划。')
    if plan.get('data_level')=='SYNTHETIC' and fetch is request:
        raise ValueError('合成检索计划只能使用模拟接口，不执行真实网络请求。')
    qs=plan.get('queries')
    if (not isinstance(qs,list) or not 5 <= len(qs) <= 20 or not all(isinstance(q,dict) for q in qs)
            or {q.get('purpose') for q in qs}!=set(PURPOSES)
            or len({q.get('query_id') for q in qs})!=len(qs)
            or any(not re.fullmatch(r'[A-Za-z0-9_]+',q.get('query_id',''))
                   or not text(q.get('term')) or not text(q.get('rationale')) for q in qs)):
        raise ValueError('课题检索计划查询无效。')
    if not (1 <= page_size <= 200 and 1 <= max_pages <= 50 and 1 <= call_budget <= 200):
        raise ValueError('分页和调用预算无效。')
    now = datetime.now(TZ)
    stamp = now.isoformat(timespec='microseconds')
    base = root / CACHE
    out = base / '课题检索' / now.strftime('%Y-%m-%d/%H%M%S_%f')
    out.mkdir(parents=True, exist_ok=False)
    save(out / '检索计划.json', plan)
    db = connect(base)
    state = dict(day=now.date().isoformat(), status='RUNNING', route='specified_topic',
                 question=plan['question'], output_dir=str(out), queries=[], calls=0,
                 plan_sha256=sha(plan_path), error='', scientific_acceptance=False)
    selected, key = set(), ''
    def call(endpoint, params, filename):
        if state['calls'] >= call_budget:
            raise RuntimeError('调用预算耗尽，保留已采集证据，不宣称完成。')
        state['calls'] += 1
        raw = fetch(endpoint, params, key)
        (out / filename).write_bytes(raw.replace(key.encode(), b'[REDACTED]'))
        save(out / (filename + '.request.json'), params)
        return raw
    try:
        key = (root / '.secrets/ncbi_api_key.txt').read_text(encoding='utf-8-sig').strip()
        if not key or '\n' in key:
            raise ValueError('缺有效PubMed密钥。')
        for q in plan['queries']:
            receipt = dict(**q, total_hits=None, fetched=0, complete=False, accessed_at=stamp)
            state['queries'].append(receipt)
            seen = set()
            for page in range(max_pages):
                start = page * page_size
                if start >= 9999:
                    break
                params = dict(db='pubmed', retmode='json', term=q['term'], sort='relevance',
                              retstart=start, retmax=min(page_size, 9999-start))
                # 不沿用热点时间窗和期刊白名单；全部范围由该题检索式决定。
                name = f"{q['query_id']}_{page}"
                result = json.loads(call('esearch.fcgi', params, name+'_search.json'))
                found = result.get('esearchresult', {})
                if 'count' not in found or found.get('errorlist') or result.get('error'):
                    raise ValueError('PubMed查询异常：'+q['query_id'])
                count, ids = int(found['count']), found.get('idlist', [])
                if receipt['total_hits'] is not None and count != receipt['total_hits']:
                    raise ValueError('检索期间总量变化，不能声称分页完整。')
                receipt['total_hits'] = count
                if len(ids) != min(params['retmax'], max(0,count-start)) or seen.intersection(ids) or len(ids)!=len(set(ids)):
                    raise ValueError('分页记录重复或缺失。')
                seen.update(ids)
                if ids:
                    xml = call('efetch.fcgi', dict(db='pubmed',retmode='xml',id=','.join(ids)), name+'_fetch.xml')
                    rows = enrich(xml, dict(query_id=q['query_id'],domain=q['purpose']), stamp)
                    if len(rows)!=len(ids) or {r['pmid'] for r in rows}!=set(ids):
                        raise ValueError('返回PMID与请求不一致。')
                    with db:
                        for row in rows:
                            selected.add(upsert(db,row,stamp,q['query_id']))
                receipt['fetched'] = len(seen)
                receipt['complete'] = len(seen)==count
                if receipt['complete']:
                    break
            save(out/'采集状态.json',state)
        state['status'] = 'COLLECTED' if all(q['complete'] for q in state['queries']) else 'PARTIAL'
    except Exception as exc:
        state['status'] = 'FAILED'
        state['error'] = str(exc).replace(key,'[REDACTED]') if key else str(exc)
    finally:
        records=[]
        for pmid in sorted(selected):
            row=json.loads(db.execute('SELECT payload FROM papers WHERE pmid=?',(pmid,)).fetchone()[0])
            row['query_ids']=[r[0] for r in db.execute('SELECT DISTINCT query_id FROM sightings WHERE run_id=? AND pmid=?',(stamp,pmid))]
            records.append(row)
        db.close()
        state.update(candidate_count=len(records),coverage_complete=state['status']=='COLLECTED',selection_status='CACHE_ONLY_NOT_KNOWLEDGE')
        save(out/'候选文献.json',records)
        save(out/'采集状态.json',state)
        save(base/'最新课题检索.json',state)
    return state


def build(root, specification, output):
    """只输出操作者已经写清的设计依据及其证据，不自动创造研究结论。"""
    root=Path(root).resolve()
    spec=read(specification)
    if not text(spec.get('question')) or not text(spec.get('selection_rationale')):
        raise ValueError('课题及证据选择理由不能为空。')
    if any(k in spec['question'].casefold() for k in ('骨不连','nonunion')):
        raise ValueError('用户已排除骨不连方向。')
    pmids=spec.get('selected_pmids')
    if not isinstance(pmids,list) or not pmids or not all(text(p) for p in pmids) or len(pmids)!=len(set(pmids)):
        raise ValueError('须明确选择不重复的已解读文献。')
    available={p['pmid']:p for p in library(root)}
    if not set(pmids)<=available.keys():
        raise ValueError('课题材料只能复用已解读且来源复核有效的知识。')
    decisions=spec.get('design_basis')
    if not isinstance(decisions,list) or not decisions:
        raise ValueError('须给出实际统计/设计取舍。')
    for d in decisions:
        if (not isinstance(d,dict) or any(not text(d.get(k)) for k in ('aspect','decision','rationale','data_applicability'))
                or d.get('action') not in {'adopt','adapt','decline'}
                or not isinstance(d.get('evidence_pmids'),list) or not d['evidence_pmids']
                or not all(text(p) for p in d['evidence_pmids']) or not set(d['evidence_pmids'])<=set(pmids)
                or type(d.get('requires_full_text',False)) is not bool):
            raise ValueError('设计决定须引用所选证据，说明本地适用条件及取舍。')
        if d.get('requires_full_text',False) and any(available[p]['card']['reading_level']!='full_text' for p in d['evidence_pmids']):
            raise ValueError('全文方法决定不能以摘要替代。')
    # discovery材料仍遵守原有隔离：用户边界、中性能力、文献；不加载历史和R。
    from agent.research.topic_context import _source, prepare as prepare_context
    scope=_source(root,spec.get('user_scope'),'user_scope')
    capability=_source(root,spec.get('capability_summary'),'capability_summary')
    level=spec.get('data_level')
    if level not in {'PUBLIC','SYNTHETIC'}:
        raise ValueError('必须声明本包PUBLIC或SYNTHETIC。')
    out=Path(output).resolve()
    if out.exists() or not out.is_relative_to(root/'文献/课题证据'):
        raise ValueError('交接只写入全新文献/课题证据目录。')
    out.mkdir(parents=True)
    evidence=[]
    for pmid in pmids:
        item=available[pmid]
        source=Path(item['collection'])
        card=item['card']
        content=item['record']['abstract']
        if card['reading_level']=='full_text':
            content=(source/card['full_text_source']['path']).read_text(encoding='utf-8-sig')
        target=out/(pmid+'.txt')
        target.write_text(content,encoding='utf-8')
        evidence.append(dict(pmid=pmid,card=card,record=item['record'],source_packet=item['packet'],
                             source_packet_sha256=item['sha256'],text=target.relative_to(root).as_posix(),text_sha256=sha(target)))
    value=dict(question=spec['question'],selection_rationale=spec['selection_rationale'],evidence=evidence,
               design_basis=decisions,scientific_acceptance=False,
               note='本材料支持初始问题讨论；创新性和字段可行性仍按既有comparison流程核查。')
    save(out/'证据与设计.json',value)
    materials=[dict(id='user_scope',kind='user_scope',path=scope.relative_to(root).as_posix(),sha256=sha(scope),data_level=level),
               dict(id='capability',kind='capability_summary',path=capability.relative_to(root).as_posix(),sha256=sha(capability),data_level=level),
               dict(id='literature_design',kind='literature',path=(out/'证据与设计.json').relative_to(root).as_posix(),sha256=sha(out/'证据与设计.json'),data_level=level)]
    for e in evidence:
        materials.append(dict(id='paper_'+e['pmid'],kind='literature',path=e['text'],sha256=e['text_sha256'],data_level=level))
    manifest=out/'选题材料清单.json'
    save(manifest,dict(stage='discovery',materials=materials))
    context=root/'内部运行/文献课题交接'/out.name
    result=prepare_context(root,manifest,context)
    save(out/'交接登记.json',result)
    return dict(status='LITERATURE_CONTEXT_BUILT',output_dir=str(out),packet=result['packet'],
                papers=len(evidence),models_run=False,scientific_acceptance=False)
