"""统一产出位置和项目映射；不移动或改写原始数据。"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8), "Asia/Shanghai")


def make_output(root: Path, title: str) -> Path:
    config = json.loads((root / "配置/项目配置.json").read_text(encoding="utf-8-sig"))
    base = Path(config.get("output_root", root / "输出")).resolve()
    if not title.strip() or re.search(r'[<>:"/\\|?*\x00-\x1f]', title):
        raise ValueError("项目名称为空或含非法路径字符。")
    stamp = datetime.now(TZ).strftime("%Y%m%d_%H%M%S_%f")
    output = base / f"{stamp}_{title.strip()}"
    if output.parent != base:
        raise ValueError("输出路径超出明确指定的目录。")
    output.mkdir(parents=True, exist_ok=False)
    return output


def project_path(root: Path, code: str) -> Path:
    if not re.fullmatch(r"UKB[0-9]{3,6}", code):
        raise ValueError("项目编号应为 UKB 加 3–6 位数字。")
    registry = root / "状态/项目路径.json"
    if registry.exists():
        record = json.loads(registry.read_text(encoding="utf-8-sig")).get(code)
        if record:
            config = json.loads((root / "配置/项目配置.json").read_text(encoding="utf-8-sig"))
            allowed = {Path(config.get("output_root", root / "输出")).resolve()}
            allowed.update(Path(p).resolve() for p in config.get("legacy_project_roots", []))
            candidate = Path(record).resolve()
            if candidate.parent not in allowed or not re.match(r"^\d{8}_\d{6}_", candidate.name):
                raise ValueError("项目路径不符合指定产出目录或命名规则。")
            return candidate
    return root / "项目" / code


def register_project(root: Path, code: str, output: Path) -> None:
    if not re.fullmatch(r"UKB[0-9]{3,6}", code):
        raise ValueError("非法项目编号。")
    registry = root / "状态/项目路径.json"
    records = json.loads(registry.read_text(encoding="utf-8-sig")) if registry.exists() else {}
    if code in records:
        raise ValueError("项目已有输出路径，不覆盖映射。")
    records[code] = str(output.resolve())
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
