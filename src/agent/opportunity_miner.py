"""仅整理字段能力，不再把历史题目配置冒充自动发现。"""
from __future__ import annotations
import csv
import hashlib
import json
from pathlib import Path
from datetime import datetime, timezone


def _csv(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def _json(path, value):
    with Path(path).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)


def run(root: Path, output_dir: Path) -> dict:
    """只读R生成的字段目录及文件清单；不读取历史队列或个人数据。"""
    root, output_dir = Path(root), Path(output_dir)
    config_path = root / '配置/选题维度.json'
    config = json.loads(config_path.read_text(encoding='utf-8-sig'))
    catalog_path, manifest_path = root / '资料/字段目录.csv', root / '资料/输入文件.csv'
    catalog, manifest = _csv(catalog_path), _csv(manifest_path)
    if not catalog or not all({'file', 'column'} <= row.keys() for row in catalog):
        raise ValueError('字段目录为空或缺少file/column，先做R元数据核查。')
    if any(row['file'] not in set(config['allowed_files']) for row in catalog + manifest):
        raise ValueError('元数据引用未获准的数据文件。')
    fields = {(row['file'], row['column']) for row in catalog}
    if not {name for name, _ in fields} <= {row['file'] for row in manifest}:
        raise ValueError('字段目录与文件清单不一致。')
    coverage, blocks = [], []
    for block in config['blocks']:
        missing = []
        for name, required in block['required'].items():
            if name not in config['allowed_files']:
                raise ValueError('字段配置引用未获准文件。')
            for column in required:
                exists = (name, column) in fields
                coverage.append(dict(block_id=block['id'], block=block['name'], file=name,
                    column=column, column_present=exists, valid_n='unknown',
                    measurement_time_verified='unknown', meaning_verified='unknown'))
                if not exists:
                    missing.append(dict(file=name, column=column))
        blocks.append(dict(id=block['id'], missing_fields=missing,
                           support='MISSING_REQUIRED_FIELDS' if missing else 'FIELDS_PRESENT_ONLY'))
    if output_dir.exists() and any(output_dir.iterdir()):
        raise FileExistsError('能力核查输出目录非空，不能覆盖。')
    output_dir.mkdir(parents=True, exist_ok=True)
    _json(output_dir / '候选选题卡.json', [])
    _json(output_dir / '字段能力.json', dict(blocks=blocks, candidate_generation='NOT_RUN',
        note='仅字段存在性；含义、时序、有效样本、事件和新颖性均未判定。'))
    with (output_dir / '字段覆盖矩阵.csv').open('x', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['block_id', 'block', 'file', 'column',
            'column_present', 'valid_n', 'measurement_time_verified', 'meaning_verified'])
        writer.writeheader()
        writer.writerows(coverage)
    (output_dir / '选题挖掘说明.md').write_text(
        '本命令仅核字段能力，不生成候选题，不读取旧项目或把配置questions当作新发现。\n'
        '请用topic-context依次准备发现、历史比较及实现任务；没有固定十题配额。\n'
        '字段清单在问题形成后的可行性核查使用，发现阶段只提供中性能力摘要。\n', encoding='utf-8')
    result = dict(stage='METADATA_CAPABILITY_ONLY', candidate_generation='NOT_RUN',
        candidate_count=0, approved_count=0, models_run=False,
        field_supported_only=sum(not b['missing_fields'] for b in blocks),
        unsupported_count=sum(bool(b['missing_fields']) for b in blocks),
        generated_at=datetime.now(timezone.utc).isoformat(), output_dir=str(output_dir),
        source_sha256={p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                       for p in (catalog_path, manifest_path, config_path)})
    _json(output_dir / '选题挖掘状态.json', result)
    return result

