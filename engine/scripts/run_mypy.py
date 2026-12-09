#!/usr/bin/env python3
"""跨平台执行 engine 的 mypy 检查（pre-commit 的 manual 钩子）。

不依赖 bash，也不依赖 PATH 里恰好是项目 venv：
优先用 ``engine/.venv`` 的解释器（Windows ``Scripts/python.exe`` / POSIX
``bin/python``），不存在时退回当前解释器。

用法::

    python engine/scripts/run_mypy.py            # 默认检查 src pages tests scripts
    python engine/scripts/run_mypy.py src/core   # 只检查部分路径
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ENGINE_ROOT = Path(__file__).resolve().parents[1]
TARGETS: tuple[str, ...] = ("src", "pages", "tests", "scripts")


def pick_python() -> Path:
    """返回应使用的解释器：优先项目 venv，退回当前解释器"""
    candidates = (
        [ENGINE_ROOT / ".venv" / "Scripts" / "python.exe"]
        if sys.platform == "win32"
        else [ENGINE_ROOT / ".venv" / "bin" / "python"]
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return Path(sys.executable)


def main(argv: list[str] | None = None) -> int:
    targets = list(TARGETS if argv is None else argv)
    command = [str(pick_python()), "-m", "mypy", *targets]
    return subprocess.call(command, cwd=str(ENGINE_ROOT))


if __name__ == "__main__":
    raise SystemExit(main())
