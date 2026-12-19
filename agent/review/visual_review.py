"""生成独立只读视觉任务；渲染串行，任务可并行审读，不自动签署PASS。"""
from pathlib import Path
import hashlib
import json
import shutil
from agent.visualization.render import render_docx

DOCUMENTS=('manuscript.docx','中文稿.docx','supplementary_material.docx','cover_letter.docx','拟投期刊推荐.docx')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def prepare_review_batch(project,output,renderer=render_docx):
    project=Path(project).resolve();output=Path(output).resolve()
    if output.exists() or not output.is_relative_to(project/'内部运行'):
        raise ValueError('视觉任务须写入项目内部运行下全新目录。')
    sources=[]
    for name in DOCUMENTS:
        p=(project/'交付'/name).resolve()
        if not p.is_relative_to(project/'交付') or not p.is_file():raise ValueError('视觉任务文档缺失或越界：'+name)
        sources.append(p)
    output.mkdir(parents=True)
    tasks=[]
    for i,p in enumerate(sources):
        original_hash=sha(p)
        snapshot=output/'sources'/p.name;snapshot.parent.mkdir(exist_ok=True);shutil.copy2(p,snapshot)
        if sha(snapshot)!=original_hash:raise ValueError('源快照复制不一致。')
        render=renderer(snapshot,output/f'{i+1:02d}')
        if sha(p)!=original_hash:raise ValueError('渲染期间源文档变化，任务未冻结：'+p.name)
        images=[]
        for image in render.get('page_images',[]):
            image=Path(image).resolve()
            if not image.is_relative_to(output) or not image.is_file():raise ValueError('渲染页图缺失或越界。')
            images.append(dict(path=str(image),sha256=sha(image)))
        if not images or len(images)!=render.get('pages'):raise ValueError('渲染页数与页图数量不一致。')
        pdf=Path(render['pdf']).resolve()
        if not pdf.is_relative_to(output) or not pdf.is_file():raise ValueError('PDF缺失或越界。')
        scan=render.get('preflight',{})
        task=dict(task_id=f'visual_{i+1}',document=p.name,source=str(snapshot),current_source=str(p),source_sha256=original_hash,
            role='orchestrator' if i==0 else 'independent_review',phase='delivery',review_kind='visual_subtask',readonly=True,
            status='PREPARED_NOT_DISPATCHED',pdf=str(pdf),pdf_sha256=sha(pdf),page_images=images,
            priority_pages=scan.get('priority_pages',[]),all_pages=list(range(1,len(images)+1)),
            instructions='本任务属于同一次delivery集中审阅的文档子任务，不新增审阅轮次。主控只审manuscript，其余四份由主控按可用并发槽调度独立子代理并行只读。先深读机械告警页，再逐页确认全部页；核表头、分页、图表与图注邻接、文字遮挡及空页。无告警不等于PASS。回包须含task_id/source_sha256/pdf_sha256/reviewed_pages/findings/status。不修改快照、不自判科学PASS。',
            visual_review_completed=False,scientific_acceptance=False)
        path=output/(task['task_id']+'.json');path.write_text(json.dumps(task,ensure_ascii=False,indent=2),encoding='utf-8');tasks.append(dict(task_file=str(path),document=p.name,role=task['role']))
    batch=dict(status='PREPARED_NOT_DISPATCHED',manuscript_owner='orchestrator',parallel_review_tasks=tasks[1:],main_task=tasks[0],
        rendering='SERIAL_TO_AVOID_WORD_COM_CONTENTION',agents_dispatched=False,visual_review_completed=False,scientific_acceptance=False)
    (output/'batch.json').write_text(json.dumps(batch,ensure_ascii=False,indent=2),encoding='utf-8')
    return batch


def merge_review_results(batch_dir,results,output=None):
    """核查真实回包覆盖和当前源版本，只给同一次交付审阅的合并候选。"""
    folder=Path(batch_dir).resolve();batch=json.loads((folder/'batch.json').read_text(encoding='utf-8'))
    entries=[batch['main_task']]+batch['parallel_review_tasks']
    tasks={}
    for entry in entries:
        path=Path(entry['task_file']).resolve()
        if not path.is_relative_to(folder):raise ValueError('视觉任务路径越界。')
        task=json.loads(path.read_text(encoding='utf-8'));tasks[task['task_id']]=task
    if not isinstance(results,list) or len(results)!=len(tasks) or len({r.get('task_id') for r in results})!=len(tasks):raise ValueError('视觉回包缺失、重复或数量不符。')
    findings=[]
    for r in results:
        if r.get('task_id') not in tasks:raise ValueError('回包含未知任务。')
        t=tasks[r['task_id']]
        for key,path_key in [('source_sha256','source'),('pdf_sha256','pdf')]:
            if r.get(key)!=t[key] or sha(t[path_key])!=t[key]:raise ValueError('视觉回包或快照版本改变：'+t['document'])
        if sha(t['current_source'])!=t['source_sha256']:raise ValueError('当前DOCX已改变，旧视觉回包失效：'+t['document'])
        for im in t['page_images']:
            if sha(im['path'])!=im['sha256']:raise ValueError('受审页图已改变。')
        pages=r.get('reviewed_pages')
        if not isinstance(pages,list) or any(type(p) is not int for p in pages) or sorted(pages)!=t['all_pages']:raise ValueError('视觉回包未覆盖每一页或页码重复：'+t['document'])
        if r.get('status') not in {'REVIEWED','REVIEWED_ACCEPTABLE','REVISE'} or not isinstance(r.get('findings'),list):raise ValueError('视觉回包须明确实际审读状态与问题。')
        for finding in r['findings']:
            if not isinstance(finding,dict) or type(finding.get('page')) is not int or finding.get('page') not in t['all_pages']:raise ValueError('视觉问题须定位有效页码。')
            findings.append(dict(finding,document=t['document']))
    merged=dict(status='VISUAL_RESULTS_MERGED_CANDIDATE',documents=len(tasks),findings=findings,
        document_results=[dict(r,document=tasks[r['task_id']]['document'],pdf=tasks[r['task_id']]['pdf'],
                               docx_sha256=tasks[r['task_id']]['source_sha256']) for r in results],
        page_coverage_reported=True,reported_results_verified_against_sources=True,
        scientific_acceptance=False,delivery_review_completed=False,
        note='只核回包来源/逐页覆盖，无法由程序证明实际目视；由主控并入原delivery集中审阅一次判断。')
    if output is not None:
        p=Path(output).resolve()
        if p.exists() or not p.is_relative_to(folder):raise ValueError('合并候选须写入批次下不存在的新文件。')
        p.write_text(json.dumps(merged,ensure_ascii=False,indent=2),encoding='utf-8')
    return merged
