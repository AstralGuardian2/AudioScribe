"""AudioScribe 入口。

以本文件所在目录作为项目根目录，初始化路径、日志、配置与数据库，然后启动 GUI。
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent


def main() -> int:
    try:
        if str(PROJECT_ROOT) not in sys.path:
            sys.path.insert(0, str(PROJECT_ROOT))

        from audio_scribe import paths
        paths.ensure_directories()

        from audio_scribe.logging_setup import setup_logging
        setup_logging()

        from audio_scribe import prompts
        prompts.ensure_default_prompt()

        from audio_scribe.gui.app import run_application
        return run_application()
    except ImportError as exc:
        print(f"[AudioScribe] 缺少依赖：{exc}", file=sys.stderr)
        print("请双击 run.bat 自动安装依赖，或执行：", file=sys.stderr)
        print("    .venv\\Scripts\\python.exe -m pip install -r requirements.txt", file=sys.stderr)
        return 1
    except Exception:  # noqa: BLE001 - 启动失败要给出完整信息
        print("[AudioScribe] 启动失败，详细错误如下：", file=sys.stderr)
        traceback.print_exc()
        print(f"\n日志文件：{PROJECT_ROOT / 'logs' / 'app.log'}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
