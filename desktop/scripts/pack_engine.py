#!/usr/bin/env python3
"""Package the builtin engine into an app resource directory (doc §7).

A packaged engine is a **framework package**, not a project: it ships the
manifest, the v2 adapter and provider scripts, framework code, page objects and
templates. It never ships the repository's own ``tests/``/``test_data/`` (those
belong to a project) and never ships caches, output or virtualenvs.

Usage::

    python desktop/scripts/pack_engine.py --out build/engines
    python desktop/scripts/pack_engine.py --check --out build/engines

The Tauri host points ``AUTOTEST_BUILTIN_ENGINE`` at
``<resources>/engines/builtin-pytest``; the sidecar registers and trusts it on
start.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ENGINE_ROOT = REPO_ROOT / "engine"

_ID_LINE = re.compile(r"^\s*id:\s*[\"']?([^\"'\s#]+)", re.MULTILINE)


def _engine_id(manifest_path: Path) -> str:
    """Read the top-level ``id`` without a YAML dependency (packing is stdlib)."""
    match = _ID_LINE.search(manifest_path.read_text(encoding="utf-8"))
    return match.group(1) if match else "builtin-pytest"

#: Directories copied as-is (relative to ``engine/``).
INCLUDE_DIRS = ("scripts", "src", "pages", "templates", "config")
#: Top-level files that make the package runnable.
INCLUDE_FILES = ("autotest.engine.yaml", "pyproject.toml", "requirements.lock")
#: Never copied, even inside an included directory.
EXCLUDE_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "node_modules",
    "output",
    "logs",
    "backups",
    ".tmp",
    ".browser_cache",
    "tests",
    "test_data",
    "environments",
}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".log")


def _copy_tree(source: Path, target: Path) -> int:
    copied = 0
    for item in sorted(source.rglob("*")):
        if item.is_dir():
            continue
        relative = item.relative_to(source)
        if any(part in EXCLUDE_DIRS for part in relative.parts):
            continue
        if item.suffix.lower() in EXCLUDE_SUFFIXES:
            continue
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, destination)
        copied += 1
    return copied


def pack(out_root: Path) -> dict[str, object]:
    manifest = ENGINE_ROOT / "autotest.engine.yaml"
    if not manifest.is_file():
        raise SystemExit(f"找不到内置引擎清单：{manifest}")
    engine_id = _engine_id(manifest)
    target = out_root / engine_id
    # Never delete a directory the user pointed the output root at unless the
    # name is exactly the engine id and it sits directly below ``out_root``.
    resolved_out = out_root.resolve()
    if target.exists():
        if target.parent.resolve() != resolved_out or target.name != engine_id:
            raise SystemExit(f"拒绝删除非引擎目录：{target}")
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)

    files = 0
    for name in INCLUDE_FILES:
        source = ENGINE_ROOT / name
        if source.is_file():
            shutil.copy2(source, target / name)
            files += 1
    for name in INCLUDE_DIRS:
        source = ENGINE_ROOT / name
        if source.is_dir():
            files += _copy_tree(source, target / name)

    total_bytes = sum(
        path.stat().st_size for path in target.rglob("*") if path.is_file()
    )
    return {
        "engine": engine_id,
        "target": str(target),
        "files": files,
        "bytes": total_bytes,
    }


def check(out_root: Path) -> list[str]:
    """Return the problems found in a packaged engine (empty means OK)."""
    manifest = ENGINE_ROOT / "autotest.engine.yaml"
    problems: list[str] = []
    if not manifest.is_file():
        return [f"缺少清单：{manifest}"]
    engine_id = _engine_id(manifest)
    target = out_root / engine_id
    required = (
        "autotest.engine.yaml",
        "scripts/adapter_v2.py",
        "scripts/semantic/model.py",
        "templates/case.py.tmpl",
    )
    for relative in required:
        if not (target / relative).is_file():
            problems.append(f"缺少 {relative}")
    for forbidden in ("tests", "test_data", ".venv", "output", "__pycache__"):
        if (target / forbidden).exists():
            problems.append(f"不应打包 {forbidden}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="打包内置引擎为应用资源目录")
    parser.add_argument(
        "--out", required=True, help="输出目录（如 <resources>/engines）"
    )
    parser.add_argument("--check", action="store_true", help="只校验已打包目录")
    args = parser.parse_args(argv)
    out_root = Path(args.out).expanduser().resolve()
    if args.check:
        problems = check(out_root)
        for problem in problems:
            print(f"[x] {problem}", file=sys.stderr)
        if problems:
            return 1
        print(f"[ok] {out_root}")
        return 0
    result = pack(out_root)
    print(
        "[ok] packaged {engine} -> {target} ({files} files, {bytes} bytes)".format(
            engine=result["engine"],
            target=result["target"],
            files=result["files"],
            bytes=result["bytes"],
        )
    )
    problems = check(out_root)
    for problem in problems:
        print(f"[x] {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
