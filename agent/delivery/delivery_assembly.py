"""交付构件与确定性数字绑定；不替代科学审阅和视觉QA。"""
from pathlib import Path
from zipfile import ZipFile, BadZipFile
from io import BytesIO
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from PIL import Image
from agent.core.lite import read, sha, file

MANIFEST = '交付/装配清单.json'
FACTS = '方案/文稿事实.json'
DOCS = {'manuscript.docx','中文稿.docx','supplementary_material.docx','cover_letter.docx','拟投期刊推荐.docx'}
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'


def enabled(project):
    v = read(file(project,'方案/研究简表.json')).get('assembly_policy_version',0)
    if type(v) is not int or v not in {0,1}:
        raise ValueError('装配策略版本须为0或1。')
    return v == 1


def norm(s):
    return re.sub(r'\s+',' ',s).strip()


def image_digest(data):
    with Image.open(BytesIO(data)) as im:
        im = im.convert('RGBA')
        return hashlib.sha256(str(im.size).encode()+im.tobytes()).hexdigest()


def inspect_docx(path):
    with ZipFile(path) as z:
        tree = ET.fromstring(z.read('word/document.xml'))
        rels = ET.fromstring(z.read('word/_rels/document.xml.rels'))
        targets = {r.attrib['Id']:r.attrib['Target'] for r in rels if r.attrib.get('TargetMode') != 'External'}
        blocks=[]
        for block in tree.find(W+'body'):
            if block.tag not in {W+'p',W+'tbl'}:
                if block.tag==W+'sectPr': continue
                raise ValueError('未支持的DOCX正文构件：'+block.tag)
            images=[]
            for n in block.iter():
                ident=n.attrib.get(R+'embed')
                if ident:
                    target=targets.get(ident,'')
                    if not target.startswith('media/') or '..' in Path(target).parts:
                        raise ValueError('图片关系缺失或不属于文档内嵌媒体。')
                    images.append(image_digest(z.read('word/'+target)))
            blocks.append(dict(kind='table' if block.tag==W+'tbl' else 'paragraph',
                text=''.join(n.text or '' for n in block.iter(W+'t')),images=images,
                numeric_text='\n'.join(''.join(n.text or '' for n in para.iter(W+'t')) for para in block.iter(W+'p')) if block.tag==W+'tbl' else ''.join(n.text or '' for n in block.iter(W+'t'))))
    return blocks


def facts(project):
    """只读取明确聚合单元格；不扫描个体数据，不自动刷新旧hash。"""
    from agent.review.evidence_sufficiency import _source
    value=read(file(project,FACTS))
    if value.get('version') != 1 or not isinstance(value.get('facts'),dict):
        raise ValueError('文稿事实格式错误。')
    import csv
    output={}
    for ident,item in value['facts'].items():
        if not re.fullmatch(r'[a-z][a-z0-9_]*',ident):
            raise ValueError('事实编号格式错误。')
        for key in ('meaning','unit','population','model','reference','time_window'):
            if not isinstance(item.get(key),str) or not item[key].strip():
                raise ValueError('事实缺少语义身份：'+ident+'/'+key)
        source=item.get('source',{})
        relative,_=_source(Path(project).resolve(),source)
        if not relative.startswith('结果/') or not relative.endswith('.csv'):
            raise ValueError('数字事实只能来自聚合CSV。')
        with file(project,relative).open(encoding='utf-8-sig',newline='') as stream:
            rows=list(csv.DictReader(stream))
        row=next(r for r in rows if all(r.get(k)==v for k,v in source['selector'].items()))
        column=item.get('column')
        if column not in row:
            raise ValueError('事实列不存在。')
        raw=row[column]
        fmt=item.get('format','text')
        if fmt=='text':
            output[ident]=raw
        elif re.fullmatch(r'\.[0-6]f',fmt):
            from decimal import Decimal
            number=Decimal(raw)
            if not number.is_finite():
                raise ValueError('事实数值不是有限值。')
            output[ident]=format(number,fmt)
        else:
            raise ValueError('只允许明确text或小数位格式，不做隐式换算。')
    return output


def inject(text, values):
    def replace(match):
        ident=match.group(1)
        if ident not in values:
            raise ValueError('未定义数字占位符：'+ident)
        return values[ident]
    text=re.sub(r'\{\{([a-z][a-z0-9_]*)\}\}',replace,text)
    if '{{' in text or '}}' in text:
        raise ValueError('存在未识别的占位符。')
    return text


def citations(text):
    found=[]
    for group in re.findall(r'[\[［]([\d,，\s–-]+)[\]］]',text):
        ids=set()
        for token in re.split('[,，]',group):
            parts=re.split('[–-]',token.strip())
            if len(parts)==1 and parts[0].isdigit(): ids.add(int(parts[0]))
            elif len(parts)==2 and all(p.isdigit() for p in parts) and 0<int(parts[0])<=int(parts[1])<=10000:
                ids.update(range(int(parts[0]),int(parts[1])+1))
            else: raise ValueError('引用编号格式错误。')
        found.append(ids)
    return set().union(*found) if found else set(),len(found)


class AssemblyError(ValueError):
    def __init__(self, issues, report=None):
        self.issues = issues
        self.report = report or {}
        super().__init__('装配检查发现%d项问题：\n%s' % (len(issues), '\n'.join(
            '%s%s：%s' % (i.get('document',''), '/' + str(i['block']) if i.get('block') else '', i['message']) for i in issues)))


def auxiliary_numeric_blocks(path):
    """页眉页脚与脚注数字单列，避免混入正文装配邻接关系。"""
    blocks=[]
    with ZipFile(path) as z:
        for name in sorted(z.namelist()):
            if not re.fullmatch(r'word/(?:header\d+|footer\d+|footnotes|endnotes)\.xml',name):continue
            tree=ET.fromstring(z.read(name))
            for index,p in enumerate(tree.iter(W+'p'),1):
                text=''.join(n.text or '' for n in p.iter(W+'t'))
                instruction=' '.join(n.text or '' for n in p.iter(W+'instrText'))
                blocks.append(dict(kind='auxiliary',text=text,location=name+':p'+str(index),uncached_page_field=bool(re.search(r'\bPAGE\b',instruction)) and not re.search(r'\d',text)))
    return blocks


def numeric_audit(blocks, spec, values, auxiliary=None):
    """自由数字只列待确认；明确格式错误阻断，裸值相等不证明语义。"""
    issues=[];numbers=[];warnings=[]
    bound=[inject(b['template'],values) for b in spec.get('fact_bindings',[]) if b.get('fact_id') in values]
    heading=spec.get('references',{}).get('heading','')
    in_refs=False
    for index,b in enumerate(list(blocks)+list(auxiliary or []),1):
        text=b.get('numeric_text',b['text'])
        if b.get('kind')!='auxiliary':
            if heading and norm(text)==norm(heading):in_refs=True
            if in_refs:continue
        if b.get('uncached_page_field'):warnings.append(dict(block=index,location=b['location'],code='UNCACHED_PAGE_FIELD',message='页码域无缓存文本，需在实际渲染后确认，不自动判为空页码'))
        for pattern,code,message in [
            (r'\b[Pp]\s*[=＝]\s*0(?:\.0+)?(?![\d.])','ZERO_P','P值不得写成0或0.00000；须依原结果用适当精度/阈值'),
            (r'(?:\bpp?\.|页码|第)\s*(?:[-–]|页|$)','EMPTY_PAGE','疑似空页码标签')]:
            if re.search(pattern,text):issues.append(dict(code=code,block=index,message=message))
        if re.search(r'\b(?:HR|OR|RR|SHR)\s*[=:]?\s*\d',text) and re.search(r'\([\d.]+\s*[-–,，]\s*[\d.]+\)',text) and not re.search(r'\bCI\b|confidence interval|置信区间',text,re.I):
            issues.append(dict(code='MISSING_CI_LABEL',block=index,message='效应区间缺CI/置信区间标签'))
        if re.match(r'^\s*(?:Figure|Table|图|表)\s*S?\d+',text,re.I):continue
        cleaned=re.sub(r'[\[［][\d,，\s–-]+[\]］]','',text)
        for m in re.finditer(r'(?<![\w.])[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?%?',cleaned):
            number=m.group();context=cleaned[max(0,m.start()-40):m.end()+40]
            located=any(hit.start()<=m.start() and m.end()<=hit.end()
                for expected in bound
                for hit in re.finditer(re.escape(re.sub(r'[\[［][\d,，\s–-]+[\]］]','',expected)),cleaned))
            numbers.append(dict(block=index,location=b.get('location','body:'+str(index)),value=number,context=context,
                status='IN_CONTEXT_BOUND_FACT' if located else 'UNBOUND_REQUIRES_CONTEXT_REVIEW'))
    return dict(issues=issues,warnings=warnings,numbers=numbers,semantic_acceptance=False)


def check(project, *, candidates=None, documents=None, raise_errors=True):
    if not enabled(project):return dict(status='LEGACY_ASSEMBLY_POLICY',sources={},models_run=False)
    issues=[];sources={};audits={};all_blocks={};paths={}
    def add(message,document='',block=None,code='ASSEMBLY'):
        issues.append(dict(code=code,document=document,block=block,message=message))
    def capture(fn,document='',block=None):
        try:return fn()
        except (ValueError,KeyError,TypeError,OSError,StopIteration,ET.ParseError,BadZipFile,ArithmeticError) as exc:
            add(str(exc) or type(exc).__name__,document,block);return None
    manifest=capture(lambda:read(file(project,MANIFEST)))
    if not isinstance(manifest,dict):
        if raise_errors:raise AssemblyError(issues)
        return dict(status='ASSEMBLY_INVALID',issues=issues,sources={})
    docs=manifest.get('documents',{})
    if not isinstance(docs,dict):add('装配documents须为对象。');docs={}
    if manifest.get('version')!=1 or set(docs)!=DOCS:add('装配清单须明确五份DOCX的范围。')
    selected=set(documents) if documents is not None else set(docs)
    if not selected or not selected<=set(docs):add('检查文档子集为空或未知。');selected &= set(docs)
    fact_spec=capture(lambda:read(file(project,FACTS))) or {}
    values={}
    # Each independent source is validated; one bad source cannot suppress the others.
    for ident,item in fact_spec.get('facts',{}).items():
        value=capture(lambda ident=ident,item=item:fact_value(project,ident,item))
        if value is not None:values[ident]=value
    for rel in (MANIFEST,FACTS):
        if (Path(project)/rel).is_file():sources[rel]=sha(Path(project)/rel)
    for item in fact_spec.get('facts',{}).values():
        if isinstance(item,dict) and isinstance(item.get('source'),dict) and item['source'].get('path'):
            sources[item['source']['path']]=item['source'].get('sha256','')
    candidates=candidates or {}
    def blocks_for(name):
        if name not in all_blocks:
            path=capture(lambda:file(project,candidates.get(name,'交付/'+name)),name)
            if path:
                paths[name]=path;all_blocks[name]=capture(lambda:inspect_docx(path),name)
                sources['交付/'+name]=sha(path)
            else:all_blocks[name]=None
        return all_blocks[name]
    layout=Path(project)/'方案/证据布局.json'
    if layout.is_file():
        sources['方案/证据布局.json']=sha(layout)
        for display in (capture(lambda:read(layout)) or {}).get('displays',[]):
            target='manuscript.docx' if display.get('placement')=='main' else 'supplementary_material.docx'
            if target not in selected:continue
            if display.get('kind')=='figure' and display.get('output') not in {f.get('source') for f in docs[target].get('figures',[])}:add('装配清单遗漏已规划图片，不能用零图清单自证通过。',target)
            if display.get('kind')=='table' and norm(display.get('caption','')) not in {norm(t.get('caption','')) for t in docs[target].get('tables',[])}:add('装配清单遗漏已规划表格。',target)
    for name in sorted(selected):
        spec=docs[name]
        if not isinstance(spec,dict):add('文档合同须为对象。',name);continue
        blocks=blocks_for(name)
        if blocks is None:continue
        text='\n'.join(b['text'] for b in blocks)
        if spec.get('scope') not in {'full','body_translation','support','letter','recommendation'} or not spec.get('scope_reason'):add('须明确文档交付范围及依据。',name)
        if '{{' in text or '}}' in text:add('最终稿仍有占位符。',name)
        for section in spec.get('sections',[]):
            if not any(norm(b['text'])==norm(section) for b in blocks):add('文档缺声明或章节：'+section,name)
        figures=spec.get('figures');tables=spec.get('tables')
        if not isinstance(figures,list) or not isinstance(tables,list):add('必须显式列出图表，允许空列表。',name);continue
        if any(not isinstance(i,dict) or not isinstance(i.get('caption'),str) or not isinstance(i.get('id'),str) for i in figures+tables):add('图表合同须有文字编号与标题。',name);continue
        if sum(len(b['images']) for b in blocks)!=len(figures) or sum(b['kind']=='table' for b in blocks)!=len(tables):add('文档图表构件数量不符。',name)
        for kind,items in [('figure',figures),('table',tables)]:
            if len({i.get('id') for i in items})!=len(items):add('图表编号重复。',name)
            for item in items:
                positions=[i for i,b in enumerate(blocks) if norm(b['text'])==norm(item.get('caption',''))]
                if len(positions)!=1:add('图表标题缺失或重复：'+str(item.get('id')),name);continue
                i=positions[0];nearby=blocks[max(0,i-1):i+2]
                if kind=='figure':
                    path=capture(lambda:file(project,item['source']),name,i+1)
                    if not path:continue
                    if sha(path)!=item.get('sha256'):add('图源版本改变。',name,i+1)
                    sources[item['source']]=sha(path)
                    digest=capture(lambda:image_digest(path.read_bytes()),name,i+1)
                    if digest is not None and not any(digest in b['images'] for b in nearby):add('图注与内嵌图身份不符：'+str(item.get('id')),name,i+1)
                elif not any(b['kind']=='table' for b in nearby):add('表注没有对应表格。',name,i+1)
        refs=spec.get('references',{});heading=refs.get('heading','');listed=set();body=text
        if heading:
            positions=[i for i,b in enumerate(blocks) if norm(b['text'])==norm(heading)]
            if len(positions)!=1:add('参考文献节缺失或重复。',name)
            else:
                pos=positions[0];body='\n'.join(b['text'] for b in blocks[:pos])
                nums=list(map(int,re.findall(r'(?m)^\s*(\d+)[.．、]\s*','\n'.join(b['text'] for b in blocks[pos+1:]))))
                listed=set(nums)
                if len(nums)!=len(listed):add('参考文献编号重复。',name)
        if listed!=set(refs.get('ids',[])):add('参考文献条目不符。',name)
        citation_result=capture(lambda:citations(body),name)
        used,count=citation_result if citation_result is not None else (set(),0)
        if used!=set(refs.get('citation_ids',[])) or count!=refs.get('citation_occurrences'):add('文内引用构件不符。',name)
        external=spec.get('external_components',[]);valid_external=[]
        for e in external:
            target=docs.get(e.get('document'));kind=e.get('kind')
            if not target or e.get('document')==name or kind not in {'figure','table','reference'}:add('外部构件指向无效。',name);continue
            target_ids=set(target.get('references',{}).get('ids',[])) if kind=='reference' else {i.get('id') for i in target.get(kind+'s',[])}
            if e.get('id') not in target_ids:add('外部构件不存在。',name);continue
            target_blocks=blocks_for(e['document'])
            if target_blocks is None:continue
            if kind=='reference':actual=bool(re.search(r'(?m)^\s*'+re.escape(str(e['id']))+r'[.．、]\s','\n'.join(b['text'] for b in target_blocks)))
            else:
                part=next(i for i in target[kind+'s'] if i['id']==e['id']);positions=[i for i,b in enumerate(target_blocks) if norm(b['text'])==norm(part['caption'])];actual=len(positions)==1
                if actual:
                    nearby=target_blocks[max(0,positions[0]-1):positions[0]+2]
                    if kind=='table':actual=any(b['kind']=='table' for b in nearby)
                    else:
                        external_path=capture(lambda:file(project,part['source']),name)
                        if external_path:
                            sources[part['source']]=sha(external_path)
                            if sha(external_path)!=part.get('sha256'):add('外部构件图源版本改变。',name)
                        img=capture(lambda:image_digest(external_path.read_bytes()),name) if external_path else None
                        actual=img is not None and any(img in b['images'] for b in nearby)
            if not actual:add('外部构件不存在或实际内容不符。',name)
            else:valid_external.append(e)
        if not used<=listed|{e['id'] for e in valid_external if e['kind']=='reference'}:add('引用没有本地或外部参考条目。',name)
        for label,number in re.findall(r'(Figure|Table|图|表)\s*(S?\d+)(?![0-9A-Za-z])',body,re.I):
            kind='figure' if label.lower() in {'figure','图'} else 'table'
            if number not in {i['id'] for i in spec[kind+'s']}|{e['id'] for e in valid_external if e['kind']==kind}:add('正文引用的图表不存在：'+label+number,name)
        for binding in spec.get('fact_bindings',[]):
            ident=binding.get('fact_id')
            if ident not in fact_spec.get('facts',{}):add('未定义事实绑定。',name);continue
            if ident not in values:continue
            template=binding.get('template','')
            if '{{'+ident+'}}' not in template or type(binding.get('occurrences')) is not int or binding['occurrences']<=0:add('事实绑定须有具体语境和正数出现次数。',name);continue
            if text.count(inject(template,values))!=binding['occurrences']:add('正文数字/语义位置与事实源不符：'+ident,name)
        required=spec.get('required_fact_ids');bound={b.get('fact_id') for b in spec.get('fact_bindings',[])}
        if not isinstance(required,list) or not set(required)<=set(fact_spec.get('facts',{})) or not set(required)<=bound:add('关键事实缺少最终稿定位绑定。',name)
        if name in {'manuscript.docx','中文稿.docx'} and not required:add('中英文正文必须绑定关键事实。',name)
        from agent.writing.table_styles import audit_three_line
        if capture(lambda:audit_three_line(paths[name]),name):add('装配表格不是三线表。',name)
        audit=capture(lambda:numeric_audit(blocks,spec,values,auxiliary_numeric_blocks(paths[name])),name)
        if audit:
            audits[name]=audit
            for issue in audit['issues']:add(issue['message'],name,issue['block'],issue['code'])
        sources['交付/'+name]=sha(paths[name])
    result=dict(status='ASSEMBLY_INVALID' if issues else 'ASSEMBLY_CHECKED' if selected==DOCS else 'ASSEMBLY_SUBSET_CHECKED',
        documents=sorted(selected),complete_delivery_check=selected==DOCS,issues=issues,numeric_audit=audits,sources=sources,models_run=False,scientific_acceptance=False)
    if issues and raise_errors:raise AssemblyError(issues,result)
    return result


def fact_value(project, ident, item):
    from agent.review.evidence_sufficiency import _source
    import csv
    if not re.fullmatch(r'[a-z][a-z0-9_]*',ident):raise ValueError('事实编号格式错误：'+ident)
    for key in ('meaning','unit','population','model','reference','time_window'):
        if not isinstance(item.get(key),str) or not item[key].strip():raise ValueError('事实缺少语义身份：'+ident+'/'+key)
    relative,_=_source(Path(project).resolve(),item['source'])
    if not relative.startswith('结果/') or not relative.endswith('.csv'):raise ValueError('数字事实只能来自聚合CSV。')
    with file(project,relative).open(encoding='utf-8-sig',newline='') as stream:rows=list(csv.DictReader(stream))
    rows=[r for r in rows if all(r.get(k)==v for k,v in item['source']['selector'].items())]
    if len(rows)!=1:raise ValueError('事实行须唯一：'+ident)
    if item.get('column') not in rows[0]:raise ValueError('事实列不存在：'+ident)
    raw=rows[0][item['column']];fmt=item.get('format','text')
    if fmt=='text':return raw
    if not re.fullmatch(r'\.[0-6]f',fmt):raise ValueError('只允许明确text或小数位格式，不做隐式换算。')
    from decimal import Decimal
    number=Decimal(raw)
    if not number.is_finite():raise ValueError('事实数值不是有限值。')
    return format(number,fmt)

def preflight_blocks(project, document, blocks, values=None):
    """在保存前核对构建块与预先确定的装配合同。"""
    issues=[]
    def add(message,index=None):issues.append(dict(code='BUILD_BLOCK',document=document,block=index,message=message))
    if document not in DOCS:add('未知交付文档。');return issues
    spec=read(file(project,MANIFEST))['documents'][document]
    values=values if values is not None else facts(project)
    if not isinstance(blocks,list):add('构建块须为列表。');return issues
    actual={'figure':[],'table':[]}
    for i,b in enumerate(blocks,1):
        if not isinstance(b,dict):add('构建块须为对象。',i);continue
        kind=b.get('type')
        if kind not in {'paragraph','heading','figure','table'}:add('未知构建块：'+str(kind),i);continue
        try:
            if kind in {'paragraph','heading'}:inject(b['text'],values)
            else:
                caption=inject(b['caption'],values)
                items=[x for x in spec.get(kind+'s',[]) if norm(x['caption'])==norm(caption)]
                if len(items)!=1:add('图表标题未在合同唯一声明。',i)
                actual[kind].append(caption)
                if kind=='figure':
                    file(project,b['source'])
                    if items and b['source']!=items[0]['source']:add('图源与合同不一致。',i)
                else:
                    rows=b.get('rows',[])
                    if not rows or not isinstance(rows[0],list) or not rows[0]:add('表格须有非空行列。',i)
                    elif any(not isinstance(row,list) or len(row)!=len(rows[0]) for row in rows):add('表格列数不符。',i)
                    else:
                        for row in rows:
                            for cell in row:inject(cell,values)
                    if b.get('note'):inject(b['note'],values)
        except (ValueError,KeyError,TypeError,OSError) as exc:add(str(exc),i)
    for kind in actual:
        expected=[norm(x['caption']) for x in spec.get(kind+'s',[])]
        if sorted(map(norm,actual[kind]))!=sorted(expected):add('文档图表构件数量或编号与合同不符：'+kind)
    for e in spec.get('external_components',[]):
        target=read(file(project,MANIFEST))['documents'].get(e.get('document'))
        if not target or e.get('document')==document or e.get('kind') not in {'figure','table','reference'}:add('外部构件指向无效。')
        else:
            ids=target.get('references',{}).get('ids',[]) if e['kind']=='reference' else [x['id'] for x in target.get(e['kind']+'s',[])]
            if e.get('id') not in ids:add('外部构件不存在。')
    return issues


def build(project, document, blocks):
    """中英共用候选构建器；未知块报错，build_all校验后才提升为正式稿。"""
    from docx import Document
    values=facts(project)
    errors=preflight_blocks(project,document,blocks,values)
    if errors:raise AssemblyError(errors)
    spec=read(file(project,MANIFEST))['documents'][document]
    doc=Document(file(project,spec['reference']))
    for node in list(doc._element.body):
        if node.tag!=W+'sectPr': doc._element.body.remove(node)
    for b in blocks:
        kind=b.get('type')
        if kind=='paragraph': doc.add_paragraph(inject(b['text'],values))
        elif kind=='heading': doc.add_heading(inject(b['text'],values),level=b.get('level',1))
        elif kind=='figure':
            doc.add_picture(str(file(project,b['source'])))
            doc.add_paragraph(inject(b['caption'],values))
        elif kind=='table':
            caption=doc.add_paragraph(inject(b['caption'],values))
            caption.paragraph_format.keep_with_next=True
            table=doc.add_table(rows=0,cols=len(b['rows'][0]))
            for row in b['rows']:
                cells=table.add_row().cells
                if len(row)!=len(cells): raise ValueError('表格列数不符。')
                for cell,value in zip(cells,row): cell.text=inject(value,values)
            from agent.writing.table_styles import apply_three_line
            apply_three_line(table)
            if b.get('note'):doc.add_paragraph(inject(b['note'],values))
        else: raise ValueError('未知构建块：'+str(kind))
    if document not in DOCS: raise ValueError('未知交付文档。')
    # 输出到独立候选，避免失败覆盖现有稿件。
    target=Path(project)/'交付'/('candidate_'+document)
    if target.exists(): raise FileExistsError('候选稿已存在。')
    from agent.delivery.docx_sanitize import deterministic_save
    deterministic_save(doc,target)
    return str(target)


def build_all(project, specification, documents=None):
    value=read(specification)
    selected=set(documents) if documents is not None else DOCS
    if not selected or not selected<=DOCS or set(value)!=selected: raise ValueError('构建清单须覆盖全部DOCX或明确指定的文档子集。')
    errors=[]
    for name in sorted(selected):errors.extend(preflight_blocks(project,name,value[name]))
    if errors:raise AssemblyError(errors)
    candidates={}
    for name,blocks in value.items():
        candidates[name]=Path(build(project,name,blocks)).relative_to(project).as_posix()
    check(project,candidates=candidates,documents=selected)
    for name,relative in candidates.items():
        file(project,relative).replace(Path(project)/'交付'/name)
    return check(project,documents=selected)
