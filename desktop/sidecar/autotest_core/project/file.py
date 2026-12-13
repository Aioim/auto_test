"""Project descriptor v2 (``.autotest/autotest.project.yaml``).

The file is **generated from the project configuration**, not hand-written: the
configuration (engine id + roots) lives in the app-data store
(:mod:`autotest_core.project.config`), and every save/open regenerates this
descriptor inside ``<project>/.autotest/``.

Two consequences are deliberate:

* the roots come from what the user configured, **not** from the engine's
  directory conventions -- an engine's own layout says nothing about where a
  project keeps its tests or data;
* the local ``.autotest/`` directory is already excluded from scanning, from the
  write boundary and from Git, so a generated descriptor can never be mistaken
  for test data nor edited through ``fs.writeText``.

A descriptor at the project root (the previous location) is **never read**; it is
reported as ignored so a stale file cannot silently keep applying.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..engines import yaml_min
from ..services.atomic import atomic_write_text

__all__ = [
    "PROJECT_DIR",
    "PROJECT_FILE",
    "PROJECT_RELATIVE",
    "ProjectFileV2",
    "ProjectFileV2Error",
    "ProjectRootV2",
    "legacy_project_file_path",
    "load_project_file_v2",
    "normalize_engine_id",
    "normalize_root_path",
    "normalize_roots",
    "parse_engine",
    "parse_project_file_v2",
    "project_file_path",
    "render_project_file_v2",
    "write_project_file_v2",
]

PROJECT_DIR = ".autotest"
PROJECT_FILE = "autotest.project.yaml"
#: Project-relative POSIX form, used by messages and by the UI.
PROJECT_RELATIVE = f"{PROJECT_DIR}/{PROJECT_FILE}"

SCHEMA_VERSION = 2
ROOT_KINDS = frozenset({"code", "testCase", "testData"})

#: Written at the top of every generated descriptor. ``yaml_min`` drops comments,
#: so the banner costs nothing at parse time.
BANNER = (
    "# 此文件由「项目配置」自动生成，请勿手工编辑：下次保存或打开项目会覆盖。\n"
    "# 修改入口：桌面端「项目配置」页（引擎 + 根）→ 保存。\n"
)

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")
_ROOT_ID_RE = re.compile(r"^[a-z][a-z0-9._-]{0,31}$")
_DRIVE_RE = re.compile(r"^[a-zA-Z]:")

_TOP_KEYS = frozenset({"schemaVersion", "engine", "roots"})
_ENGINE_KEYS = frozenset({"id"})
_ROOT_KEYS = frozenset({"id", "kind", "path"})


class ProjectFileV2Error(ValueError):
    """The project descriptor is missing, malformed or still v1."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "E_PROJECT_INVALID",
        path: Path | None = None,
        field_name: str | None = None,
    ) -> None:
        self.message = message
        self.code = code
        self.path = path
        self.field_name = field_name
        super().__init__(message)

    def as_data(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "stage": "project-file",
            "message": self.message,
            "detail": str(self.path) if self.path else None,
            **({"field": self.field_name} if self.field_name else {}),
        }


@dataclass(frozen=True)
class ProjectRootV2:
    id: str
    kind: str
    path: str

    def describe(self) -> dict[str, str]:
        return {"id": self.id, "kind": self.kind, "path": self.path}


@dataclass(frozen=True)
class ProjectFileV2:
    path: Path
    engine_id: str | None
    roots: tuple[ProjectRootV2, ...]

    @property
    def directory(self) -> Path:
        """``<project>/.autotest`` -- where the generated file lives."""
        return self.path.parent

    @property
    def root(self) -> Path:
        """The project directory (two levels above the generated file)."""
        return self.path.parent.parent

    def describe(self) -> dict[str, Any]:
        return {
            "schemaVersion": SCHEMA_VERSION,
            "path": str(self.path),
            "relative": PROJECT_RELATIVE,
            "engine": {"id": self.engine_id} if self.engine_id else None,
            "roots": [root.describe() for root in self.roots],
        }


def project_file_path(project_root: str | Path) -> Path:
    """``<project>/.autotest/autotest.project.yaml``."""
    return Path(project_root) / PROJECT_DIR / PROJECT_FILE


def legacy_project_file_path(project_root: str | Path) -> Path:
    """The pre-``.autotest`` location; read nothing, only reported as ignored."""
    return Path(project_root) / PROJECT_FILE


def render_project_file_v2(
    roots: Sequence[ProjectRootV2],
    *,
    engine_id: str | None = None,
) -> str:
    lines = [BANNER.rstrip("\n"), "schemaVersion: 2"]
    if engine_id:
        lines.append(f'engine: {{ id: "{engine_id}" }}')
    if roots:
        lines.append("roots:")
        for root in roots:
            lines.append(
                f'  - {{ id: "{root.id}", kind: "{root.kind}", path: "{root.path}" }}'
            )
    return "\n".join(lines) + "\n"


def write_project_file_v2(
    project_root: str | Path,
    roots: Sequence[ProjectRootV2],
    *,
    engine_id: str | None = None,
) -> Path:
    """Regenerate the descriptor; an identical file is left untouched.

    Keeping the mtime stable matters: the workspace watcher treats a changed
    file as news, and opening the same project twice must not rescan the tree.
    """
    target = project_file_path(project_root)
    text = render_project_file_v2(roots, engine_id=engine_id)
    if target.is_file():
        try:
            if target.read_text(encoding="utf-8") == text:
                return target
        except OSError:
            pass
    atomic_write_text(target, text)
    return target


def load_project_file_v2(project_root: str | Path) -> ProjectFileV2 | None:
    path = project_file_path(project_root)
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise ProjectFileV2Error(f"项目文件读取失败：{error}", path=path) from error
    return parse_project_file_v2(text, path)


def parse_project_file_v2(text: str, path: Path) -> ProjectFileV2:
    try:
        raw = yaml_min.loads(text)
    except yaml_min.YamlError as error:
        raise ProjectFileV2Error(
            f"项目文件不是合法的 YAML：{error}", path=path
        ) from error
    if raw is None:
        raise ProjectFileV2Error("项目文件为空", path=path)
    if not isinstance(raw, Mapping):
        raise ProjectFileV2Error("项目文件必须是映射", path=path)
    unknown = sorted(set(raw) - _TOP_KEYS)
    if unknown:
        raise ProjectFileV2Error(
            f"项目文件包含未知字段：{', '.join(unknown)}",
            path=path,
            field_name=unknown[0],
        )
    schema = raw.get("schemaVersion")
    if schema == 1:
        raise ProjectFileV2Error(
            "项目文件仍是 v1，请用 v2 格式重建",
            code="E_SCHEMA_V2_REQUIRED",
            path=path,
            field_name="schemaVersion",
        )
    if schema != SCHEMA_VERSION:
        raise ProjectFileV2Error(
            f"项目文件 schemaVersion 必须为 {SCHEMA_VERSION}",
            path=path,
            field_name="schemaVersion",
        )
    engine_id = parse_engine(raw.get("engine"), path=path)
    roots = normalize_roots(raw.get("roots"), path=path)
    return ProjectFileV2(path=path, engine_id=engine_id, roots=roots)


def parse_engine(value: Any, *, path: Path | None = None) -> str | None:
    """Validate an ``engine: {id}`` mapping (project file form)."""
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ProjectFileV2Error("engine 必须是对象", path=path, field_name="engine")
    unknown = sorted(set(value) - _ENGINE_KEYS)
    if unknown:
        raise ProjectFileV2Error(
            f"engine 包含未知字段：{', '.join(unknown)}",
            path=path,
            field_name=f"engine.{unknown[0]}",
        )
    return normalize_engine_id(value.get("id"), path=path)


def normalize_engine_id(value: Any, *, path: Path | None = None) -> str | None:
    """Validate a bare engine id (project configuration / IPC payload)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ProjectFileV2Error("engine.id 非法", path=path, field_name="engine.id")
    text = value.strip()
    if not text:
        return None
    if not _ID_RE.match(text):
        raise ProjectFileV2Error("engine.id 非法", path=path, field_name="engine.id")
    return text


def normalize_roots(
    value: Any,
    *,
    path: Path | None = None,
    field: str = "roots",
) -> tuple[ProjectRootV2, ...]:
    """Validate a raw roots list (project file or IPC payload) into roots.

    One implementation for both entries: a root the page sends is accepted only
    if the file parser would accept the same line, so saving can never produce a
    descriptor that fails to load.
    """
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ProjectFileV2Error(f"{field} 必须是数组", path=path, field_name=field)
    roots: list[ProjectRootV2] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        item_field = f"{field}[{index}]"
        if not isinstance(item, Mapping):
            raise ProjectFileV2Error(
                f"{item_field} 必须是对象", path=path, field_name=item_field
            )
        unknown = sorted(set(item) - _ROOT_KEYS)
        if unknown:
            raise ProjectFileV2Error(
                f"{item_field} 包含未知字段：{', '.join(unknown)}",
                path=path,
                field_name=f"{item_field}.{unknown[0]}",
            )
        root_id = item.get("id")
        if not isinstance(root_id, str) or not _ROOT_ID_RE.match(root_id):
            raise ProjectFileV2Error(
                f"{item_field}.id 非法",
                path=path,
                field_name=f"{item_field}.id",
            )
        if root_id in seen:
            raise ProjectFileV2Error(
                f"根 id 重复：{root_id}",
                path=path,
                field_name=f"{item_field}.id",
            )
        seen.add(root_id)
        kind = item.get("kind")
        if kind not in ROOT_KINDS:
            raise ProjectFileV2Error(
                f"{item_field}.kind 非法：{kind!r}",
                path=path,
                field_name=f"{item_field}.kind",
            )
        root_path = normalize_root_path(item.get("path"), f"{item_field}.path", path)
        roots.append(ProjectRootV2(id=root_id, kind=kind, path=root_path))
    return tuple(roots)


def normalize_root_path(value: Any, field: str, path: Path | None = None) -> str:
    """Validate one project-relative POSIX path and return its canonical form."""
    if not isinstance(value, str) or not value.strip():
        raise ProjectFileV2Error(f"{field} 必须是非空字符串", path=path, field_name=field)
    text = value.strip()
    if "\\" in text:
        raise ProjectFileV2Error(
            f"{field} 必须使用 POSIX 分隔符 /", path=path, field_name=field
        )
    if text.startswith("/") or _DRIVE_RE.match(text):
        raise ProjectFileV2Error(
            f"{field} 必须是项目相对路径", path=path, field_name=field
        )
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise ProjectFileV2Error(f"{field} 不能包含 ..", path=path, field_name=field)
    return "/".join(parts) or "."
