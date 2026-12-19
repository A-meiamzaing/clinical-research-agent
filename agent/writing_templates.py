"""参考全文形成的写作模板；只组织实际证据，不推定研究结果。"""
import hashlib
import json
import re
from pathlib import Path

BASE='模板/学术写作风格'
TYPES={'cohort','joint','multistate','metabolomics','prediction'}
CORPUS='文献/写作风格语料/CAS1_100篇'
ARGUMENT_RULES='规范/结论与图表论证.md'
ARGUMENT_LIBRARY=BASE+'/论证模板库.md'
FIGURE_LIBRARY=BASE+'/图表架构模板库.md'
COUNTEREXAMPLE_LIBRARY='规范/科研写作反例库.md'
EXPERIENCE_RULES='规范/科研写作通用规则.md'
MATRIX_WORKFLOW='规范/科研写作证据矩阵与对照学习.md'
WRITING_REASONING='规范/科研写作论证与机制.md'
INTRODUCTION_TEMPLATE=BASE+'/引言写作模板.md'
EXPERIENCE_IDS={f'W{i:02d}' for i in range(1,14)}|{'S01','S02','C01','C02','M01','M02','M03'}


def load_figure(root):
    """最终绘图使用既有证据选择图谱，不依赖重新累计阅读数量。"""
    root=Path(root).resolve()
    files=[root/ARGUMENT_RULES,root/FIGURE_LIBRARY]
    return dict(content='\n\n'.join(p.read_text(encoding='utf-8-sig') for p in files),
                hashes={p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files})


def verify_corpus(root):
    root=Path(root).resolve();base=root/CORPUS
    audit=read(base/'语料审读验收.json');manifest=base/'最终100篇.json';cards=base/'100篇写作结构卡.json'
    if (audit.get('status')!='STRUCTURE_REVIEW_COMPLETE' or audit.get('cas_scheme')!='CAS'
            or audit.get('style_review_count',0)<100
            or hashlib.sha256(manifest.read_bytes()).hexdigest()!=audit.get('source_manifest_sha256')
            or hashlib.sha256(cards.read_bytes()).hexdigest()!=audit.get('style_cards_sha256')):
        raise ValueError('写作风格语料不足100篇或已改变。')
    rows=read(manifest);reviews=read(cards)
    register=read(base/'分区依据/分区登记.json')
    journals={k.casefold():v for k,v in register['journals'].items()}
    journals['bmj (clinical research ed.)']=journals['bmj']
    journals['the lancet. public health']=journals['lancet public health']
    if len(rows)<100 or len({r['doi'].casefold() for r in rows})!=len(rows) or {r['pmcid'] for r in reviews}!={r['pmcid'] for r in rows}:
        raise ValueError('语料重复或逐篇审读记录缺失。')
    for r in rows:
        if not re.fullmatch(r'PMC[0-9]+',r['pmcid']):raise ValueError('全文编号无效。')
        source=base/'全文'/r['pmcid']/'source.xml';narrative=source.parent/'narrative.md'
        grade=journals.get(r['journal'].casefold(),{})
        if (r.get('style_review_status')!='STRUCTURE_REVIEWED' or r.get('cas_zone')!=1
                or grade.get('scheme')!='CAS' or grade.get('zone')!=1 or grade.get('year')!=r.get('cas_year')
                or not 2010<=r['year']<=2020
                or hashlib.sha256(source.read_bytes()).hexdigest()!=r['source_sha256']
                or hashlib.sha256(narrative.read_bytes()).hexdigest()!=r['narrative_sha256']):
            raise ValueError('语料资格、全文或正文版本不一致。')
    return {p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in (manifest,cards,base/'语料审读验收.json',base/'分区依据/分区登记.json')}


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def experience_selection(profile):
    """经验规则须显式启用；默认不把试行规则或案例带入写作提示。"""
    rules=False;ids=[]
    if isinstance(profile,dict):
        rules=profile.get('experience_rules',False)
        if type(rules) is not bool:
            raise ValueError('experience_rules须为布尔值。')
        ids=profile.get('experience_ids',[])
        if not isinstance(ids,list) or any(not isinstance(item,str) for item in ids):
            raise ValueError('experience_ids须为W01-W13、S01-S02、C01-C02、M01-M03字符串列表。')
        if len(set(ids))!=len(ids):
            raise ValueError('experience_ids不得重复。')
        unknown=sorted(set(ids)-EXPERIENCE_IDS)
        if unknown:
            raise ValueError('experience_ids含未知编号：'+', '.join(unknown))
    return bool(rules or ids),ids


def experience_sections(text,ids):
    """只取指定编号的完整小节；R01及其他说明不随选择进入写作提示。"""
    headings=list(re.finditer(r'^##[ \t]+([^\n]*)$',text,re.MULTILINE))
    sections={}
    for i,heading in enumerate(headings):
        if not re.fullmatch(r'[WSCM][0-9]{2}(?:[ \t].*)?',heading.group(1)):
            continue
        end=headings[i+1].start() if i+1<len(headings) else len(text)
        sections[heading.group(1)[:3]]=text[heading.start():end].rstrip()
    missing=[item for item in ids if item not in sections]
    if missing:
        raise ValueError('反例库缺少所选编号：'+', '.join(missing))
    return '\n\n'.join(sections[item] for item in ids)


def load(root, profile=None):
    root=Path(root).resolve()
    base=Path(root)/BASE
    catalog=read(base/'模板目录.json')
    if catalog.get('status')!='READY_STRUCTURE_CORPUS_100':
        raise ValueError('写作模板尚未完成100篇全文的结构学习。')
    corpus_hashes=verify_corpus(root)
    rules,ids=experience_selection(profile)
    kind=profile.get('main_contribution') if isinstance(profile,dict) else None
    if kind is not None and kind not in TYPES:
        raise ValueError('主线类型须cohort/joint/multistate/metabolomics/prediction，不按P值选择模板。')
    files=[base/'共同写作风格.md']
    chosen=[]
    for item in catalog['templates']:
        if kind is None or item['id']==kind:
            files.append(base/item['file']);chosen.append(item)
    if kind and len(chosen)!=1:
        raise ValueError('写作模板目录缺少所选研究类型。')
    files.append(base/'模板目录.json')
    # 当前论证要求在旧结构模板之后加载，并绑定实际版本。
    files.append(root/ARGUMENT_RULES)
    files.extend([root/ARGUMENT_LIBRARY,root/FIGURE_LIBRARY])
    # 经验规则、证据矩阵工作流和所选反例均为可选；未启用时不进入提示，也不参与哈希。
    if rules or ids:
        files.append(root/MATRIX_WORKFLOW)
        files.append(root/WRITING_REASONING)
        files.append(root/EXPERIENCE_RULES)
    if ids:
        files.append(root/COUNTEREXAMPLE_LIBRARY)
    # 用户指定的引言组织顺序最后加载，覆盖旧三段式及原型中的建议。
    files.append(root/INTRODUCTION_TEMPLATE)
    hashes={p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    hashes.update(corpus_hashes)
    parts=[]
    for p in files:
        if p.suffix!='.md':
            continue
        text=p.read_text(encoding='utf-8')
        if p==root/COUNTEREXAMPLE_LIBRARY:
            text=experience_sections(text,ids)
        parts.append(text)
    content='\n\n'.join(parts)
    return dict(content=content,hashes=hashes,templates=chosen,
                experience_selection=dict(experience_rules=rules,experience_ids=ids))


def prepare(root,specification,output):
    root=Path(root).resolve();spec=read(specification)
    profile=spec.get('profile')
    if not isinstance(profile,dict) or profile.get('main_contribution') not in TYPES:
        raise ValueError('先依据研究目标和实际结果明确profile.main_contribution。')
    if not isinstance(profile.get('selection_reason'),str) or not profile['selection_reason'].strip():
        raise ValueError('须说明相似性和模板采用理由。')
    loaded=load(root,profile)
    facts=spec.get('facts',{})
    if not isinstance(facts,dict) or any(not isinstance(k,str) or not isinstance(v,str) for k,v in facts.items()):
        raise ValueError('填充事实须为明确文字键值，不计算或推断数字。')
    template=Path(root)/BASE/loaded['templates'][0]['file']
    body=template.read_text(encoding='utf-8')
    slots=set(re.findall(r'\{\{([a-z_]+)\}\}',body))
    if not set(facts)<=slots:
        raise ValueError('存在未知模板字段。')
    for k,v in facts.items():body=body.replace('{{'+k+'}}',v)
    out=Path(output).resolve()
    if out.exists() or not out.is_relative_to(root/'内部运行'):
        raise ValueError('模板草稿须保存到全新内部运行目录。')
    out.mkdir(parents=True)
    (out/'manuscript_draft.md').write_text(body,encoding='utf-8')
    (out/'写作风格.md').write_text(loaded['content'],encoding='utf-8')
    missing=sorted(set(re.findall(r'\{\{([a-z_]+)\}\}',body)))
    result=dict(status='TEMPLATE_DRAFT_PREPARED',template=profile['main_contribution'],selection_reason=profile['selection_reason'],
                missing_slots=missing,template_sha256=loaded['hashes'],scientific_acceptance=False,
                experience_selection=loaded['experience_selection'],
                note='模板草稿不是成稿；数字、方法、引用和声明仍须绑定实际证据。')
    (out/'模板选择.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return {**result,'output_dir':str(out)}
