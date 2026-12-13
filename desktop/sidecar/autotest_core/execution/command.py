"""Build the OS command for a run (design doc 5.4 / 7.3).

The manifest declares *what* to run; this module turns it into an argv list:

* ``execution.argv`` may use ``{resultsDir}``, ``{projectRoot}`` and
  ``{python}`` (the project engine's interpreter, see ``engines.toolchain``);
* ``execution.targets.argv`` may use ``{target}`` (repeat the group per target)
  or ``{targets}`` (join with ``targets.join``);
* filter groups may use ``{value}``;
* no shell is involved. On Windows a ``.cmd``/``.bat`` executable is the one
  exception: it is launched through ``cmd.exe /d /s /c`` and user-supplied
  values are rejected if they contain cmd metacharacters.
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..engines.manifest import EngineManifest
from ..engines.toolchain import python_executable

__all__ = [
    "CommandError",
    "CommandPlan",
    "build_command",
    "merge_env",
    "quote_windows_arg",
]

_PLACEHOLDER = re.compile(r"\{([A-Za-z0-9_]+)\}")
_CMD_BATCH_SUFFIXES = (".cmd", ".bat")
_CMD_METACHARS = frozenset("&|<>^%\r\n")

#: Environment keys kept from the host process. Without these a run cannot
#: find its own tools; everything else is opt-in through the manifest so a
#: test process does not inherit unrelated secrets by accident.
ENV_WHITELIST = (
    "PATH",
    "PATHEXT",
    "COMSPEC",
    "SYSTEMROOT",
    "WINDIR",
    "SYSTEMDRIVE",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "TZ",
)
ENV_PREFIXES = (
    "PYTHON",
    "JAVA_HOME",
    "GO",
    "GIT_",
    "NODE_",
    "NPM_",
    "RUSTUP",
    "CARGO_",
    "MAVEN_",
    "GRADLE_",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
)


class CommandError(RuntimeError):
    """A command cannot be composed from the manifest and the user's choice."""

    def __init__(self, message: str, *, code: str = "E_ENGINE_SCHEMA") -> None:
        super().__init__(message)
        self.message = message
        self.code = code

    def as_data(self) -> dict[str, Any]:
        return {"code": self.code, "stage": "command", "message": self.message}


@dataclass(frozen=True)
class CommandPlan:
    """A ready-to-spawn command (no shell)."""

    argv: tuple[str, ...]
    cwd: Path
    results_dir: Path | None
    shell_wrapped: bool = False
    env: Mapping[str, str] | None = None
    #: Windows batch files need a pre-quoted command line: passing embedded
    #: quotes through an argv list would be escaped by ``list2cmdline``.
    command_line: str | None = None

    def describe(self) -> dict[str, Any]:
        return {
            "argv": list(self.argv),
            "cwd": str(self.cwd),
            "resultsDir": str(self.results_dir) if self.results_dir is not None else None,
            "shellWrapped": self.shell_wrapped,
        }


def _fail(message: str, *, code: str = "E_ENGINE_SCHEMA") -> None:
    raise CommandError(message, code=code)


def build_command(
    manifest: EngineManifest,
    project_root: str | Path,
    *,
    targets: Sequence[str] = (),
    filters: Mapping[str, str | Sequence[str]] | None = None,
    env: str | None = None,
    results_dir: str | Path | None = None,
    python: str | None = None,
) -> CommandPlan:
    """Compose the argv for one run.

    ``targets`` are project-relative POSIX paths for ``targets.mode: file`` and
    opaque ``Case.runTarget`` values for ``mode: case``.
    """
    execution = manifest.execution
    if execution.mode != "command":
        _fail(
            f"引擎执行模式为 {execution.mode}，不能直接运行命令",
            code="E_UNSUPPORTED",
        )
    root = Path(project_root).resolve()
    cwd = (root / execution.cwd).resolve()
    if not _is_within(cwd, root):
        _fail("execution.cwd 超出项目根", code="E_OUTSIDE_ROOT")

    effective_results = (
        Path(results_dir).resolve()
        if results_dir is not None
        else manifest.results_dir(root)
    )
    native_root = str(root)
    if effective_results is None and any("{resultsDir}" in item for item in execution.argv):
        _fail("execution.argv 使用了 {resultsDir}，但清单没有声明 execution.results")
    results_token = (
        _relative_native(effective_results, cwd)
        if effective_results is not None
        else ""
    )
    base_values = {
        "resultsDir": results_token,
        "projectRoot": native_root,
        "python": python or python_executable(root, engine_root=manifest.root),
    }
    argv: list[str] = [_render(item, base_values, "execution.argv") for item in execution.argv]

    dynamic_values: list[str] = []
    selected = [target for target in targets if target]
    spec = execution.targets
    if spec is None:
        if selected:
            _fail(
                "引擎未声明 execution.targets，不能按目标运行",
                code="E_UNSUPPORTED",
            )
    else:
        if not selected:
            selected = list(spec.default)
        if selected:
            if spec.mode == "file":
                selected = [
                    _target_path(target, cwd, root, index)
                    for index, target in enumerate(selected)
                ]
            else:
                for index, target in enumerate(selected):
                    if not target.strip():
                        _fail(f"targets[{index}] 不能为空", code="E_SCHEMA")
            dynamic_values.extend(selected)
            uses_single = any("{target}" in item for item in spec.argv)
            uses_plural = any("{targets}" in item for item in spec.argv)
            if uses_single and uses_plural:
                _fail(
                    "execution.targets.argv 不能同时使用 {target} 和 {targets}",
                )
            if uses_single:
                for target in selected:
                    argv.extend(
                        _render(item, {"target": target}, "execution.targets.argv")
                        for item in spec.argv
                    )
            else:
                joined = spec.join.join(selected)
                argv.extend(
                    _render(item, {"targets": joined}, "execution.targets.argv")
                    for item in spec.argv
                )

    filter_values = _normalize_filters(filters)
    declared = {item.name: item for item in execution.filters}
    for name in filter_values:
        if name not in declared:
            _fail(
                f"引擎不支持过滤器 {name}",
                code="E_UNSUPPORTED_FILTER",
            )
    for name, item in declared.items():
        value = filter_values.get(name)
        if not value:
            continue
        for single in value:
            dynamic_values.append(single)
            argv.extend(
                _render(arg, {"value": single}, f"execution.filters.{name}")
                for arg in item.argv
            )

    if env:
        dynamic_values.append(env)
        argv.extend(
            _render(arg, {"value": env}, "execution.env.argv")
            for arg in execution.env.argv
        )

    if not argv:
        _fail("命令为空：清单声明的 argv 与目标组合后没有任何参数")

    resolved, wrapped = resolve_command(argv, cwd)
    command_line: str | None = None
    if wrapped:
        for dynamic in dynamic_values:
            _reject_cmd_metachars(dynamic)
        resolved, command_line = _wrap_cmd(resolved)

    return CommandPlan(
        argv=tuple(resolved),
        cwd=cwd,
        results_dir=effective_results,
        shell_wrapped=wrapped,
        env=merge_env(runtime_env=manifest.runtime.env),
        command_line=command_line,
    )


def _normalize_filters(
    filters: Mapping[str, str | Sequence[str]] | None,
) -> dict[str, tuple[str, ...]]:
    result: dict[str, tuple[str, ...]] = {}
    for name, value in (filters or {}).items():
        if isinstance(value, str):
            result[name] = (value,)
        else:
            result[name] = tuple(str(item) for item in value if str(item))
    return result


def _render(token: str, values: Mapping[str, str], field_name: str) -> str:
    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            _fail(f"{field_name} 残留未知占位符 {{{key}}}")
        return values[key]

    rendered = _PLACEHOLDER.sub(replace, token)
    if "{" in rendered or "}" in rendered:
        _fail(f"{field_name} 含有未闭合的占位符")
    return rendered


def _target_path(target: str, cwd: Path, root: Path, index: int) -> str:
    """Turn a project-relative POSIX target into a path relative to cwd."""
    if "\\" in target or target.startswith("/") or re.match(r"^[a-zA-Z]:", target):
        _fail(f"targets[{index}] 必须是项目相对 POSIX 路径", code="E_SCHEMA")
    if ".." in target.split("/"):
        _fail(f"targets[{index}] 不能包含 ..", code="E_OUTSIDE_ROOT")
    absolute = (root / target).resolve()
    if not _is_within(absolute, root):
        _fail(f"targets[{index}] 超出项目根", code="E_OUTSIDE_ROOT")
    return _relative_native(absolute, cwd)


def _relative_native(path: Path, base: Path) -> str:
    try:
        relative = os.path.relpath(path, base)
    except ValueError:
        relative = str(path)
    return relative.replace("/", os.sep)


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# Executable resolution and Windows batch wrapping
# ---------------------------------------------------------------------------


def resolve_command(argv: Sequence[str], cwd: Path) -> tuple[list[str], bool]:
    """Resolve ``argv[0]`` and report whether it is a Windows batch file.

    A missing executable is left untouched: preflight reports it with a better
    message, and a command may legitimately be found later through PATH.
    """
    if not argv:
        _fail("命令为空")
    first = argv[0]
    resolved = _resolve_executable(first, cwd)
    if resolved is None:
        return list(argv), False
    wrapped = resolved.suffix.lower() in _CMD_BATCH_SUFFIXES
    return [str(resolved), *argv[1:]], wrapped


def _resolve_executable(name: str, cwd: Path) -> Path | None:
    if not name:
        return None
    if os.path.isabs(name) or "/" in name or "\\" in name:
        candidate = Path(name)
        if not candidate.is_absolute():
            candidate = cwd / candidate
        return candidate.resolve() if candidate.is_file() else None
    local = (cwd / name).resolve()
    if local.is_file():
        return local
    if os.name == "nt":
        # ``tool`` next to the manifest is a common Windows layout; ``which``
        # only searches PATH, so try PATHEXT in the working directory first.
        for suffix in _pathext():
            candidate = (cwd / f"{name}{suffix}").resolve()
            if candidate.is_file():
                return candidate
    found = shutil.which(name)
    return Path(found).resolve() if found else None


def _pathext() -> tuple[str, ...]:
    raw = os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD"
    return tuple(
        item.strip().lower()
        for item in raw.split(";")
        if item.strip()
    )


def _wrap_cmd(argv: Sequence[str]) -> tuple[list[str], str]:
    comspec = os.environ.get("COMSPEC") or "cmd.exe"
    inner = " ".join(quote_windows_arg(arg) for arg in argv)
    # ``cmd /d /s /c`` strips exactly one pair of outer quotes. The outer pair
    # keeps the inner quotes of a spaced executable path; passing this as one
    # string to CreateProcess preserves them (an argv list would escape them).
    command_line = f'{quote_windows_arg(comspec)} /d /s /c "{inner}"'
    return [comspec, "/d", "/s", "/c", inner], command_line


def quote_windows_arg(arg: str) -> str:
    if not arg:
        return '""'
    if not re.search(r'[\s"&|<>^]', arg):
        return arg
    # Inside double quotes cmd treats & | < > ^ literally. A literal quote is
    # rare in argv values; escape it rather than dropping the argument.
    return '"' + arg.replace('"', '\\"') + '"'


def _reject_cmd_metachars(value: str) -> None:
    bad = sorted({char for char in value if char in _CMD_METACHARS})
    if bad:
        printable = " ".join(repr(char) for char in bad)
        raise CommandError(
            f"参数包含 Windows 命令元字符（{printable}），已拒绝",
            code="E_SCHEMA",
        )


# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------


def merge_env(
    *,
    base: Mapping[str, str] | None = None,
    runtime_env: Mapping[str, str] | None = None,
    extra: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Merge environment layers with a whitelist and an appended ``PATH``.

    Order: host whitelist → ``runtime.env`` → ``extra``. ``PATH`` is appended,
    never replaced: a manifest that adds a tool directory must not hide the
    system compiler.
    """
    source = os.environ if base is None else base
    merged: dict[str, str] = {}
    for key, value in source.items():
        if _keep_env(key):
            merged[key] = value
    for layer in (runtime_env, extra):
        for key, value in (layer or {}).items():
            if key.upper() == "PATH":
                merged["PATH"] = _append_path(merged.get("PATH", ""), value)
            else:
                merged[key] = value
    return merged


def _keep_env(key: str) -> bool:
    upper = key.upper()
    return upper in ENV_WHITELIST or any(upper.startswith(prefix.upper()) for prefix in ENV_PREFIXES)


def _append_path(current: str, extra: str) -> str:
    if not current:
        return extra
    if not extra:
        return current
    return current + os.pathsep + extra
