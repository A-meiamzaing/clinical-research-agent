"""固定项目工作区，按输入版本复用审查包，不反复创建顶层目录。"""
from pathlib import Path
import hashlib
import json
import re


def stage_task(project, stage, prepare):
    project = Path(project).resolve()
    if not re.fullmatch(r'[a-z][a-z0-9_-]*', stage):
        raise ValueError('内部阶段名称非法。')
    manifest = {}
    # 排除当前阶段包自身和个体数据；源输入和审签变动触发新版本。
    is_pre = stage in {'topic', 'design', 'methods-pre', 'figures-pre', 'code-pre'}
    folders = ['方案', '文献']
    if not is_pre or stage == 'code-pre':
        folders.append('代码')
    if not is_pre:
        folders.append('结果')
    if stage.endswith('post') or stage in {'quality', 'language', 'references', 'result-delivery'}:
        folders.append('交付')
    for folder in folders:
        for path in sorted((project / folder).rglob('*')):
            if path.is_file() and path.name != '写作准入.json' and path.suffix.lower() in {
                    '.json', '.csv', '.md', '.r', '.docx', '.tiff', '.txt'}:
                if not path.resolve().is_relative_to(project):
                    raise ValueError('阶段输入越界。')
                manifest[path.relative_to(project).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    prerequisites = {
        'methods-pre': ['独立研究设计审查.json', '选题论证审查.json'],
        'figures-pre': ['独立研究设计审查.json', '选题论证审查.json'],
        'code-pre': ['独立研究设计审查.json', '独立方法学分析前审查.json', '独立图表规划审查_pre.json', '选题论证审查.json'],
    }
    names = prerequisites.get(stage, []) if is_pre else [p.name for p in (project / '复核').glob('*.json')]
    own = {'topic': '选题论证审查.json', 'design': '独立研究设计审查.json',
           'methods-pre': '独立方法学分析前审查.json', 'methods-results': '独立方法学结果阶段审查.json',
           'methods-post': '独立方法学分析后审查.json', 'code-pre': 'R代码前审.json', 'code-post': 'R代码后审.json',
           'figures-pre': '独立图表规划审查_pre.json', 'figures-post': '独立图表规划审查_post.json',
           'result-evidence': '独立结果价值审查_证据.json', 'result-delivery': '独立结果价值审查.json',
           'quality': '独立质量审查.json', 'language': '独立语言审查.json'}
    for name in names:
        path = project / '复核' / name
        if path.is_file() and name != own.get(stage):
            manifest[path.relative_to(project).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    # 独立审查任务不得复用旧提示词和契约。
    root = Path(__file__).resolve().parents[2]
    for folder in ('配置', '规范', '验证/DeepSeek_harness/prompts', 'agent',
                   '参考代码/写作Skill/anti-defensive-writing',
                   '参考代码/写作Skill/anti-defensive-writing-en'):
        for path in sorted((root / folder).glob('**/*.py' if folder == 'agent' else '*')):
            if path.is_file() and path.suffix.lower() in {'.json', '.md', '.py'}:
                if path.name != '项目队列.csv':
                    manifest['system:' + path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    digest = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    output = project / '内部运行/审查' / stage / digest
    receipt = output / '阶段任务.json'
    if receipt.is_file():
        value = json.loads(receipt.read_text(encoding='utf-8'))
        if value.get('input_sha256') != manifest:
            from agent.core.hash_diff import mismatch
            raise mismatch('阶段缓存版本不一致。',value.get('input_sha256'),manifest)
        for name, expected in value['output_sha256'].items():
            path = (output / name).resolve()
            if not path.is_relative_to(output) or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError('已有阶段包改变，不能悄悄覆盖；需明确修复。')
        return dict(value['result'], reused_task=True, output_dir=str(output))
    if output.exists() and any(output.iterdir()):
        raise ValueError('上轮阶段准备未完整结束，先核查现有文件，不能重复生成。')
    output.mkdir(parents=True, exist_ok=True)
    result = prepare(output)
    files = {p.relative_to(output).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in output.rglob('*') if p.is_file()}
    receipt.write_text(json.dumps(dict(input_sha256=manifest, output_sha256=files, result=result),
                                  ensure_ascii=False, indent=2), encoding='utf-8')
    return dict(result, reused_task=False, output_dir=str(output))
