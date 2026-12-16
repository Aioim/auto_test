#!/usr/bin/env python3
"""Copy the tracked builtin engine package into an app resource directory.

The single source of truth is ``engines/builtin-pytest`` at the repository root.
It is already a self-contained **engine package**, not a test project: the
manifest plus the analysis adapter and its semantic providers. Framework code,
page objects, templates, project assets and virtualenvs are intentionally not
part of it. Tauri copies the same directory from ``tauri.conf.json``.

Usage::

    python desktop/scripts/pack_engine.py --out build/engines
    python desktop/scripts/pack_engine.py --check --out build/engines

The Tauri host resolves ``<resources>/engines/builtin-pytest``; the sidecar
reference implementation registers it through ``AUTOTEST_BUILTIN_ENGINE``.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ENGINE_SOURCE = REPO_ROOT / "engines" / "builtin-pytest"

_ID_LINE = re.compile(r"^\s*id:\s*[\"']?([^\"'\s#]+)", re.MULTILINE)

#: Runtime files the package must contain.
REQUIRED_FILES = (
    "autotest.engine.yaml",
    "scripts/__init__.py",
    "scripts/adapter_v2.py",
    "scripts/semantic/__init__.py",
    "scripts/semantic/cache.py",
    "scripts/semantic/cases.py",
    "scripts/semantic/data.py",
    "scripts/semantic/junit.py",
    "scripts/semantic/model.py",
    "scripts/semantic/yaml_min.py",
)

#: Never copied, even if a local checkout happens to contain them.
EXCLUDE_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "node_modules",
    "output",
    "logs",
    "backups",
    ".tmp",
    ".git",
}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".log")

#: Things that must not be shipped in the lean builtin engine package.
FORBIDDEN_TOP_LEVEL = (
    "src",
    "pages",
    "templates",
    "tests",
    "test_data",
    "environments",
    "pyproject.toml",
    "requirements.lock",
    "__pycache__",
    ".venv",
)


def _engine_id(manifest_path: Path) -> str:
    """Read the top-level ``id`` without a YAML dependency (packing is stdlib)."""
    match = _ID_LINE.search(manifest_path.read_text(encoding="utf-8"))
    return match.group(1) if match else "builtin-pytest"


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
    manifest = ENGINE_SOURCE / "autotest.engine.yaml"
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

    files = _copy_tree(ENGINE_SOURCE, target)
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
    manifest = out_root / "builtin-pytest" / "autotest.engine.yaml"
    if not manifest.is_file():
        return [f"缺少清单：{manifest}"]
    target = manifest.parent
    problems: list[str] = []
    for relative in REQUIRED_FILES:
        if not (target / relative).is_file():
            problems.append(f"缺少 {relative}")
    for forbidden in FORBIDDEN_TOP_LEVEL:
        if (target / forbidden).exists():
            problems.append(f"不应打包 {forbidden}")
    for directory in target.rglob("__pycache__"):
        if directory.is_dir():
            problems.append(f"不应打包 {directory.relative_to(target).as_posix()}")
    text = manifest.read_text(encoding="utf-8")
    if re.search(r"(?m)^  create:\s*$", text):
        problems.append("不应声明 authoring.create（没有用例模板随包发布）")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="复制内置引擎包为应用资源目录")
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
