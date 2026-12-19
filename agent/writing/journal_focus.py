"""期刊近期内容画像和最终推荐；来源版本核对不代替实质阅读。"""
import calendar
import hashlib
import json
import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from agent.literature.daily_knowledge import read,save,enrich
from agent.literature.pubmed import TZ,request

CACHE='内部运行/期刊追踪'
PROFILE='文献/期刊画像'
FIT='方案/期刊适配.json'


def text_fields(value,keys,message):
    if not isinstance(value,dict) or any(not isinstance(value.get(k),str) or not value[k].strip() for k in keys):
        raise ValueError(message)


def quoted_source(root,source,prefix):
    if not isinstance(source,dict):raise ValueError('来源须有路径、版本、URL和原文摘录。')
    p=local(root,source.get('path'),prefix)
    text_fields(source,('sha256','url','excerpt'),'来源缺少版本、URL或摘录。')
    if sha(p)!=source['sha256'] or not re.match(r'^https://\S+$',source['url']) or len(source['excerpt'])<20 or source['excerpt'] not in p.read_text(encoding='utf-8-sig'):
        raise ValueError('来源版本或原文摘录不一致。')
    return p


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def local(root,relative,prefix):
    if not isinstance(relative,str) or not relative or Path(relative).is_absolute() or ':' in relative or '..' in Path(relative).parts:
        raise ValueError('期刊证据须为系统内相对路径。')
    p=(root/relative).resolve()
    if not p.is_relative_to(root/prefix) or not p.is_file():raise ValueError('期刊证据不存在或越界。')
    return p


def collect(root,specification,fetch=request,now=None,page_size=200,max_pages=5,reuse=False):
    root=Path(root).resolve();spec=read(specification);now=now or datetime.now(TZ)
    name=spec.get('journal','');months=spec.get('months',6)
    if not isinstance(name,str) or not name.strip() or any(c in name for c in '\"\r\n') or type(months) is not int or not 2<=months<=12:
        raise ValueError('须指定单一期刊及2–12个月窗口，默认6个月。')
    if spec.get('data_level') not in {'PUBLIC','SYNTHETIC'}:raise ValueError('须声明公开或合成检索。')
    if not 1<=page_size<=200 or not 1<=max_pages<=40:raise ValueError('期刊分页预算无效。')
    if spec['data_level']=='SYNTHETIC' and fetch is request:raise ValueError('合成任务不能真实联网。')
    ordinal=now.year*12+now.month-1-months;y,m=divmod(ordinal,12);m+=1
    start=now.replace(year=y,month=m,day=min(now.day,calendar.monthrange(y,m)[1]))
    query=f'"{name}"[Journal] AND ({start:%Y/%m/%d}:{now:%Y/%m/%d}[pdat])'
    out=root/CACHE/now.strftime('%Y%m%d_%H%M%S_%f');out.mkdir(parents=True,exist_ok=False)
    state=dict(journal=name,months=months,start_date=start.date().isoformat(),end_date=now.date().isoformat(),
               collected_at=now.isoformat(),status='RUNNING',query=query,total_hits=None,coverage_complete=False,output_dir=str(out))
    rows=[];seen=set();key=''
    try:
        key=(root/'.secrets/ncbi_api_key.txt').read_text(encoding='utf-8-sig').strip()
        if not key or '\n' in key:raise ValueError('缺少有效PubMed密钥。')
        aliases=spec.get('journal_aliases',[])
        if not isinstance(aliases,list) or any(not isinstance(a,str) or not a.strip() or any(c in a for c in '\"\r\n') for a in aliases):raise ValueError('刊名备选须为明确字符串列表。')
        map_path=root/CACHE/'刊名检索映射.json'
        mapping=read(map_path) if map_path.exists() else {}
        cached=mapping.get(name,{})
        names=list(dict.fromkeys(([cached['term']] if cached.get('term') else [])+[name]+aliases))
        probes=[]
        for candidate in names:
            term=f'"{candidate}"[Journal] AND ({start:%Y/%m/%d}:{now:%Y/%m/%d}[pdat])'
            params=dict(db='pubmed',retmode='json',term=term,retstart=0,retmax=0)
            raw=fetch('esearch.fcgi',params,key)
            (out/f'probe_{len(probes)}.json').write_bytes(raw.replace(key.encode(),b'[REDACTED]'))
            data=json.loads(raw);result=data.get('esearchresult',{})
            if data.get('error') or result.get('errorlist') or 'count' not in result:raise ValueError('期刊廉价探针失败。')
            count=int(result['count']);probes.append(dict(journal_term=candidate,query=term,total_hits=count))
            query=term
            if count>0:break
        save(out/'刊名探针.json',probes);state.update(query=query,total_hits=count,journal_term=candidate,probe_hits=count)
        if count>0:
            mapping[name]=dict(term=candidate,query=query,total_hits=count,checked_at=now.isoformat())
            save(map_path,mapping)
        cache_id=hashlib.sha256((query+'|'+spec['data_level']).encode()).hexdigest()
        cache_path=root/CACHE/('集合缓存_'+cache_id+'.json')
        if reuse and cache_path.exists():
            index=read(cache_path);old_path=local(root,index['state'],CACHE);old=read(old_path);records_path=old_path.parent/'候选文献.json'
            if old.get('status')=='COLLECTED' and old.get('coverage_complete') and old.get('total_hits')==count and index.get('records_sha256')==sha(records_path) and old.get('collected_at','')[:10]==now.isoformat()[:10]:
                save(out/'采集状态.json',dict(status='REUSED',query=query,total_hits=count,source_collection=str(old_path),probed_at=now.isoformat()))
                save(out/'期刊要求.json',spec)
                return dict(old,reused=True,probe_output_dir=str(out),probe_hits=count)
        if count==0:
            state.update(status='COLLECTED',coverage_complete=True,records=0)
            save(out/'候选文献.json',[]);save(out/'采集状态.json',state);save(out/'期刊要求.json',spec)
            return state
        for page in range(max_pages):
            params=dict(db='pubmed',retmode='json',term=query,retstart=page*page_size,retmax=page_size,sort='pub_date')
            raw=fetch('esearch.fcgi',params,key);(out/f'{page}_search.json').write_bytes(raw.replace(key.encode(),b'[REDACTED]'));save(out/f'{page}_request.json',params)
            value=json.loads(raw);result=value.get('esearchresult',{})
            if 'count' not in result or value.get('error') or result.get('errorlist'):raise ValueError('期刊查询失败。')
            total,ids=int(result['count']),result.get('idlist',[])
            if state['total_hits'] is not None and total!=state['total_hits']:raise ValueError('分页期间总量改变。')
            state['total_hits']=total
            if len(ids)!=min(page_size,max(0,total-page*page_size)) or len(ids)!=len(set(ids)) or seen.intersection(ids):raise ValueError('期刊分页重复或缺失。')
            seen.update(ids)
            if ids:
                xml=fetch('efetch.fcgi',dict(db='pubmed',retmode='xml',id=','.join(ids)),key)
                (out/f'{page}_fetch.xml').write_bytes(xml.replace(key.encode(),b'[REDACTED]'))
                batch=enrich(xml,dict(query_id='JOURNAL',domain=name),now.isoformat())
                if len(batch)!=len(ids) or {r['pmid'] for r in batch}!=set(ids):raise ValueError('期刊EFetch记录不一致。')
                rows+=batch
            state['coverage_complete']=len(seen)==total
            if state['coverage_complete']:break
        state['status']='COLLECTED' if state['coverage_complete'] else 'PARTIAL'
    except Exception as exc:state.update(status='FAILED',error=str(exc).replace(key,'[REDACTED]') if key else str(exc))
    state['records']=len(rows);save(out/'候选文献.json',rows);save(out/'采集状态.json',state)
    save(out/'期刊要求.json',spec)
    if state['status']=='COLLECTED':
        save(cache_path,dict(state=(out/'采集状态.json').relative_to(root).as_posix(),records_sha256=sha(out/'候选文献.json')))
    return state


def validate_profile(root,value):
    root=Path(root).resolve();sources={}
    collection=local(root,value.get('collection_state'),CACHE);state=read(collection)
    records_path=collection.parent/'候选文献.json'
    if state['status']!='COLLECTED' or not state['coverage_complete']:raise ValueError('期刊画像须有完整窗口采集，不能以抽样冒充总体。')
    if value.get('records_sha256')!=sha(records_path):raise ValueError('期刊文献集合已变化。')
    stamp=datetime.fromisoformat(state['collected_at'])
    if stamp.tzinfo is None or not timedelta(0)<=datetime.now(TZ)-stamp<=timedelta(days=45):raise ValueError('期刊画像已过期或时间无效，请更新近期窗口。')
    papers={r['pmid']:r for r in read(records_path)}
    for k in ('topics','workload','writing_style','selection_limits','conclusion'):
        if not isinstance(value.get(k),str) or not value[k].strip():raise ValueError('期刊画像须有近期主题、证据工作量、写法、范围及明确结论。')
    path=quoted_source(root,value.get('publisher_source'),CACHE)
    # 来源类型由实读者声明并接受独立审阅，程序不从链接推断编辑的意图。
    signals=value.get('editorial_signals',[])
    if not isinstance(signals,list) or not signals:raise ValueError('须区分官方标准、编辑明确陈述和发表样本推断。')
    for signal in signals:
        text_fields(signal,('claim','limits'),'编辑信号须说明判断及适用局限。')
        if signal.get('kind') not in {'policy','editor_statement','observed_pattern'}:raise ValueError('编辑信号类型无效。')
        p=quoted_source(root,signal.get('source'),CACHE);sources[p.relative_to(root).as_posix()]=sha(p)
    cards=value.get('papers',[])
    if not isinstance(cards,list) or len(cards)<3:raise ValueError('至少实读3篇近期同领域或关键主题原始研究，不要求相同具体问题。')
    seen=set()
    for c in cards:
        if c.get('pmid') not in papers or c['pmid'] in seen or c.get('article_type')!='original_research':raise ValueError('同行须是窗口内不重复原始研究。')
        seen.add(c['pmid']);src=c.get('source',{});p=local(root,src.get('path'),CACHE)
        if sha(p)!=src.get('sha256') or not src.get('legal_basis') or not re.match(r'^https://\S+$',src.get('url','')):raise ValueError('近期同行全文来源不完整。')
        content=p.read_text(encoding='utf-8-sig')
        text_fields(c,('question','contribution','evidence_needed','structure_and_style','transfer_reason','theme_relation'),
                    '须读清问题、贡献、主题关系、所需证据和写法，不能只计模型/图数。')
        if not c.get('anchors') or any(not a.get('location') or len(a.get('excerpt',''))<20 or a['excerpt'] not in content for a in c['anchors']):raise ValueError('同行写法判断须有全文定位。')
        sources[p.relative_to(root).as_posix()]=sha(p)
    sources.update({p.relative_to(root).as_posix():sha(p) for p in (collection,records_path,path)})
    return state,sources


def publish(root,specification,output):
    root=Path(root).resolve();value=read(specification);state,sources=validate_profile(root,value)
    out=Path(output).resolve()
    if out.exists() or not out.is_relative_to(root/PROFILE):raise ValueError('画像写入全新文献/期刊画像目录。')
    out.mkdir(parents=True);value.update(journal=state['journal'],period=[state['start_date'],state['end_date']],sources=sources)
    save(out/'画像.json',value)
    lines=[f"# {state['journal']} 近期发表画像",f"窗口 {state['start_date']} 至 {state['end_date']}；PubMed记录 {state['records']}；全文比较 {len(value['papers'])}。"]
    for k,label in [('topics','近期关注'),('workload','支撑贡献所需证据'),('writing_style','常见写法'),('selection_limits','范围与局限'),('conclusion','追踪与选题结论')]:lines+=[f'## {label}',value[k]]
    lines+=['## 依据类型与边界']+[f"{s['kind']}：{s['claim']}；局限：{s['limits']}；来源：{s['source']['url']}" for s in value['editorial_signals']]
    (out/'画像.md').write_text('\n\n'.join(lines),encoding='utf-8')
    return dict(status='JOURNAL_PROFILE_SAVED',profile=str(out/'画像.json'),scientific_acceptance=False)


def contribution_binding(project,value):
    case=value.get('contribution_case',{})
    text_fields(case,('known_position','new_question','why_difference_matters','competing_explanation',
                     'discriminating_evidence','claim_boundary','search_scope'),
                '贡献论证须说明已知、具体未知、重要性、竞争解释、可区分证据、边界及跨期刊查新范围。')
    if case.get('status') not in {'PROVISIONAL_SUPPORTED','UNRESOLVED','SUBSTANTIAL_OVERLAP'}:
        raise ValueError('创新判断须为有边界的暂定结论，不能由机器宣告首次或录用。')
    bindings={}
    for key in ('search_sources','closest_sources'):
        items=case.get(key,[])
        if not isinstance(items,list) or not items:raise ValueError('贡献判断须绑定检索凭据和最相关原文证据，不能以目标期刊替代全领域查新。')
        for source in items:
            p=quoted_source(project,source,'文献');bindings[p.relative_to(project).as_posix()]=sha(p)
    return bindings


def candidate_profiles(root,value):
    candidates=value.get('candidates',[]);sources={};names=set()
    if not isinstance(candidates,list) or len(candidates)<2:raise ValueError('首选须与至少一个实际核阅的备选比较。')
    for c in candidates:
        text_fields(c,('fit','gap','question_difference'),'候选须明确读者适配、差距及与参考研究的具体问题区别。')
        path=local(root,c.get('profile'),PROFILE);profile=read(path);state,bindings=validate_profile(root,profile)
        if state['journal'] in names:raise ValueError('候选须为不同期刊。')
        names.add(state['journal']);sources.update(bindings);sources[path.relative_to(root).as_posix()]=sha(path)
    text_fields(value,('decision_reason','structure_fit','result_meaning','evidence_sufficiency'),
                '须以结构、结果意义和证据充分性解释首选。')
    if value.get('primary_journal') not in names:raise ValueError('须从已核阅候选选一个最合适期刊。')
    return sources


def recommend(root,project,specification):
    root=Path(root).resolve();project=Path(project).resolve();value=read(specification)
    from agent.delivery.delivery_flow import require_frozen
    require_frozen(project)
    sources=candidate_profiles(root,value);novelty_binding=contribution_binding(project,value)
    binding={}
    for relative in ('方案/研究简表.json','结果/主要结果汇总.csv','交付/manuscript.docx'):
        p=(project/relative).resolve()
        if not p.is_relative_to(project) or not p.is_file():raise ValueError('最终推荐须绑定当前完整稿和主要结果。')
        binding[relative]=sha(p)
    copies={};folder=project/'文献/期刊对照'/datetime.now(TZ).strftime('%Y%m%d_%H%M%S_%f')
    folder.mkdir(parents=True,exist_ok=False)
    for i,(relative,fingerprint) in enumerate(sources.items()):
        original=local(root,relative,'')
        target=folder/(str(i)+'_'+original.name);shutil.copy2(original,target)
        copies[target.relative_to(project).as_posix()]=sha(target)
    value.update(sources=sources,project_sources=copies,contribution_binding=novelty_binding,manuscript_binding=binding,created_at=datetime.now(TZ).isoformat())
    target=project/FIT
    if target.exists():save(project/'内部运行/期刊推荐历史'/datetime.now(TZ).strftime('%Y%m%d_%H%M%S_%f.json'),read(target))
    save(target,value)
    return dict(status='PRIMARY_JOURNAL_SELECTED',primary_journal=value['primary_journal'],scientific_acceptance=False)


def check(root,project):
    root=Path(root).resolve();project=Path(project).resolve();brief=read(project/'方案/研究简表.json')
    if brief.get('journal_fit_version',0)!=1:return dict(status='LEGACY_POLICY',sources={})
    from agent.delivery.delivery_flow import require_frozen
    require_frozen(project)
    value=read(project/FIT);sources={FIT:sha(project/FIT)}
    if set(value.get('manuscript_binding',{}))!={'方案/研究简表.json','结果/主要结果汇总.csv','交付/manuscript.docx'} or len(value.get('candidates',[]))<2:
        raise ValueError('最终推荐缺少稿件绑定或候选比较。')
    for relative,fingerprint in value['manuscript_binding'].items():
        if sha(project/relative)!=fingerprint:
            from agent.core.hash_diff import mismatch
            raise mismatch('稿件或结果变化，最终期刊适配须重新核对。',value['manuscript_binding'],{k:sha(project/k) if (project/k).is_file() else None for k in value['manuscript_binding']})
    if candidate_profiles(root,value)!=value.get('sources'):raise ValueError('期刊画像或全文变化。')
    current=contribution_binding(project,value)
    if current!=value.get('contribution_binding'):raise ValueError('贡献论证来源变化。')
    sources.update(current)
    # 核对系统来源；项目内副本进入既有集中审阅快照。
    for relative,fingerprint in value['sources'].items():
        if sha(local(root,relative,''))!=fingerprint:raise ValueError('期刊来源版本变化。')
    copies=value.get('project_sources',{})
    if not isinstance(copies,dict) or len(copies)!=len(value['sources']) or sorted(copies.values())!=sorted(value['sources'].values()):
        raise ValueError('期刊审阅快照缺失或与原始来源不一致。')
    for relative,fingerprint in value.get('project_sources',{}).items():
        p=local(project,relative,'文献/期刊对照')
        if sha(p)!=fingerprint:raise ValueError('期刊审阅快照变化。')
        sources[relative]=fingerprint
    return dict(status='JOURNAL_FIT_BOUND',sources=sources,primary_journal=value['primary_journal'])


def check_review(project,value):
    brief=read(Path(project)/'方案/研究简表.json')
    if brief.get('journal_fit_version')!=1:return
    key='structure_content_and_journal_fit' if brief.get('manuscript_review_version')==1 else 'language_and_content'
    evidence=value.get('checks',{}).get(key,{}).get('evidence',[])
    cited={e.get('source') for e in evidence}
    if not {FIT,'交付/manuscript.docx'}.issubset(cited) or not any(
            isinstance(s,str) and s.startswith('文献/期刊对照/') for s in cited):
        raise ValueError('期刊适配审阅须定位本稿、推荐论证和实际期刊阅读快照，不能只给通用PASS。')
