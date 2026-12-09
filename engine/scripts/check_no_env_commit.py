#!/usr/bin/env python3
"""禁止把 ``.env`` / 密钥文件提交进仓库。

pre-commit 钩子实现，**不依赖 bash**：Windows 上没装 Git Bash 时旧钩子
（``bash -c '...'``）直接起不来，等于没有保护。这里用纯 Python 判断，
pre-commit 会把暂存区里的文件名作为 argv 传进来。

用法::

    python engine/scripts/check_no_env_commit.py .env engine/.env
    # 退出码 1 且打印命中的文件
"""

from __future__ import annotations

import os
import sys

#: 允许提交的模板文件后缀（只含占位符）
TEMPLATE_SUFFIX = ".example"


def is_forbidden(path: str) -> bool:
    """判断一个路径是否属于禁止提交的凭据文件"""
    normalized = path.replace("\\", "/").rstrip("/")
    name = os.path.basename(normalized).lower()
    if not name:
        return False
    # 模板（.env.example / .env.production.example）不含真实凭据，允许提交
    if name.endswith(TEMPLATE_SUFFIX):
        return False
    if "secret_key" in name:
        return True
    return name == ".env" or name.startswith(".env.") or name.endswith(".env")


def main(argv: list[str] | None = None) -> int:
    paths = list(sys.argv[1:] if argv is None else argv)
    bad = [path for path in paths if is_forbidden(path)]
    if not bad:
        return 0
    print("禁止提交凭据文件: " + ", ".join(bad), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
