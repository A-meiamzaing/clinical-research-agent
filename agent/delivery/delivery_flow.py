"""Manuscript-first assembly, then journal binding and companion documents."""
from pathlib import Path
from datetime import datetime,timezone
from agent.core.lite import read,write,sha,file
from agent.core.hash_diff import mismatch
FREEZE='内部运行/交付流程/英文稿冻结.json'
COMPANIONS={'中文稿.docx','supplementary_material.docx','cover_letter.docx','拟投期刊推荐.docx'}

def enabled(project):
    version=read(file(project,'方案/研究简表.json')).get('delivery_flow_version',0)
    if type(version) is not int or version not in {0,1}:raise ValueError('交付流程版本须为0或1。')
    return version==1

def binding(project):
    return {r:sha(file(project,r)) for r in ('交付/manuscript.docx','结果/主要结果汇总.csv','方案/研究简表.json')}

def freeze(project,specification):
    """Author's completed content/visual self-check, not another independent review."""
    project=Path(project).resolve();value=read(specification)
    if value.get('content_ready') is not True or value.get('visual_ready') is not True or not all(isinstance(value.get(k),str) and value[k].strip() for k in ['context_id','notes']):
        raise ValueError('冻结须作者确认英文内容与目视修订完成，并记录上下文和实际检查说明；不新增独立审签。')
    from agent.delivery.delivery_assembly import check
    check(project,documents=['manuscript.docx'])
    result=dict(status='MANUSCRIPT_FROZEN',input_sha256=binding(project),self_check=value,
                frozen_at=datetime.now(timezone.utc).isoformat(),scientific_acceptance=False)
    write(project/FREEZE,result);return result

def require_frozen(project):
    project=Path(project).resolve()
    if not enabled(project):return {'status':'LEGACY_POLICY'}
    value=read(file(project,FREEZE));current=binding(project)
    if value.get('input_sha256')!=current:raise mismatch('英文稿或研究内容变化，须先完成修改再冻结。',value.get('input_sha256'),current)
    return value

def build_manuscript(project,packet):
    from agent.delivery.delivery_assembly import build_all
    return build_all(Path(project),packet,documents=['manuscript.docx'])

def build_companions(root,project,packet):
    project=Path(project).resolve();require_frozen(project)
    from agent.writing.journal_focus import check
    fit=check(root,project)
    if enabled(project) and fit.get('status')!='JOURNAL_FIT_BOUND':raise ValueError('先完成冻结英文稿的期刊推荐及适配绑定，再构建四份文档。')
    from agent.delivery.delivery_assembly import build_all
    return build_all(project,packet,documents=sorted(COMPANIONS))
