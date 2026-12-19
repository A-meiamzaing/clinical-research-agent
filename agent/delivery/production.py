"""生产阶段准入；结构与指纹检查不替代独立科研判断。"""
from pathlib import Path
import hashlib


def writing_manifest(project):
    project = Path(project).resolve()
    from agent.core.lite import enabled, writing_manifest as lite_manifest
    system_root = Path(__file__).resolve().parents[2]
    if enabled(system_root):
        return lite_manifest(system_root, project)
    from agent.research.topic_gate import check_topic
    from agent.review.methodology_review import check_review
    from agent.analysis.result_ledger import check_result_ledger
    from agent.review.result_value import check_result_value
    from agent.review.r_review_gate import check_code_review
    from agent.research.research_design import check_design
    check_topic(project)
    check_design(project)
    check_result_ledger(project)
    check_review(project, 'results')
    check_result_value(project, phase='evidence')
    root = Path(__file__).resolve().parents[2]
    check_code_review(root, project, phase='post')
    files = []
    for folder in ('方案', '结果', '代码', '文献'):
        files.extend(p for p in (project / folder).rglob('*') if p.is_file()
                     and p.suffix.lower() in {'.json', '.csv', '.r', '.md', '.txt', '.xml'})
    for name in ('选题论证审查.json', '独立研究设计审查.json',
                 '独立方法学结果阶段审查.json', '独立结果价值审查_证据.json',
                 'R代码前审.json', 'R代码后审.json', 'R复现运行凭据.json',
                 '首次分析执行记录.json', '结果主张独立审查.json'):
        path = project / '复核' / name
        if path.is_file():
            files.append(path)
    for path in files:
        if not path.resolve().is_relative_to(project):
            raise ValueError('写作输入越出项目。')
    return {p.relative_to(project).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(files)}



def check_writing(project):
    manifest = writing_manifest(project)
    return dict(status='WRITING_INPUTS_VERIFIED', input_sha256=manifest,
                scientific_acceptance=False,
                note='当前独立审签和真实聚合结果版本核查通过；仍需完成写作和最终验收。')


def authorize_model_task(root, task):
    """审核合成材料可用于验证；真实写作与最终图任务必须指定已有项目。"""
    from agent.core.paths import project_path
    from agent.core.lite import enabled
    if enabled(root):
        if task.get('role') not in {'orchestrator', 'executor', 'independent_review'}:
            raise ValueError('轻量版仅主控、执行、独立审阅三个角色。')
        if task.get('role') == 'executor' and task.get('phase') not in {'code', 'analysis', 'writing', 'figure_final'}:
            raise ValueError('执行任务须明确phase：code/analysis/writing/figure_final。')
        if task.get('phase') in {'topic_discovery', 'topic_comparison'} and not task.get('topic_context'):
            raise ValueError('选题任务必须由topic-context生成显式隔离材料包。')
        if task.get('role') == 'executor' and task.get('phase') in {'code', 'analysis'} and task.get('project_id'):
            from agent.research.topic_context import check as check_topic_context
            check_topic_context(project_path(Path(root), task['project_id']), root)
    production = (task.get('role') == 'executor' and task.get('phase') in {'writing', 'figure_final'}) or task.get('role') == 'manuscript_writing' or (
        task.get('role') == 'figure_tables' and task.get('phase') != 'pre')
    if not production:
        return
    inputs = task.get('inputs', {})
    if task.get('evidence_level') == 'SYNTHETIC_SYSTEM_TEST_ONLY' and inputs and all(
            isinstance(v, str) and v.startswith('SYNTHETIC:') for v in inputs.values()):
        return
    import json
    config = json.loads((Path(root) / '配置/项目配置.json').read_text(encoding='utf-8-sig'))
    if config.get('active_work_mode') != 'research' or config.get('scientific_execution_enabled') is not True:
        raise ValueError('当前仅优化系统，不能调用真实研究写作或最终绘图。')
    if not task.get('project_id'):
        raise ValueError('真实写作/最终绘图须有project_id和结果审查准入，不能先写完整稿。')
    project = project_path(Path(root), task['project_id']).resolve()
    approved = check_writing(project)['input_sha256']
    if task.get('production_input_sha256') != approved:
        raise ValueError('写作准入版本已改变或未绑定，须重新核查。')
    bindings = task.get('input_files')
    if not isinstance(bindings, dict) or set(bindings) != set(inputs):
        raise ValueError('实际模型输入必须逐项绑定已准入文件。')
    from agent.writing.writing_matrix import enabled as matrix_enabled, BUNDLE
    writing = task.get('role') == 'manuscript_writing' or (
        task.get('role') == 'executor' and task.get('phase') == 'writing')
    if writing and matrix_enabled(project):
        if len(bindings) != 1 or any(not isinstance(b, dict) or b.get('path') != BUNDLE
                                     for b in bindings.values()):
            raise ValueError('矩阵写作仅接收已绑定的写作证据包；全文、核验日志和原文架构留在审阅侧。')
    for name, binding in bindings.items():
        if not isinstance(binding, dict):
            raise ValueError('输入绑定须含path和data_level。')
        relative = binding.get('path', '')
        path = (project / relative).resolve()
        level = binding.get('data_level')
        if (relative not in approved or not path.is_relative_to(project)
                or Path(relative).parts[0] not in {'方案', '结果', '文献'}
                or path.suffix.lower() not in {'.json', '.csv', '.md', '.txt', '.xml'}
                or Path(relative).name.startswith('R输入')
                or level not in {'PUBLIC', 'AGGREGATE'}):
            raise ValueError('模型仅接受显式批准的公开/聚合材料，不发送私有输入映射。')
        if inputs[name] != level + ': ' + path.read_text(encoding='utf-8-sig'):
            raise ValueError('实际模型输入与已准入源文件不同。')
        if hashlib.sha256(path.read_bytes()).hexdigest() != approved[relative]:
            raise ValueError('核查期间写作材料改变。')
