"""Read-only directory scan for the「添加项目」dialog.

The dialog runs **before** a project exists, so ``fs.*`` (which is root-scoped)
cannot help. This module only reads directory entries; it never writes, and it
never decides the configuration: suggestions are evidence-backed candidates the
user still has to accept.

Design rules:

* no engine-convention-only guessing: a directory is a candidate because of the
  files inside it (test patterns, data extensions, repo markers), and the reason
  is returned with the suggestion so the UI can show why;
* bounded: depth, directory count and entry budget are capped, and the usual
  dependency/build caches are skipped, so a monorepo cannot stall the dialog;
* patterns come from the bound engine when one is selected (``testPatterns`` /
  ``dataPatterns``), otherwise from a generic multi-language fallback list —
  different teams structure projects differently, so nothing is hard-coded to
  ``tests/``;
* Page Object directories are the exception the user explicitly asked for:
  ``page`` / ``pages`` are returned as the separate ``pages`` suggestion kind,
  and the dialog decides whether to save them as ``code`` roots;
* an engine package may live *inside* the project (a checked-out engine repo, a
  vendored ``engine/``, a CI copy). Its directory is recognised by
  ``autotest.engine.yaml``, reported as ``engines`` and never counted as project
  content: the engine's own tests and fixtures are not the project's roots.
"""

from __future__ import annotations

import fnmatch
import os
import re
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from ..engines.manifest import MANIFEST_FILE, ManifestError, load_manifest
from ..project.file import ProjectFileV2Error, normalize_root_path

__all__ = [
    "GENERIC_DATA_PATTERNS",
    "GENERIC_TEST_PATTERNS",
    "PAGE_DIR_NAMES",
    "PYTEST_CONFIG_FILES",
    "PYTEST_MARKERS",
    "check_paths",
    "detect_pytest",
    "find_project_engine",
    "scan_tree",
]

MAX_DEPTH = 3
MAX_DIRS = 400
MAX_ENTRIES = 8000

GENERIC_TEST_PATTERNS: tuple[str, ...] = (
    "test_*.py",
    "*_test.py",
    "tests.py",
    "test_*.ts",
    "test_*.tsx",
    "test_*.js",
    "test_*.jsx",
    "*.spec.ts",
    "*.spec.tsx",
    "*.spec.js",
    "*.spec.jsx",
    "*_test.go",
    "Test*.java",
    "*Test.java",
    "test_*.rb",
    "*_spec.rb",
)

GENERIC_DATA_PATTERNS: tuple[str, ...] = ("*.yaml", "*.yml", "*.json", "*.csv")

#: Conventional Page Object directories. The add-project dialog treats them as
#: code roots (page objects are source the tests import), but shows them
#: separately so they are easy to verify.
PAGE_DIR_NAMES: frozenset[str] = frozenset({"page", "pages"})

#: JSON/YAML files that are project metadata, never test data.
DATA_IGNORE: frozenset[str] = frozenset(
    {
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "composer.json",
        "composer.lock",
        "tsconfig.json",
        "jsconfig.json",
        "Cargo.lock",
        "poetry.lock",
        "Pipfile.lock",
        # 引擎/项目清单是元数据：引擎项目里它不会被当成测试数据。
        MANIFEST_FILE,
        "autotest.project.yaml",
    }
)

REPO_MARKERS: tuple[str, ...] = (
    "pyproject.toml",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "composer.json",
    "Gemfile",
    "requirements.txt",
)

TEST_MARKERS: tuple[str, ...] = (
    "conftest.py",
    "pytest.ini",
    "tox.ini",
    "noxfile.py",
    "jest.config.js",
    "jest.config.ts",
    "vitest.config.ts",
    "playwright.config.ts",
)

#: Files that only exist in a pytest project, or a pytest configuration block
#: inside a shared config file. Detection is evidence-based: a directory is a
#: pytest project because of these files, never because it is named ``tests``.
PYTEST_MARKERS: frozenset[str] = frozenset({"pytest.ini", "conftest.py"})
PYTEST_CONFIG_FILES: tuple[str, ...] = ("pyproject.toml", "setup.cfg", "tox.ini")
_PYTEST_SECTION_RE = re.compile(
    r"^\s*\[(?:tool\.pytest|tool:pytest|pytest)\b", re.MULTILINE
)
_PYTEST_SECTION_BYTES = 64_000

#: Dependency/build caches, VCS metadata and run output: never project content.
SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {
        "node_modules",
        "bower_components",
        "site-packages",
        "dist",
        "build",
        "out",
        "target",
        "bin",
        "obj",
        "coverage",
        "htmlcov",
        "vendor",
        "Pods",
        "__pycache__",
        "venv",
        "env",
        "backups",
        "logs",
        "tmp",
        "temp",
        # 运行产物：allure / junit 的结果目录不是测试数据。
        "output",
        "results",
        "reports",
        "artifacts",
        "allure-results",
        "junit",
    }
)

#: Directory name prefixes produced by tools/tests; keeps engine checkouts clean.
SKIP_DIR_PREFIXES: tuple[str, ...] = (
    "pytest-of-",
    "pip-",
    "aclprobe-",
    "tmp-",
)


def _skip_dir(name: str) -> bool:
    if name.startswith("."):
        # .git / .venv / .autotest / .workbuddy … none of them is project content.
        return True
    if name in SKIP_DIR_NAMES:
        return True
    return any(name.startswith(prefix) for prefix in SKIP_DIR_PREFIXES)


def _engine_info(directory: Path) -> dict[str, Any] | None:
    """Describe ``directory`` as an engine package root, if it is one.

    The marker is the manifest itself: an engine directory is recognised by
    ``autotest.engine.yaml`` and not by its name (``engine`` / ``vendor`` /
    ``ci`` are all equally possible). A broken manifest still marks an engine:
    reporting it with ``error`` is better than counting its files as project
    content.
    """
    if not (directory / MANIFEST_FILE).is_file():
        return None
    info: dict[str, Any] = {
        "id": None,
        "name": None,
        "version": None,
        "kind": None,
    }
    try:
        manifest = load_manifest(directory)
    except ManifestError:
        info["error"] = "引擎清单无法读取"
    else:
        info.update(
            id=manifest.id,
            name=manifest.name,
            version=manifest.version,
            kind=manifest.kind,
        )
    return info


def _relative_child(relative: str, name: str) -> str:
    return name if relative == "." else f"{relative}/{name}"


def _inside_nested_engine(base: Path, relative: str) -> bool:
    """True when ``relative`` lies inside an engine package below ``base``.

    The project root may itself be an engine package (a checked-out engine repo
    is a legitimate project), so only ancestors *strictly below* the root count.
    """
    parts = [part for part in relative.split("/") if part not in ("", ".")]
    for depth in range(1, len(parts) + 1):
        ancestor = base.joinpath(*parts[:depth])
        if (ancestor / MANIFEST_FILE).is_file():
            return True
    return False


def _child_dirs(directory: Path) -> list[str]:
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return []
    names: list[str] = []
    for entry in entries:
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
        except OSError:
            continue
        names.append(entry.name)
    return sorted(names)



def _matches(name: str, patterns: Sequence[str]) -> bool:
    for pattern in patterns:
        if fnmatch.fnmatchcase(name, pattern):
            return True
        if pattern.startswith("**/") and fnmatch.fnmatchcase(name, pattern[3:]):
            return True
    return False


def _is_page_dir(relative: str) -> bool:
    return relative.rsplit("/", 1)[-1].lower() in PAGE_DIR_NAMES


def _describe_dir(
    path: Path,
    relative: str,
    test_patterns: Sequence[str],
    data_patterns: Sequence[str],
) -> dict[str, Any]:
    """Count the files in one directory (not recursive) and keep one sample."""
    files = 0
    test_files = 0
    data_files = 0
    sample_test: str | None = None
    sample_data: str | None = None
    markers: list[str] = []
    test_markers: list[str] = []
    git = False
    children: list[str] = []

    try:
        entries = list(os.scandir(path))
    except OSError:
        entries = []

    for entry in entries:
        try:
            is_dir = entry.is_dir(follow_symlinks=False)
        except OSError:
            continue
        if is_dir:
            if entry.name == ".git":
                git = True
                continue
            children.append(entry.name)
            continue
        files += 1
        name = entry.name
        if name == ".git":
            git = True
            continue
        if name.startswith("."):
            # .env / .pre-commit-config.yaml / .oxlintrc.json 是工具配置，
            # 不是用例也不是测试数据。
            continue
        if name in REPO_MARKERS and name not in markers:
            markers.append(name)
        if name in TEST_MARKERS and name not in test_markers:
            test_markers.append(name)
        if _matches(name, test_patterns):
            test_files += 1
            if sample_test is None:
                sample_test = name
        elif _matches(name, data_patterns) and not (
            name in DATA_IGNORE
            or name in REPO_MARKERS
            or name.startswith("tsconfig.")
        ):
            data_files += 1
            if sample_data is None:
                sample_data = name

    return {
        "path": relative,
        "files": files,
        "testFiles": test_files,
        "dataFiles": data_files,
        "markers": markers,
        "testMarkers": test_markers,
        "git": git,
        "sampleTest": sample_test,
        "sampleData": sample_data,
        "children": children,
    }


def _has_pytest_section(path: Path) -> bool:
    """Whether a config file declares a pytest section (bounded read)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")[:_PYTEST_SECTION_BYTES]
    except OSError:
        return False
    return bool(_PYTEST_SECTION_RE.search(text))


def _evidence_label(relative: str, name: str) -> str:
    return name if relative == "." else f"{relative}/{name}"


def detect_pytest(root: Path, records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Describe how strongly ``records`` look like a pytest project.

    Two confidence levels only:

    * ``high``   -- a pytest-only marker (``pytest.ini``, ``conftest.py``) or a
      ``[tool.pytest]`` / ``[tool:pytest]`` / ``[pytest]`` block in a shared
      config file;
    * ``medium`` -- pytest-style test files, with no configuration yet.

    The project opener binds the bundled engine only when this reports a
    detection, so a plain Python directory still opens read-only (L0) instead
    of being silently turned into a pytest project.
    """
    high: list[str] = []
    test_dirs: list[str] = []
    test_files = 0
    for record in records:
        relative = str(record.get("path") or ".")
        for name in sorted(set(record.get("testMarkers") or ()) & PYTEST_MARKERS):
            high.append(_evidence_label(relative, name))
        for name in PYTEST_CONFIG_FILES:
            if name in (record.get("markers") or ()) and _has_pytest_section(
                root / relative / name
            ):
                high.append(_evidence_label(relative, name))
        if record.get("testFiles"):
            test_dirs.append(relative)
            test_files += int(record["testFiles"])
    if high:
        confidence = "high"
        evidence = list(dict.fromkeys(high))
    elif test_files:
        confidence = "medium"
        evidence = [f"{test_files} 个 pytest 用例文件"]
    else:
        confidence = "none"
        evidence = []
    return {
        "detected": confidence != "none",
        "confidence": confidence,
        "evidence": evidence[:6],
        "testFiles": test_files,
        "testDirs": test_dirs[:8],
    }


def _reason_for(record: dict[str, Any], kind: str) -> str:
    if kind == "code":
        parts: list[str] = []
        if record["git"]:
            parts.append("git 仓库")
        parts.extend(record["markers"][:2])
        return " · ".join(parts) or "代码目录"
    if kind == "page":
        count = record["files"]
        suffix = f"（{count} 个文件）" if count else ""
        return f"Page 对象目录{suffix}"
    if kind == "testCase":
        label = "个用例文件"
        sample = record["sampleTest"]
    else:
        label = "个数据文件"
        sample = record["sampleData"]
    text = f"{record['testFiles'] if kind == 'testCase' else record['dataFiles']} {label}"
    if sample:
        text += f"（{sample}）"
    if kind == "testCase" and record["testMarkers"]:
        text += f" · {record['testMarkers'][0]}"
    return text


def _candidates(
    records: Iterable[dict[str, Any]],
    kind: str,
    *,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Rank candidates and add the shallow ancestors people usually configure.

    A project with ``tests/api``, ``tests/unit`` and ``tests/e2e`` is normally
    configured as one ``tests`` root, so ancestors up to depth 2 are offered
    with the summed count. Leaves stay in the list: teams that split roots per
    suite can still pick them.
    """
    own: dict[str, int] = {}
    reasons: dict[str, str] = {}
    for record in records:
        if kind == "page":
            if not _is_page_dir(record["path"]):
                continue
            count = record["files"]
        elif kind == "testCase":
            count = record["testFiles"]
        elif kind == "testData":
            count = record["dataFiles"]
        else:
            if not record["git"] and not record["markers"]:
                continue
            # 仓库根可能只有子目录、没有文件：仍然算一个候选。
            count = record["files"] or 1
        # 空的 Page 目录也要能选到（页面对象可能还没写文件）；用例/数据/代码
        # 仍以真实文件作为证据。
        if count == 0 and kind != "page":
            continue
        own[record["path"]] = count
        reasons[record["path"]] = _reason_for(record, kind)

    label = "用例文件" if kind == "testCase" else "数据文件"
    entries: dict[str, tuple[int, str]] = {
        path: (count, reasons[path]) for path, count in own.items()
    }
    if kind in ("testCase", "testData"):
        descendant_total: dict[str, int] = {}
        descendant_count: dict[str, int] = {}
        for path, count in own.items():
            segments = path.split("/")
            if segments == ["."]:
                continue
            for depth in range(1, len(segments)):
                ancestor = "/".join(segments[:depth])
                descendant_total[ancestor] = descendant_total.get(ancestor, 0) + count
                descendant_count[ancestor] = descendant_count.get(ancestor, 0) + 1

        for ancestor, total in descendant_total.items():
            kids = descendant_count[ancestor]
            if ancestor in own:
                # 目录自己也有文件：把子树的数量并进来，理由里写清“自己 N + 子目录”。
                entries[ancestor] = (
                    own[ancestor] + total,
                    f"{reasons[ancestor]} · 含 {kids} 个子目录",
                )
            elif kids >= 2:
                # 只有一个子目录时，父目录只是多套了一层，反而让选择变多。
                entries[ancestor] = (
                    total,
                    f"含 {kids} 个子目录共 {total} 个{label}",
                )

    ordered = sorted(
        entries.items(), key=lambda item: (-item[1][0], len(item[0]), item[0])
    )
    return [
        {"path": path, "files": count, "reason": reason}
        for path, (count, reason) in ordered[:limit]
    ]


def scan_tree(
    root: Path,
    *,
    test_patterns: Sequence[str] = GENERIC_TEST_PATTERNS,
    data_patterns: Sequence[str] = GENERIC_DATA_PATTERNS,
    engine_id: str | None = None,
) -> dict[str, Any]:
    """Scan ``root`` (depth ≤ 3) and return per-kind suggestions."""
    records: list[dict[str, Any]] = []
    engines: list[dict[str, Any]] = []
    # 项目根本身是引擎包（引擎仓库）时，里面再出现的清单是分析器/子包，
    # 不是另一个可绑定引擎：只跳过，不列进 engines。
    root_is_engine = _engine_info(root) is not None
    queue: list[tuple[Path, str, int]] = [(root, ".", 0)]
    entries_seen = 0
    truncated = False

    while queue:
        current, relative, depth = queue.pop(0)
        engine = _engine_info(current)
        if engine is not None:
            if relative == ".":
                engines.append({"path": relative, **engine})
            else:
                # 项目里的引擎包（engine/、vendor/engine、CI 副本…）不是项目
                # 内容：它的 tests/ 和 test_data/ 属于引擎自己，不能当候选。
                if not root_is_engine:
                    engines.append({"path": relative, **engine})
                continue
        record = _describe_dir(current, relative, test_patterns, data_patterns)
        children = record.pop("children")
        entries_seen += record["files"] + len(children)
        records.append(record)
        if entries_seen > MAX_ENTRIES or len(records) >= MAX_DIRS:
            truncated = True
            break
        if depth >= MAX_DEPTH:
            continue
        for name in sorted(children):
            if _skip_dir(name):
                continue
            queue.append(
                (
                    current / name,
                    _relative_child(relative, name),
                    depth + 1,
                )
            )

    suggestions = {
        "testCase": _candidates(records, "testCase"),
        "testData": _candidates(records, "testData"),
        "pages": _candidates(records, "page"),
        "code": _candidates(records, "code"),
    }
    engines.sort(key=lambda item: (item["path"] != ".", item["path"]))
    return {
        "schemaVersion": 2,
        "path": str(root),
        "engineId": engine_id,
        "scanned": len(records),
        "truncated": truncated,
        "suggestions": suggestions,
        "engines": engines,
        # Framework evidence for the opener (and for the dialog's explanation).
        "pytest": detect_pytest(root, records),
    }


def find_project_engine(root: Path, engine_id: str) -> dict[str, Any] | None:
    """Locate an engine package inside ``root`` by its manifest id.

    A project may ship its own engine (``engine/`` next to the app code, a
    vendored copy, a CI checkout). Binding it must not require a global
    registry entry, so the project opener falls back to this bounded, read-only
    search. Engine internals are not searched further.
    """
    base = root.resolve()
    queue: list[tuple[Path, str, int]] = [(base, ".", 0)]
    visited = 0
    while queue:
        current, relative, depth = queue.pop(0)
        visited += 1
        if visited > MAX_DIRS:
            return None
        info = _engine_info(current)
        if info is not None:
            if info.get("id") == engine_id:
                return {"path": relative, "directory": str(current), **info}
            if relative != ".":
                continue
        if depth >= MAX_DEPTH:
            continue
        for name in _child_dirs(current):
            if _skip_dir(name):
                continue
            queue.append(
                (current / name, _relative_child(relative, name), depth + 1)
            )
    return None



def check_paths(root: Path, values: Sequence[Any]) -> dict[str, Any]:
    """Check user-typed project-relative paths against the real filesystem.

    Invalid syntax is reported per entry instead of failing the batch: the
    dialog shows the message under the offending row.
    """
    base = root.resolve()
    results: list[dict[str, Any]] = []
    for index, value in enumerate(values):
        if not isinstance(value, str):
            results.append(
                {
                    "path": "",
                    "exists": False,
                    "isDir": False,
                    "error": "路径必须是字符串",
                }
            )
            continue
        text = value.strip()
        if not text:
            # Empty rows are legitimate while editing; nothing to check yet.
            continue
        try:
            relative = normalize_root_path(text, f"paths[{index}]")
        except ProjectFileV2Error as exc:
            # "paths[2] 不能包含 .." → "不能包含 .."：行号已经由结果顺序表达。
            message = exc.message
            prefix = f"paths[{index}] "
            if message.startswith(prefix):
                message = message[len(prefix) :]
            results.append(
                {"path": text, "exists": False, "isDir": False, "error": message}
            )
            continue
        target = (base / relative).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            results.append(
                {
                    "path": relative,
                    "exists": False,
                    "isDir": False,
                    "error": "越出项目根",
                }
            )
            continue
        exists = target.exists()
        if exists and _inside_nested_engine(base, relative):
            results.append(
                {
                    "path": relative,
                    "exists": True,
                    "isDir": target.is_dir(),
                    "error": "在项目内的引擎目录里（引擎只读），请选项目自己的目录",
                }
            )
            continue
        results.append(
            {
                "path": relative,
                "exists": exists,
                "isDir": exists and target.is_dir(),
                "error": None,
            }
        )
    return {"schemaVersion": 2, "root": str(base), "results": results}
