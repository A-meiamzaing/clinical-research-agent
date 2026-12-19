"""轻量流程：先执行，再结果审阅，最后一次交付审阅。"""
from pathlib import Path
from datetime import datetime, timezone
import csv
import hashlib
import json
import math
import re
import shutil


def enabled(root):
    config = Path(root) / '配置/项目配置.json'
    return config.is_file() and read(config).get('workflow_profile') == 'lite'


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)


def record_progress(root, project, phase, status, **details):
    path = Path(root) / '状态/轻量运行状态.json'
    value = read(path) if path.is_file() else {}
    value[str(Path(project).resolve())] = dict(phase=phase, status=status,
        updated_at=datetime.now(timezone.utc).isoformat(), **details)
    write(path, value)


def file(project, relative):
    project = Path(project).resolve()
    path = (project / relative).resolve()
    if not path.is_relative_to(project) or not path.is_file():
        raise ValueError('项目文件缺失或越界：' + relative)
    return path


def scientific_sha(path):
    """仅显式标记的最终绘图区可独立变化；审阅者核实区内没有分析。"""
    plan_path = Path(path).parent.parent / '方案/R执行计划.json'
    if plan_path.is_file():
        from agent.analysis.r_execution import split_blocks
        blocks = split_blocks(path)
        plan = read(plan_path)
        scientific = {item['id']: blocks[item['id']] for item in plan['blocks'] if item['kind'] != 'plot'}
        return hashlib.sha256(json.dumps(scientific, sort_keys=True).encode()).hexdigest()
    text = Path(path).read_text(encoding='utf-8-sig')
    start, end = '# 绘图开始', '# 绘图结束'
    if start not in text and end not in text:
        return sha(path)
    if text.count(start) != 1 or text.count(end) != 1 or text.index(start) >= text.index(end):
        raise ValueError('绘图区标记须唯一且成对。')
    plotting = text[text.index(start) + len(start):text.index(end)]
    if re.search(r'\b(?:coxph|glm|lm|crr|finegray|cuminc|survfit)\s*\(', plotting):
        raise ValueError('模型计算不能藏进绘图区以复用旧结果审阅。')
    core = text[:text.index(start)] + text[text.index(end) + len(end):]
    return hashlib.sha256(core.encode('utf-8')).hexdigest()


def manifest(project, phase='results', root=None):
    project = Path(project).resolve()
    if phase not in {'results', 'delivery'}:
        raise ValueError('轻量版仅结果后和交付前两次审阅。')
    files = [file(project, '方案/研究简表.json')]
    script = file(project, '代码/analysis.R')
    result = {'代码/analysis.R#analysis': scientific_sha(script)}
    if (project / '方案/R执行计划.json').is_file():
        from agent.analysis.r_execution import check_result
        if root is None:
            raise ValueError('分块结果审阅须显式提供系统根，核对原始输入和R环境。')
        check_result(project, read(Path(root) / '配置/项目配置.json'))
        files += [file(project, '方案/R输入合同.json'), file(project, '复核/R科学执行凭据.json')]
        if phase == 'delivery':
            files += [file(project, '方案/R执行计划.json'), file(project, '复核/R分块执行结果.json')]
    for name in ('方案/R代码改写映射.json', '方案/R输入版本.json'):
        if (project / name).is_file():
            files.append(file(project, name))
    files.extend(file(project, p.relative_to(project).as_posix())
                 for p in sorted((project / '结果').glob('*.csv')))
    if not any(p.suffix == '.csv' for p in files):
        raise ValueError('尚无真实聚合结果，不能开始结果审阅。')
    if phase == 'delivery':
        from agent.delivery.delivery_assembly import check as check_assembly
        result.update(check_assembly(project)['sources'])
        from agent.writing.evidence_layout import enabled as layout_enabled, check as check_layout, LAYOUT
        if layout_enabled(project):
            layout_binding = check_layout(project, delivery=True)
            files.append(file(project, LAYOUT))
        files += [script, file(project, '复核/集中审阅_results.json')]
        files.extend(file(project, p.relative_to(project).as_posix())
                     for p in sorted((project / '交付').rglob('*')) if p.is_file())
        verification = ('复核/R分块执行结果.json' if reproduction_policy(project) == 2
                        else '复核/干净复跑.json')
        for name in ('复核/最终图表检查.json', verification):
            files.append(file(project, name))
    result.update({p.relative_to(project).as_posix(): sha(p) for p in files})
    from agent.research.topic_context import policy as topic_enabled, check as check_topic_context
    if topic_enabled(project):
        if root is None:
            raise ValueError('选题过程检查须提供系统根。')
        result.update(check_topic_context(project, root)['sources'])
    from agent.review.evidence_sufficiency import enabled as quality_enabled, check as check_sufficiency
    if quality_enabled(project):
        result.update(check_sufficiency(project)['sources'])
        if phase == 'delivery':
            from agent.review.evidence_sufficiency import check_writing as check_quality_writing
            check_quality_writing(project, layout_binding)
    from agent.research.scientific_reasoning import check as check_reasoning
    result.update(check_reasoning(project, results=True)['sources'])
    if phase=='delivery':
        from agent.writing.writing_matrix import check as check_matrix
        result.update(check_matrix(project)['sources'])
        from agent.writing.journal_focus import check as check_journal_fit
        result.update(check_journal_fit(root or Path(__file__).resolve().parents[2],project)['sources'])
    from agent.delivery.revisions import review_binding
    result.update(review_binding(project, phase))
    return result


def result_checks(project):
    """核对命名的聚合结果字段，不评价效应大小是否值得成稿。"""
    path = file(project, '结果/主要结果汇总.csv')
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        columns, rows = reader.fieldnames or [], list(reader)
    if not rows or 'eid' in columns or len(columns) != len(set(columns)) or any(None in r or any(v is None for v in r.values()) for r in rows):
        raise ValueError('主结果为空或字段错位。')
    if not {'model', 'term', 'n', 'events', 'lower', 'upper', 'p'}.issubset(columns):
        raise ValueError('主结果缺少明确的模型、效应、区间和人数字段。')
    value_column = 'estimate' if 'estimate' in columns else 'hr'
    if value_column not in columns:
        raise ValueError('主结果须有estimate或hr字段。')
    for line, row in enumerate(rows, 2):
        try:
            n, events, estimate, lower, upper, p = [float(row[k]) for k in
                ('n', 'events', value_column, 'lower', 'upper', 'p')]
        except (TypeError, ValueError):
            raise ValueError(f'主结果第{line}行存在不可核对数值。') from None
        if (not all(math.isfinite(v) for v in (n, events, estimate, lower, upper, p))
                or not row['model'].strip() or not row['term'].strip()
                or n <= 0 or not 0 <= events <= n or not n.is_integer() or not events.is_integer()
                or not lower <= estimate <= upper or not 0 <= p <= 1):
            raise ValueError(f'主结果第{line}行人数、区间或P值错误。')
        measure = row.get('measure', 'HR' if value_column == 'hr' else '').upper()
        if not measure:
            raise ValueError('estimate列须同时明确measure。')
        if measure in {'HR', 'SHR', 'OR', 'RR'} and lower <= 0:
            raise ValueError('比值效应及区间须为正数。')
    return {'status': 'NUMERIC_CHECKED', 'rows': len(rows),
            'effect_size_threshold': None, 'significance_required': False}


DIMENSIONS = {'results': ('data_and_methods', 'code_and_reproduction_plan', 'claims_and_value'),
              'delivery': ('numbers_and_references', 'language_and_content', 'figures_and_documents')}


def dimensions(project,phase):
    if read(Path(project)/'方案/研究简表.json').get('manuscript_review_version',0)==1:
        return (('key_definitions_and_results','contribution_and_meaning','evidence_story') if phase=='results'
                else ('numbers_and_references','structure_content_and_journal_fit','figures_and_documents'))
    return DIMENSIONS[phase]


def prepare_review(root, project, phase):
    project = Path(project).resolve()
    from agent.delivery.revisions import review_id
    revision_id = review_id(project, phase)
    from agent.review.review_discussion import enabled as discussion_enabled, prepare as prepare_response
    prior = project / f'复核/集中审阅_{phase}.json'
    if (discussion_enabled(project) and prior.is_file() and read(prior).get('findings')
            and read(prior).get('revision_id', '') == revision_id):
        prepare_response(project, phase)
    inputs = manifest(project, phase, root=root)
    result_checks(project)
    digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    out = project / '内部运行/集中审阅' / phase / digest
    packet = out / '任务.json'
    if packet.is_file():
        cached = read(packet)
        if cached.get('input_sha256') != inputs:
            from agent.core.hash_diff import mismatch
            raise mismatch('既有集中审阅包版本不一致。',cached.get('input_sha256'),inputs)
        for name, expected in cached.get('snapshot_sha256', {}).items():
            if sha(file(out / 'snapshot', name)) != expected:
                raise ValueError('受审快照被改写，不能复用。')
        from agent.review.review_discussion import recheck_packet
        return {'status': 'PENDING', 'packet': str(packet),
                'decision': str(project / f'复核/集中审阅_{phase}.json'), 'reused': True,
                **recheck_packet(project, phase, inputs, packet)}
    out.mkdir(parents=True, exist_ok=True)
    # 实际只读副本，不让审查者追逐作者正在修改的文件。
    for name in inputs:
        relative = name.split('#')[0]
        target = out / 'snapshot' / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file(project, relative), target)
    brief = read(file(project, '方案/研究简表.json'))
    value = {'role': 'independent_review', 'phase': phase, 'verdict': 'PENDING',
             'revision_id': revision_id,
             'producer_context_ids': brief.get('producer_context_ids', []),
             'input_sha256': inputs, 'checks': {k: {'status': 'PENDING', 'evidence': []}
                                               for k in dimensions(project,phase)},
             'blocking_findings': [], 'recommendation': 'HOLD',
             'instructions': '一次汇总实质问题。小效应、不显著、未达统一风险差不是自动拒绝理由。'
                             '区分科研错误与版面小问题，修订后只核对受影响项；结果审查核实绘图区没有计算模型或改数据。'
                             '独立读取只读snapshot，保留真实上下文trace；不能自审或伪造执行。'}
    if discussion_enabled(project):
        from agent.review.review_discussion import instructions, paths as discussion_paths
        value.update(findings=[], discussion_review={})
        value['instructions'] += instructions()
        from agent.review.review_focus import enabled as focus_enabled,instructions as focus_instructions
        if focus_enabled(project):
            value.update(review_focus=dict(main_judgment='',remaining_material_risk='',decision_reason=''),advisory_notes=[])
            value['instructions'] += focus_instructions()
        original, response = discussion_paths(project, phase)
        if original.is_file():
            # 回应另行版本绑定，不纳入科学清单，避免回复本身使结果失效。
            value['discussion_inputs'] = {
                'initial_review': original.relative_to(project).as_posix(),
                'response': response.relative_to(project).as_posix()}
    from agent.review.evidence_sufficiency import enabled as quality_enabled, REVIEW_ITEMS as QUALITY_ITEMS
    from agent.research.scientific_reasoning import enabled as reasoning_enabled, REVIEW_ITEMS as SCIENCE_ITEMS
    if reasoning_enabled(project):
        value['scientific_reasoning_review'] = {key: {'status': 'PENDING', 'evidence': []} for key in SCIENCE_ITEMS[phase]}
        value['instructions'] += ('独立判断贡献是否具体、扩展是否必要，机制是否有原始证据和可区分解释；'
                                  '同时核相对/绝对/人群意义，不能靠PAF放大小效应。交付须读实际讨论，'
                                  '区分文献机制、本地关联和假说；在scientific_reasoning_review记录定位证据。')
    if phase == 'results' and quality_enabled(project):
        value['instructions'] += ('核对方案/同行对照.json中的全文锚点、相同差异与采用理由。'
            '按研究主张判断证据充分性，不按模型数、图数、字数、P值或统一效应阈值打分。'
            '关键缺口须明确最少补充、实际字段、可区分解释、预算和停止条件；'
            '数据无法回答则说明或收窄主张，不反复加分析。'
            'research_quality_review中peer_comparison/evidence_sufficiency逐项定位真实证据，'
            '后者decision为SUFFICIENT/TARGETED_ADDITION/UNSUPPORTED；未足够不能WRITE。')
        value['research_quality_review'] = {key: {'status': 'PENDING', 'evidence': []} for key in QUALITY_ITEMS}
        value['research_quality_review']['evidence_sufficiency']['decision'] = 'PENDING'
    from agent.writing.evidence_layout import enabled as layout_enabled, review_instructions, review_items
    if phase == 'delivery' and layout_enabled(project):
        value['instructions'] += review_instructions(project)
        from agent.writing.writing_matrix import enabled as matrix_enabled
        if matrix_enabled(project):
            value['instructions'] += ('对照方案/写作证据矩阵.json及写作证据包，沿结果和文献ID回源核对正文主张；'
                '检查机制逐环证据、竞争解释和输入缺口是否被误写。错误修复与论证改善分别记录，'
                '未核或不适用项不当作者错误；不因来源绑定通过而判科学PASS。')
        value['writing_review'] = {key: {'status': 'PENDING', 'evidence': []} for key in review_items(project)}
    value['snapshot_sha256'] = {p.relative_to(out / 'snapshot').as_posix(): sha(p)
                               for p in (out / 'snapshot').rglob('*') if p.is_file()}
    old_packets = sorted((project / '内部运行/集中审阅' / phase).glob('*/任务.json'),
                         key=lambda p: p.stat().st_mtime)
    if old_packets:
        previous = read(old_packets[-1]).get('input_sha256', {})
        value['changed_inputs'] = sorted(k for k in set(previous) | set(inputs)
                                         if previous.get(k) != inputs.get(k))
        value['instructions'] += '本次为定向复核，优先核对changed_inputs及其影响；不重启所有分项审查。'
    write(packet, value)
    decision = project / f'复核/集中审阅_{phase}.json'
    if not decision.exists() or read(decision).get('revision_id', '') != revision_id:
        write(decision, value)
    record_progress(root, project, phase, 'AWAITING_INDEPENDENT_REVIEW', packet=str(packet))
    from agent.review.review_discussion import recheck_packet
    return {'status': 'PENDING', 'packet': str(packet), 'decision': str(decision), 'reused': False,
            **recheck_packet(project, phase, inputs, packet)}


def check_review(root, project, phase):
    expected = manifest(project, phase, root=root)
    value = read(file(project, f'复核/集中审阅_{phase}.json'))
    brief = read(file(project, '方案/研究简表.json'))
    authors = brief.get('producer_context_ids', [])
    if (not authors or value.get('producer_context_ids') != authors
            or not value.get('context_id') or value['context_id'] in authors
            or not value.get('reviewer') or not value.get('harness_trace')
            or value.get('phase') != phase or value.get('role') != 'independent_review'):
        raise ValueError('集中审阅缺少独立上下文、作者来源或实际审阅证据。')
    try:
        stamp = datetime.fromisoformat(value.get('reviewed_at', ''))
    except (TypeError, ValueError):
        raise ValueError('缺少有效审阅时间。') from None
    if stamp.tzinfo is None or stamp > datetime.now(timezone.utc):
        raise ValueError('审阅时间必须是真实已发生的带时区时间。')
    if value.get('input_sha256') != expected:
        from agent.core.hash_diff import mismatch
        raise mismatch('受影响输入改变，须针对改动更新集中审阅。',value.get('input_sha256'),expected)
    if value.get('verdict') != 'PASS' or value.get('blocking_findings') != []:
        raise ValueError('集中审阅仍有实质问题或尚未完成。')
    from agent.review.review_discussion import check_final
    check_final(project, phase, value, expected)
    from agent.research.scientific_reasoning import check_review as check_reasoning_review
    check_reasoning_review(project, phase, value, expected)
    for key in dimensions(project,phase):
        check = value.get('checks', {}).get(key, {})
        evidence = check.get('evidence')
        from agent.review.review_focus import accepted
        if not accepted(check) or not isinstance(evidence, list) or not evidence:
            raise ValueError('集中审阅缺少实际核查：' + key)
        for item in evidence:
            if item.get('source') not in expected or any(not str(item.get(k, '')).strip()
                                                       for k in ('location', 'observation')):
                raise ValueError('审阅证据须能定位到本次输入。')
    if phase == 'results':
        result_checks(project)
        if brief.get('manuscript_review_version',0)!=1:
            from agent.review.r_review_gate import _static
            _, code_authors = _static(Path(root), Path(project))
            if set(code_authors) != set(authors):
                raise ValueError('代码作者与集中审阅声明不一致。')
        else:
            mapping=Path(project)/'方案/R代码改写映射.json'
            if mapping.is_file() and set(read(mapping).get('producer_context_ids',[]))!=set(authors):
                raise ValueError('代码作者与集中审阅声明不一致。')
        if value.get('recommendation') not in {'WRITE', 'STOP'}:
            raise ValueError('结果审阅须明确建议WRITE或STOP，并说明理由。')
        from agent.review.evidence_sufficiency import enabled as quality_enabled, check as check_sufficiency, check_review as check_quality
        if quality_enabled(project):
            check_quality(value, check_sufficiency(project), expected)
    if phase == 'delivery':
        from agent.writing.journal_focus import check_review as check_journal_review
        check_journal_review(project,value)
        from agent.writing.evidence_layout import enabled as layout_enabled, check_review as check_writing
        if layout_enabled(project):
            check_writing(value, project=project)
            for item in value['writing_review'].values():
                if any(e['source'] not in expected for e in item['evidence']):
                    raise ValueError('写作复核证据须定位本次受审输入。')
    return {'status': 'REVIEW_RECORDED', 'phase': phase,
            'recommendation': value.get('recommendation'), 'scientific_acceptance': False}


def writing_manifest(root, project):
    review = check_review(root, project, 'results')
    if review['recommendation'] != 'WRITE':
        raise ValueError('当前决定停止，不生成整套文稿。')
    project = Path(project).resolve()
    from agent.writing.evidence_layout import check as check_layout
    layout = check_layout(project)
    from agent.writing.writing_matrix import check as check_matrix
    matrix = check_matrix(project)
    from agent.review.evidence_sufficiency import enabled as quality_enabled, check_writing as check_quality_writing
    if quality_enabled(project):
        check_quality_writing(project, layout)
    # 仅允许显式公开/聚合材料进入模型输入，不附内部数据或私有路径映射。
    result = {}
    for folder in ('方案', '结果', '文献'):
        for path in sorted((project / folder).glob('*')):
            if path.is_file() and path.suffix.lower() in {'.json', '.csv', '.md', '.txt', '.xml'}:
                if path.name.startswith('R输入'):
                    continue
                relative = path.relative_to(project).as_posix()
                result[relative] = sha(file(project, relative))
    # 校验来源与模型外发清单分开：全文/同行来源进入内部审阅，不自动获得外发授权。
    result.update(matrix['sources'])
    return result


def prepare_execution(root, project):
    """机器记录运行版本，没有人工前审依赖，不读取个体内容。"""
    project = Path(project).resolve()
    brief = read(file(project, '方案/研究简表.json'))
    for key in ('title', 'exposure', 'outcome', 'time_zero', 'eligibility', 'main_model'):
        if not isinstance(brief.get(key), str) or not brief[key].strip():
            raise ValueError('先在代码/简表明确本次问题：' + key)
    if not brief.get('producer_context_ids'):
        raise ValueError('简表须记录执行者上下文，供结果后独立审阅。')
    from agent.research.topic_context import check as check_topic_context
    topic = check_topic_context(project, root)
    script = file(project, '代码/analysis.R')
    frozen = {'方案/研究简表.json': sha(project / '方案/研究简表.json')}
    frozen.update(topic['sources'])
    from agent.research.scientific_reasoning import check as check_reasoning
    frozen.update(check_reasoning(project)['sources'])
    if brief.get('execution_policy_version', 1) >= 2 or (project / '方案/R执行计划.json').is_file():
        from agent.analysis.r_execution import load_plan
        from agent.analysis.r_preflight import validate_project
        config = read(Path(root) / '配置/项目配置.json')
        plan, codes = load_plan(project, config)
        validation = validate_project(project, plan, codes)
        from agent.research.definition_source import validate_project_definition
        validation['sources'].update(validate_project_definition(project, codes)['sources'])
        frozen.update(validation['sources'])
        frozen['方案/R执行计划.json'] = sha(project / '方案/R执行计划.json')
        for block in plan['blocks']:
            if block.get('preflight'):
                frozen[block['preflight']] = sha(file(project, block['preflight']))
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')
    run_dir = project / '内部运行/执行' / stamp
    run_dir.mkdir(parents=True)
    shutil.copy2(script, run_dir / 'analysis.R')
    shutil.copy2(project / '方案/研究简表.json', run_dir / '研究简表.json')
    for relative in frozen:
        if relative == '方案/研究简表.json':
            continue
        target = run_dir / 'inputs' / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file(project, relative), target)
    previous = project / '结果'
    for path in previous.glob('*.csv'):
        target = run_dir / '运行前结果' / path.name
        target.parent.mkdir(exist_ok=True)
        shutil.copy2(path, target)
    config = read(Path(root) / '配置/项目配置.json')
    versions = {}
    for name in config.get('input_files', []):
        source = Path(config['data_root']) / name
        stat = source.stat()
        versions[name] = {'size': stat.st_size, 'mtime_ns': stat.st_mtime_ns}
    start = {'profile': 'lite', 'started_at': datetime.now(timezone.utc).isoformat(),
             'execution_mode': 'blocks' if '方案/R执行计划.json' in frozen else 'script',
             'script_sha256': sha(script), 'scientific_sha256': scientific_sha(script),
             'input_metadata': versions, 'clean_session': True, 'status': 'RUNNING',
             'manual_pre_reviews_required': False, 'scientific_acceptance': False,
             'note': '输入大小/时间为版本线索，不冒称完整数据SHA或真实运行认证。'}
    write(run_dir / '开始.json', start)
    record_progress(root, project, 'run', 'STARTING', run_dir=str(run_dir))
    return dict(script=script, sha256=start['script_sha256'], run_dir=run_dir,
                study=project, frozen_inputs=frozen)


def reproduction_policy(project):
    value = read(file(project, '方案/研究简表.json')).get('reproduction_policy_version', 1)
    if type(value) is not int or value not in {1, 2}:
        raise ValueError('复现策略版本须为1或2。')
    return value


def check_replay(project, root=None):
    """复跑凭据合并到交付检查，不另设一个审阅agent。"""
    if reproduction_policy(project) == 2:
        if root is None or not (Path(project) / '方案/R执行计划.json').is_file():
            raise ValueError('按风险核验需要系统根与实际分块执行计划。')
        from agent.analysis.r_execution import check_result
        check_result(project, read(Path(root) / '配置/项目配置.json'))
        return {'status': 'EXECUTION_EVIDENCE_VERIFIED', 'independent_full_replay': False,
                'scientific_acceptance': False,
                'note': '核验实际执行与依赖；不声称完成第二次独立全量复跑。必要重跑由集中审阅明确范围。'}
    value = read(file(project, '复核/干净复跑.json'))
    if value.get('original_run') == value.get('replay_run'):
        raise ValueError('首次执行和干净复跑不能是同一次。')
    receipts = []
    for key in ('original_run', 'replay_run'):
        relative = value.get(key)
        if not isinstance(relative, str) or not relative.startswith('内部运行/执行/'):
            raise ValueError('须定位两次真实执行的目录。')
        start = read(file(project, relative + '/开始.json'))
        end = read(file(project, relative + '/执行结果.json'))
        if (start.get('clean_session') is not True or end.get('exit_code') != 0
                or end.get('r_script_sha256') != start.get('script_sha256')):
            raise ValueError('执行失败或没有干净会话的版本凭据。')
        if start.get('execution_mode') == 'blocks' and end.get('all_blocks_executed') is not True:
            raise ValueError('缓存复用不是全量干净复跑；请使用analyze --fresh实际执行所有块。')
        receipts.append((start, end))
    a, b = receipts
    if (a[0].get('scientific_sha256') != b[0].get('scientific_sha256')
            or b[0].get('script_sha256') != sha(file(project, '代码/analysis.R'))
            or a[0].get('input_metadata') != b[0].get('input_metadata')):
        raise ValueError('复跑分析逻辑或输入版本改变。')
    primary = '结果/主要结果汇总.csv'
    actual = sha(file(project, primary))
    if any(end.get('output_sha256', {}).get(primary) != actual for _, end in receipts):
        raise ValueError('两次执行的主结果没有闭合对照。')
    return {'status': 'REPLAY_BOUND', 'scientific_acceptance': False}


def validate_delivery(root, project):
    """事实与文件检查合并，不调用旧的十几类前后审签。"""
    project = Path(project).resolve()
    from agent.delivery.delivery_assembly import check as check_assembly
    check_assembly(project)
    writing_manifest(root, project)
    check_replay(project, root=root)
    check_review(root, project, 'delivery')
    from agent.writing.table_styles import audit_three_line
    from zipfile import ZipFile
    import xml.etree.ElementTree as ET
    from PIL import Image
    docs = ['cover_letter.docx', 'manuscript.docx', '中文稿.docx',
            'supplementary_material.docx', '拟投期刊推荐.docx']
    w = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    texts = {}
    for name in docs:
        path = file(project, '交付/' + name)
        report = audit_three_line(path)
        if report:
            raise ValueError('文档表格不是三线表：' + name)
        from agent.writing.evidence_layout import enabled as writing_v2
        if writing_v2(project):
            from agent.delivery.docx_sanitize import audit as audit_docx
            residue = audit_docx(path)
            if residue:
                raise ValueError('交付文档须净化模板残留：' + name + '；' + '；'.join(residue))
        with ZipFile(path) as archive:
            tree = ET.fromstring(archive.read('word/document.xml'))
            text = '\n'.join(''.join(n.text or '' for n in p.iter(w + 't')) for p in tree.iter(w + 'p'))
            if len(text.strip()) < 200 or re.search(r'\bTBD\b|\[INSERT|待填写|PLACEHOLDER', text, re.I):
                raise ValueError('空稿或模板占位未完成：' + name)
            texts[name] = text
            baseline = project / '结果/基线特征汇总.csv'
            if name in {'manuscript.docx', '中文稿.docx'} and baseline.is_file():
                from agent.writing.template_contracts import read_table
                rows = read_table(baseline, kind='baseline')
                tables = list(tree.iter(w + 'tbl'))
                if not tables:
                    raise ValueError('正文缺少计划中的基线表。')
                first_cells = [''.join(n.text or '' for n in row.findall(w + 'tc')[0].iter(w + 't'))
                               for row in list(tables[0].iter(w + 'tr'))[1:]]
                # 不硬编码变量排序，但标签缺失/整列数值左移必须报错。
                brief = read(project / '方案/研究简表.json')
                translations = brief.get('baseline_labels_zh' if name == '中文稿.docx' else 'baseline_labels_en', {})
                labels = {translations.get(row['characteristic'], row['characteristic']) for row in rows}
                if not first_cells or not all(label.strip() for label in first_cells) or not set(first_cells).issubset(labels):
                    raise ValueError('基线表变量标签缺失或数值列错位，须按字段名称填表。')
    if file(project, '交付/code/analysis.R').read_bytes() != file(project, '代码/analysis.R').read_bytes():
        raise ValueError('交付R须与实际最终脚本一致。')
    text = texts['manuscript.docx']
    parts = re.split(r'\nReferences\s*\n', text, maxsplit=1)
    if len(parts) != 2:
        raise ValueError('英文稿缺References参考文献表。')
    body, refs = parts
    listed = set(map(int, re.findall(r'(?m)^(\d+)\.\s', refs)))
    used = set()
    for group in re.findall(r'\[([\d,\s–-]+)\]', body):
        for item in group.split(','):
            nums = re.split(r'[–-]', item.strip())
            if len(nums) == 1 and nums[0].isdigit():
                used.add(int(nums[0]))
            elif len(nums) == 2 and all(n.isdigit() for n in nums):
                used.update(range(int(nums[0]), int(nums[1]) + 1))
    if not 30 <= len(listed) <= 40 or used != listed:
        raise ValueError('须30–40篇真实实际引用，不能只在文末凑数。')
    figures = sorted((project / '交付/figures').glob('*.tiff'))
    if not figures:
        raise ValueError('缺少正文TIFF。')
    for path in figures:
        file(project, path.relative_to(project).as_posix())
        with Image.open(path) as picture:
            if picture.format != 'TIFF' or min(picture.info.get('dpi', (0, 0))) < 300:
                raise ValueError('TIFF格式或分辨率不足。')
    graph = read(file(project, '复核/最终图表检查.json'))
    expected = {p.relative_to(project).as_posix(): sha(p) for p in figures}
    if graph.get('skill') != 'nature-figure' or graph.get('backend') != 'R' or graph.get('figure_sha256') != expected:
        from agent.core.hash_diff import mismatch
        raise mismatch('最终图未绑定实际nature-figure/R与当前文件。',graph.get('figure_sha256'),expected)
    if graph.get('visual_review_completed') is not True or not graph.get('qa_reports'):
        raise ValueError('缺少最终图机器QA与实际视觉审阅。')
    for item in graph['qa_reports']:
        report = file(project, item['path'])
        if sha(report) != item.get('sha256'):
            raise ValueError('图表QA报告版本改变。')
        if item.get('resolution') not in {'PASS', 'REVIEWED_ACCEPTABLE'} or not item.get('reason'):
            raise ValueError('图表真实遮挡/截断等问题未解决。')
    review = read(file(project, '复核/集中审阅_delivery.json'))
    visuals = review.get('document_visual_reviews', {})
    for name in docs:
        item = visuals.get(name, {})
        if item.get('docx_sha256') != sha(project / '交付' / name):
            from agent.core.hash_diff import mismatch
            raise mismatch('DOCX目视检查未绑定最终文档：' + name,{name:item.get('docx_sha256')},{name:sha(project/'交付'/name)})
        pdf = file(project, item.get('pdf', ''))
        if sha(pdf) != item.get('pdf_sha256'):
            from agent.core.hash_diff import mismatch
            raise mismatch('渲染PDF版本与目视记录不一致。',{item.get('pdf'):item.get('pdf_sha256')},{item.get('pdf'):sha(pdf)})
        import pymupdf
        with pymupdf.open(pdf) as rendered:
            pages = len(rendered)
        if (item.get('inspected_pages') != list(range(1, pages + 1))
                or not accepted_visual(item) or not item.get('observation')):
            raise ValueError('最终DOCX仍需逐页查看；可汇总并行只读任务的真实逐页记录。')
    return {'file_check_pass': True, 'workflow_profile': 'lite', 'review_rounds': 2,
            'files': docs + ['code/analysis.R'] + ['figures/' + p.name for p in figures],
            'note': '文件与集中审阅已绑定；真实科学审读及运行证据真实性由审阅者负责。'}


def accepted_visual(item):
    from agent.review.review_focus import accepted
    return accepted(dict(status=item.get('verdict'), reason=item.get('reason')))
