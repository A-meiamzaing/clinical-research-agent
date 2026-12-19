"""页面几何预扫描：仅提供待核位置，不替代逐页目视或科学审阅。"""
from pathlib import Path
import hashlib
import importlib
import json
import re
import io
from contextlib import redirect_stdout

CAPTION = re.compile(r'^(Figure|Fig\.?|Table|图|表)\s*([Ss]?\d+)(?:\b|[.．:：\s])', re.I)


def scan_pdf(source, output=None):
    source=Path(source).resolve()
    result=dict(source=str(source),source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                status='NOT_RUN',pages=[],warnings=[],priority_pages=[],all_pages_require_visual_review=True,
                visual_review_completed=False,scientific_acceptance=False,
                limitations=['坐标规则仅为启发式；无告警不等于无缺陷，所有页面仍须逐页确认。',
                             '跨页表识别依赖PDF表格几何；无规则线或复杂合并表可能无法识别。'])
    try:
        fitz=importlib.import_module('pymupdf')
    except ImportError:
        result['reason']='缺少PyMuPDF；页面机械预扫描NOT_RUN。'
    else:
        previous_tables=[]
        with fitz.open(str(source)) as document:
            for index,page in enumerate(document):
                number=index+1;rect=page.rect;blocks=page.get_text('dict')['blocks'];lines=[];images=[]
                for block in blocks:
                    if block.get('type')==1:
                        images.append(list(block['bbox']));continue
                    for line in block.get('lines',[]):
                        text=''.join(span.get('text','') for span in line.get('spans',[])).strip()
                        if text:lines.append(dict(text=text,bbox=list(line['bbox'])))
                drawings=page.get_drawings();tables=[]
                try:
                    # 上游建议信息不能污染CLI的JSON stdout。
                    with redirect_stdout(io.StringIO()):detected=page.find_tables().tables
                    for table in detected:
                        cells=table.extract()
                        tables.append(dict(bbox=list(table.bbox),first_row=[str(x or '').strip() for x in cells[0]] if cells else []))
                except (AttributeError,ValueError,RuntimeError) as exc:
                    result['warnings'].append(dict(page=number,code='TABLE_DETECTION_NOT_AUDITABLE',bbox=None,
                        reason=type(exc).__name__,severity='REVIEW_REQUIRED'))
                def warn(code,bbox,reason):
                    result['warnings'].append(dict(page=number,code=code,bbox=bbox,reason=reason,severity='REVIEW_REQUIRED'))
                substantive=[x for x in lines if not re.fullmatch(r'(?:Page\s*)?\d+(?:\s*(?:of|/)\s*\d+)?',x['text'],re.I)]
                if not substantive and not images and not drawings:warn('POSSIBLE_BLANK_PAGE',None,'仅页码或无可提取内容。')
                if images and not substantive:warn('IMAGE_ONLY_PAGE',None,'图像页不能通过文本规则确认内容。')
                captions=[x for x in lines if CAPTION.match(x['text'])]
                figure_captions=[x for x in captions if CAPTION.match(x['text']).group(1).lower() not in {'table','表'}]
                figure_geometry=bool(images) or len(drawings)>3
                for caption in captions:
                    kind=CAPTION.match(caption['text']).group(1).lower()
                    if caption['bbox'][1]>rect.height*.8 and not any(x['bbox'][1]>caption['bbox'][3]+2 for x in substantive):
                        if kind in {'table','表'} or not figure_geometry:
                            warn('POSSIBLE_ORPHAN_CAPTION',caption['bbox'],'页底图/表题后无正文构件，检查是否与对应图表跨页。')
                if figure_captions and not figure_geometry:
                    for caption in figure_captions:warn('FIGURE_CAPTION_WITHOUT_SAME_PAGE_FIGURE',caption['bbox'],'未检出同页图像或足够矢量图形；可能跨页或为正文引用，请目视核实。')
                large_images=[b for b in images if (b[2]-b[0])*(b[3]-b[1])>rect.width*rect.height*.08]
                if large_images and not figure_captions:warn('LARGE_IMAGE_WITHOUT_SAME_PAGE_CAPTION',large_images[0],'大图未检出同页图题，检查图注位置。')
                for current in tables:
                    if current['bbox'][1]<rect.height*.3:
                        for prior in previous_tables:
                            aligned=abs(current['bbox'][0]-prior['bbox'][0])<18 and abs(current['bbox'][2]-prior['bbox'][2])<18
                            if aligned and prior['near_bottom'] and len(current['first_row'])==len(prior['first_row']) and current['first_row']!=prior['first_row']:
                                warn('POSSIBLE_CONTINUED_TABLE_MISSING_HEADER',current['bbox'],f'与第{number-1}页底表格列数/横向位置相近，但首行不一致，核实续表重复表头。')
                result['pages'].append(dict(page=number,width=rect.width,height=rect.height,text_lines=lines,images=images,
                    vector_bounds=[list(d['rect']) for d in drawings],tables=tables))
                previous_tables=[dict(t,near_bottom=t['bbox'][3]>rect.height*.72) for t in tables]
        result['status']='SCANNED_REQUIRES_VISUAL_REVIEW'
        result['priority_pages']=sorted({w['page'] for w in result['warnings']})
        result['all_pages']=list(range(1,len(result['pages'])+1))
        result['review_order']=result['priority_pages']+[p for p in result['all_pages'] if p not in result['priority_pages']]
    if output is not None:
        output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result
