"""Command-line entry point for python -m agent."""
import json
import sys
import zipfile

from .cli import main


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, OSError, KeyError, zipfile.BadZipFile) as exc:
        # 这里只处理 agent 技术错误，不改变研究数据，也不吞掉 R 的失败。
        if hasattr(exc,'issues'):
            print(json.dumps(getattr(exc,'report',{'status':'ASSEMBLY_INVALID','issues':exc.issues}),ensure_ascii=False,indent=2))
        print(f"停止：{exc}", file=sys.stderr)
        raise SystemExit(1)
