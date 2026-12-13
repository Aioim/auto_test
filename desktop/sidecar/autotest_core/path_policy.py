"""Path policy: the single read/write boundary of the sidecar.

Every project can declare several roots (``tests``, ``test_data``, maybe
``pages``), and each root has a kind. The engine package is a *read-only* extra
root. This module is the only place that turns a (root id, relative path) into
an absolute path, so every other service inherits the same containment rules:

* no absolute paths, drive letters, ``..`` or NUL;
* the resolved real path must stay inside the root (symlinks included);
* writes only land in a project root declared by ``authoring``;
* the engine package, ``.git``, ``.venv``, ``node_modules``, ``output`` and the
  cache directories are never writable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .project.file import ProjectRootV2

__all__ = [
    "ENGINE_ROOT_ID",
    "PathError",
    "PathPolicy",
    "ResolvedPath",
    "RootRule",
]

ENGINE_ROOT_ID = "engine"
MAX_PATH_LENGTH = 1024

_DRIVE_RE = re.compile(r"^[a-zA-Z]:")
#: Windows device names are special even with an extension (``aux.py`` opens the
#: device); a project path must never resolve to one.
_DEVICE_NAMES: frozenset[str] = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{index}" for index in range(1, 10)),
        *(f"lpt{index}" for index in range(1, 10)),
    }
)
#: Never writable, even inside an authoring root.
DENY_WRITE_PREFIXES: tuple[str, ...] = (
    ".git/",
    ".venv/",
    "node_modules/",
    "output/",
    "__pycache__/",
    ".pytest_cache/",
    ".autotest/",
    ".mypy_cache/",
    ".ruff_cache/",
)


def _check_component(part: str, original: str) -> None:
    """Reject names Windows normalizes behind our back.

    ``.git./config`` resolves to ``.git/config`` and ``x.py:stream`` writes an
    alternate data stream; both used to slip past the write boundary.
    """
    if ":" in part:
        raise PathError("E_INVALID_PATH", f"路径组件不能包含 ':'：{original!r}")
    if part.endswith((".", " ")):
        raise PathError("E_INVALID_PATH", f"路径组件不能以点或空格结尾：{original!r}")
    if part.split(".", 1)[0].strip().lower() in _DEVICE_NAMES:
        raise PathError("E_INVALID_PATH", f"路径不能使用 Windows 设备名：{original!r}")


def _canonical_relative(relative: str) -> str:
    """Lower-case path with trailing dots/spaces stripped per component."""
    return "/".join(part.rstrip(". ").lower() for part in relative.split("/"))


class PathError(ValueError):
    """A path is outside its root, malformed, or not writable."""

    def __init__(self, code: str, message: str, *, detail: str | None = None) -> None:
        self.code = code
        self.stage = "resolve"
        self.detail = detail
        super().__init__(message)

    def as_data(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "stage": self.stage,
            "message": str(self),
            "detail": self.detail,
        }


@dataclass(frozen=True)
class RootRule:
    id: str
    kind: str
    path: Path
    relative: str
    origin: str  # project | engine
    writable: bool

    def describe(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "path": str(self.path),
            "relative": self.relative,
            "origin": self.origin,
            "writable": self.writable,
        }


@dataclass(frozen=True)
class ResolvedPath:
    root_id: str
    path: Path
    relative: str
    kind: str
    origin: str

    @property
    def project_path(self) -> str:
        """Project-relative POSIX path (used as ``locator.file``).

        For the engine root this is the engine-relative path; callers that need
        a project path should only resolve project roots.
        """
        return self.relative


class PathPolicy:
    def __init__(self, project_root: Path, rules: list[RootRule]) -> None:
        self.project_root = project_root.resolve()
        self._rules = tuple(rules)
        self._by_id = {rule.id: rule for rule in self._rules}
        # Longest project-relative prefix wins, so a root at "." never shadows
        # a more specific "tests" root.
        self._prefixes = sorted(
            (rule for rule in self._rules if rule.origin == "project"),
            key=lambda rule: len(rule.relative),
            reverse=True,
        )

    @classmethod
    def build(
        cls,
        project_root: Path,
        *,
        engine_root: Path | None,
        project_roots: list[ProjectRootV2],
        authoring_kinds: set[str],
    ) -> PathPolicy:
        rules: list[RootRule] = []
        for root in project_roots:
            target = (project_root / root.path).resolve()
            rules.append(
                RootRule(
                    id=root.id,
                    kind=root.kind,
                    path=target,
                    relative=root.path if root.path != "." else "",
                    origin="project",
                    writable=root.kind in authoring_kinds,
                )
            )
        if engine_root is not None:
            if any(rule.id == ENGINE_ROOT_ID for rule in rules):
                raise PathError(
                    "E_ENGINE_PATH", f"项目根 id 不能是保留名 {ENGINE_ROOT_ID!r}"
                )
            rules.append(
                RootRule(
                    id=ENGINE_ROOT_ID,
                    kind="code",
                    path=engine_root.resolve(),
                    relative="",
                    origin="engine",
                    writable=False,
                )
            )
        return cls(project_root, rules)

    # -- reads ------------------------------------------------------------
    def rules(self) -> tuple[RootRule, ...]:
        return self._rules

    def project_rules(self) -> tuple[RootRule, ...]:
        return tuple(rule for rule in self._rules if rule.origin == "project")

    def engine_rule(self) -> RootRule | None:
        return self._by_id.get(ENGINE_ROOT_ID)

    def get(self, root_id: str) -> RootRule:
        rule = self._by_id.get(root_id)
        if rule is None:
            known = ", ".join(sorted(self._by_id)) or "（无）"
            raise PathError("E_INVALID_PATH", f"未知的根：{root_id}（可用：{known}）")
        return rule

    def root_kind(self, root_id: str) -> str | None:
        rule = self._by_id.get(root_id)
        return rule.kind if rule is not None else None

    def writable(self, root_id: str) -> bool:
        rule = self._by_id.get(root_id)
        return bool(rule is not None and rule.writable and rule.origin == "project")

    def resolve(self, root_id: str | None, path: str) -> ResolvedPath:
        """Resolve a read path.

        With ``root_id`` the path is root-relative. Without it the path is
        project-relative: the longest matching project root wins, and only if
        none matches is the engine package tried. Ambiguous matches are an
        error rather than a silent pick.
        """
        relative = _normalize(path)
        if root_id:
            return self._resolve_one(self.get(root_id), relative)

        matches: list[tuple[int, RootRule]] = []
        for rule in self._prefixes:
            stripped = _strip_prefix(relative, rule.relative)
            if stripped is not None:
                matches.append((len(rule.relative), rule))
        if matches:
            best_length = matches[0][0]
            best = [rule for length, rule in matches if length == best_length]
            if len(best) > 1:
                ids = ", ".join(sorted(rule.id for rule in best))
                raise PathError(
                    "E_INVALID_PATH",
                    f"路径 {path!r} 同时命中多个根（{ids}），请显式传入 rootId",
                )
            rule = best[0]
            stripped = _strip_prefix(relative, rule.relative)
            assert stripped is not None
            return self._resolve_one(rule, stripped)

        engine = self.engine_rule()
        if engine is not None:
            return self._resolve_one(engine, relative)

        known = ", ".join(sorted(self._by_id)) or "（无）"
        raise PathError(
            "E_OUTSIDE_ROOT",
            f"路径不在任何已声明的根内：{path!r}（可用根：{known}）",
        )

    # -- writes -----------------------------------------------------------
    def resolve_write(self, root_id: str | None, path: str) -> ResolvedPath:
        resolved = self.resolve(root_id, path)
        rule = self.get(resolved.root_id)
        if rule.origin != "project":
            raise PathError("E_READONLY", f"引擎包只读，不能写入：{path!r}")
        if not rule.writable:
            raise PathError(
                "E_NOT_AUTHORABLE",
                f"该根不允许写入：{rule.id}（kind={rule.kind}）",
            )
        lowered = _canonical_relative(resolved.relative)
        for prefix in DENY_WRITE_PREFIXES:
            if lowered == prefix.rstrip("/") or lowered.startswith(prefix):
                raise PathError("E_READONLY", f"该路径禁止写入：{resolved.relative}")
        # 引擎包可能就放在项目目录里（vendor/engine、CI 副本）。项目根
        # （常见的是 "."）会覆盖它，但引擎仍然只读：只对「引擎根严格位于项目
        # 根之下」生效——引擎仓库本身就是项目时（两者相等）照旧可写。
        engine = self.engine_rule()
        if engine is not None and engine.path != self.project_root:
            try:
                resolved.path.relative_to(engine.path)
            except ValueError:
                pass
            else:
                raise PathError("E_READONLY", f"引擎包只读，不能写入：{path!r}")
        return resolved

    # -- helpers ----------------------------------------------------------
    def contains(self, path: Path) -> bool:
        """True when ``path`` (absolute) is inside a declared root."""
        try:
            candidate = path.resolve()
        except OSError:
            return False
        for rule in self._rules:
            try:
                candidate.relative_to(rule.path)
            except ValueError:
                continue
            return True
        return False

    def project_relative(self, root_id: str, relative: str) -> str:
        rule = self.get(root_id)
        if rule.origin == "engine":
            return relative
        if rule.relative in ("", "."):
            return relative
        return f"{rule.relative}/{relative}"

    def describe(self) -> dict[str, Any]:
        return {
            "projectRoot": str(self.project_root),
            "roots": [rule.describe() for rule in self._rules],
        }

    # -- internals --------------------------------------------------------
    def _resolve_one(self, rule: RootRule, relative: str) -> ResolvedPath:
        if not relative or relative == ".":
            # The root itself: valid for ``fs.list``/``fs.stat``, never for a
            # write (a directory is not a file).
            return ResolvedPath(
                root_id=rule.id,
                path=rule.path,
                relative=".",
                kind=rule.kind,
                origin=rule.origin,
            )
        parts = [part for part in relative.split("/") if part not in ("", ".")]
        if not parts:
            raise PathError("E_INVALID_PATH", "路径不能为空")
        candidate = (rule.path / Path(*parts)).resolve()
        try:
            normalized = candidate.relative_to(rule.path)
        except ValueError as exc:
            raise PathError(
                "E_OUTSIDE_ROOT",
                f"路径越出根目录：{relative}",
                detail=str(exc),
            ) from exc
        return ResolvedPath(
            root_id=rule.id,
            path=candidate,
            relative=normalized.as_posix(),
            kind=rule.kind,
            origin=rule.origin,
        )


def _normalize(path: str) -> str:
    if not isinstance(path, str):
        raise PathError("E_INVALID_PATH", "路径必须是字符串")
    raw = path.replace("\\", "/").strip()
    if not raw:
        raise PathError("E_INVALID_PATH", "路径不能为空")
    if len(raw) > MAX_PATH_LENGTH:
        raise PathError("E_INVALID_PATH", f"路径超过 {MAX_PATH_LENGTH} 个字符")
    if "\x00" in raw:
        raise PathError("E_INVALID_PATH", "路径包含非法字符")
    if raw.startswith("/") or _DRIVE_RE.match(raw):
        raise PathError("E_OUTSIDE_ROOT", f"只接受相对路径：{path!r}")
    parts = raw.split("/")
    if any(part == ".." for part in parts):
        raise PathError("E_OUTSIDE_ROOT", f"路径不能越出根目录：{path!r}")
    for part in parts:
        if part in ("", "."):
            continue
        _check_component(part, path)
    return "/".join(part for part in parts if part not in ("", "."))


def _strip_prefix(relative: str, prefix: str) -> str | None:
    """Return the path below ``prefix``, or ``None`` when it is not inside."""
    if not prefix:
        return relative
    if relative == prefix:
        return ""
    if relative.startswith(prefix + "/"):
        return relative[len(prefix) + 1 :]
    return None
