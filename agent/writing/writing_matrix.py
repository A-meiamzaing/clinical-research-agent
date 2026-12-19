"""从既有聚合结果构建写作材料；只核来源绑定，不代替科学审阅。"""
import csv
import hashlib
import json
from pathlib import Path

MATRIX = '方案/写作证据矩阵.json'
BUNDLE = '方案/写作证据包.json'
CONTEXT = ('question', 'population', 'exposure', 'outcome', 'time_zero',
           'time_window', 'analysis_unit', 'main_model')


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def text(value):
    return (isinstance(value, str) and bool(value.strip()) and
            not any(marker in value for marker in ('待填写', '待补充', '[INSERT', 'TBD')))


def enabled(project):
    brief = Path(project)/'方案/研究简表.json'
    if not brief.is_file():
        return False
    version = read(brief).get('writing_matrix_version', 0)
    if type(version) is not int or version not in (0, 1):
        raise ValueError('writing_matrix_version须为0或1。')
    return version == 1


def write(path, value):
    path = Path(path)
    if path.exists() and path.is_symlink():
        raise ValueError('不能覆盖链接文件。')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def result_rows(project):
    from agent.writing.evidence_layout import check, LAYOUT
    binding = check(project)
    if binding['status'] == 'LEGACY_POLICY':
        raise ValueError('写作矩阵依赖writing_policy_version=2的聚合结果布局。')
    layout = read(project/LAYOUT)
    results = []
    for claim in layout['claims']:
        source = claim['source']
        with (project/source['path']).open(encoding='utf-8-sig', newline='') as stream:
            row = next(r for r in csv.DictReader(stream)
                       if all(r[k] == v for k, v in source['selector'].items()))
        results.append(dict(id=claim['id'], question=claim['question'],
                            claim=claim['claim'], source=source, values=row))
    return results, binding


def prepare(project):
    project = Path(project).resolve()
    if not enabled(project):
        raise ValueError('研究简表须显式启用writing_matrix_version=1。')
    if (project/MATRIX).exists():
        raise FileExistsError('已有写作证据矩阵，不覆盖人工提取。')
    results, binding = result_rows(project)
    brief = read(project/'方案/研究简表.json')
    context = {k: brief.get(k, '') for k in CONTEXT}
    context['question'] = brief.get('title', '')
    context['population'] = brief.get('eligibility', '')
    value = dict(version=1, status='CANDIDATE', scope='', context=context,
                 layout_sources=binding['sources'], results=results, literature=[],
                 arguments=[], mechanisms=[], gaps=[])
    write(project/MATRIX, value)
    return dict(status='MATRIX_CANDIDATE', path=MATRIX, scientific_acceptance=False,
                note='仅已提取既有聚合结果；补齐时间窗、论证、文献锚点和缺口后再build。')


def references(items, known, label, required=False):
    if (not isinstance(items, list) or any(not text(i) for i in items)
            or len(items) != len(set(items)) or not set(items) <= known
            or required and not items):
        raise ValueError(label+'引用为空、重复或未知。')


def compile_bundle(project):
    project = Path(project).resolve()
    value = read(project/MATRIX)
    if value.get('version') != 1 or value.get('status') != 'READY' or not text(value.get('scope')):
        raise ValueError('矩阵须明确范围并由提取者整理为READY；这不表示科学通过。')
    if not isinstance(value.get('context'), dict) or any(
            not text(value['context'].get(k)) for k in CONTEXT):
        raise ValueError('矩阵缺少核心问题、人群、时间窗或分析单位，不能猜填。')
    results, binding = result_rows(project)
    if value.get('layout_sources') != binding['sources'] or value.get('results') != results:
        raise ValueError('聚合结果或布局已改变；须核对并更新矩阵，不只刷新哈希。')
    sources = {MATRIX: sha(project/MATRIX), '方案/研究简表.json': sha(project/'方案/研究简表.json'),
               **binding['sources']}
    result_ids = {r['id'] for r in results}
    literature = value.get('literature')
    if not isinstance(literature, list):
        raise ValueError('literature须为列表。')
    paper_ids, public = set(), []
    for item in literature:
        if not isinstance(item, dict) or any(not text(item.get(k)) for k in
                ('id', 'citation', 'finding', 'comparability', 'limits')):
            raise ValueError('文献须明确身份、发现、可比性和证据边界。')
        if item['id'] in paper_ids or item['id'] in result_ids:
            raise ValueError('文献和结果ID须唯一。')
        paper_ids.add(item['id'])
        references(item.get('roles'), {'nearest', 'mechanism', 'background'}, '文献用途', required=True)
        source = item.get('source', {})
        if not isinstance(source, dict) or any(not text(source.get(k)) for k in
                ('path', 'sha256', 'location', 'excerpt', 'reading_level', 'url')):
            raise ValueError('文献缺少已读来源及定位锚点。')
        path = (project/source['path']).resolve()
        if (not path.is_relative_to(project/'文献') or not path.is_file()
                or path.suffix.lower() not in {'.txt', '.md'}
                or source['reading_level'] not in {'full_text', 'abstract'}):
            raise ValueError('文献锚点须来自项目文献目录中的公开提取文本。')
        if sha(path) != source['sha256']:
            raise ValueError('文献来源版本已改变。')
        normalize = lambda s: ' '.join(s.split())
        if normalize(source['excerpt']) not in normalize(path.read_text(encoding='utf-8-sig')):
            raise ValueError('文献锚点不在已读来源中。')
        sources[path.relative_to(project).as_posix()] = sha(path)
        public.append({k: item[k] for k in ('id', 'citation', 'roles', 'finding', 'comparability', 'limits')})
        public[-1]['source'] = {k: source[k] for k in ('location', 'reading_level', 'url')}
    known = result_ids | paper_ids
    arguments = value.get('arguments')
    if not isinstance(arguments, list) or not arguments:
        raise ValueError('须整理实际论证问题，不只罗列数值。')
    covered, argument_ids = set(), set()
    for item in arguments:
        if not isinstance(item, dict) or any(not text(item.get(k)) for k in
                ('id', 'question', 'answer', 'function', 'boundary')) or item['id'] in argument_ids:
            raise ValueError('论证须有唯一ID、问题、回答、段落功能和边界。')
        argument_ids.add(item['id'])
        references(item.get('evidence_ids'), known, '论证', required=True)
        covered.update(set(item['evidence_ids']) & result_ids)
    if covered != result_ids:
        raise ValueError('矩阵遗漏已有结果论点；不能静默删除阴性或相反发现。')
    gaps = value.get('gaps')
    if not isinstance(gaps, list) or any(not isinstance(g, dict) or
            any(not text(g.get(k)) for k in ('dimension', 'reason', 'handling')) or
            g['handling'] not in {'exclude', 'limitation', 'not_applicable'} for g in gaps):
        raise ValueError('缺口须记录维度、理由和处理范围。')
    mechanisms = value.get('mechanisms')
    if not isinstance(mechanisms, list):
        raise ValueError('mechanisms须为列表。')
    for mechanism in mechanisms:
        if (not isinstance(mechanism, dict) or mechanism.get('claim_id') not in result_ids
                or not text(mechanism.get('unmeasured')) or not mechanism.get('steps')
                or not isinstance(mechanism['steps'], list)):
            raise ValueError('机制须绑定结果、逐环证据及未识别部分。')
        for step in mechanism['steps']:
            if (not isinstance(step, dict) or any(not text(step.get(k)) for k in ('from', 'to', 'reason'))
                    or step.get('level') not in {'study_measured', 'external_human', 'external_experimental', 'hypothesis'}):
                raise ValueError('机制每环须明确起终点、推理和证据类型。')
            references(step.get('evidence_ids'), known, '机制', required=step['level'] != 'hypothesis')
            ids = set(step['evidence_ids'])
            if (step['level'] == 'study_measured' and not ids <= result_ids
                    or step['level'].startswith('external_') and not ids <= paper_ids):
                raise ValueError('机制证据类型与本研究/外部来源不匹配。')
        alternatives = mechanism.get('alternatives')
        if not isinstance(alternatives, list) or not alternatives:
            raise ValueError('机制须说明主要竞争解释和可区分观察。')
        for other in alternatives:
            if not isinstance(other, dict) or any(not text(other.get(k)) for k in
                    ('explanation', 'discriminating_observation', 'limits')):
                raise ValueError('替代解释须有可区分观察及限制。')
            references(other.get('evidence_ids'), known, '替代解释')
    nearest = [p for p in literature if 'nearest' in p['roles']]
    for dimension, present in [('mechanism', mechanisms), ('nearest_literature', nearest)]:
        if not present and not any(g['dimension'] == dimension for g in gaps):
            raise ValueError('无'+dimension+'材料须明确缺口或不适用原因。')
    author_arguments = [{k:a[k] for k in ('id', 'question', 'answer', 'function', 'boundary', 'evidence_ids')}
                        for a in arguments]
    author_mechanisms = [dict(claim_id=m['claim_id'], unmeasured=m['unmeasured'],
        steps=[{k:s[k] for k in ('from', 'to', 'reason', 'level', 'evidence_ids')} for s in m['steps']],
        alternatives=[{k:a[k] for k in ('explanation', 'discriminating_observation', 'limits', 'evidence_ids')}
                      for a in m['alternatives']]) for m in mechanisms]
    bundle = dict(version=1, scope=value['scope'], context={k:value['context'][k] for k in CONTEXT},
                  results=[{k:r[k] for k in ('id', 'question', 'claim', 'values')} for r in results],
                  literature=public, arguments=author_arguments, mechanisms=author_mechanisms,
                  gaps=[{k:g[k] for k in ('dimension', 'reason', 'handling')} for g in gaps],
                  scientific_acceptance=False,
                  instructions='按证据ID组织论证，保留相反结果；缺口不是原研究未做。机制假说与实测分开，不发送核验日志或原文架构。')
    return bundle, sources


def build(project):
    project = Path(project).resolve()
    if not enabled(project):
        raise ValueError('未启用writing_matrix_version=1。')
    bundle, sources = compile_bundle(project)
    write(project/BUNDLE, bundle)
    return dict(status='WRITING_MATRIX_BOUND', sources={**sources, BUNDLE:sha(project/BUNDLE)},
                writer_input=BUNDLE, scientific_acceptance=False)


def check(project):
    project = Path(project).resolve()
    if not enabled(project):
        return dict(status='LEGACY_POLICY', sources={}, scientific_acceptance=False)
    bundle, sources = compile_bundle(project)
    if not (project/BUNDLE).is_file() or read(project/BUNDLE) != bundle:
        raise ValueError('写作证据包不存在或已失效，须重新build。')
    return dict(status='WRITING_MATRIX_BOUND', sources={**sources, BUNDLE:sha(project/BUNDLE)},
                writer_input=BUNDLE, scientific_acceptance=False)
