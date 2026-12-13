"""Runtime tool preflight for v2 manifests.

The manifest declares tools with ``probe`` and optional ``minVersion``. The
check runs before an Analyzer/Executor is spawned; a missing or too-old tool is
``E_TOOLCHAIN``, not a crash deep inside a run.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = ["ToolCheck", "check_tools", "failed_tools"]

_VERSION_RE = re.compile(r"(\d+)(?:\.(\d+))?")
_CREATE_NO_WINDOW = 0x0800_0000


@dataclass(frozen=True)
class ToolCheck:
    name: str
    ok: bool
    message: str
    detail: str | None = None
    version: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": f"tool:{self.name}",
            "ok": self.ok,
            "message": self.message,
            "detail": self.detail,
        }


def check_tools(
    manifest: Any,
    *,
    timeout: float = 8.0,
    project_root: str | Path | None = None,
    python: str | None = None,
) -> tuple[ToolCheck, ...]:
    """Probe every declared tool; ``{python}`` resolves like a run would."""
    from .toolchain import python_executable

    resolved = python or python_executable(
        project_root, engine_root=getattr(manifest, "root", None)
    )
    checks: list[ToolCheck] = []
    for tool in manifest.runtime.tools:
        checks.append(_check(tool, timeout=timeout, python=resolved))
    return tuple(checks)


def failed_tools(checks: tuple[ToolCheck, ...] | list[ToolCheck]) -> list[ToolCheck]:
    return [check for check in checks if not check.ok]


def _check(tool: Any, *, timeout: float, python: str) -> ToolCheck:
    if not tool.probe:
        return ToolCheck(tool.name, False, f"{tool.name} 没有 probe", "probe 为空")
    probe = [item.replace("{python}", python) for item in tool.probe]
    executable = probe[0]
    found = shutil.which(executable)
    if found is None and Path(executable).is_file():
        found = str(Path(executable).resolve())
    if found is None:
        if Path(executable).is_absolute():
            return ToolCheck(
                tool.name, False, f"{tool.name} 解释器路径不存在", executable
            )
        return ToolCheck(tool.name, False, f"缺少 {tool.name}（不在 PATH 中）", executable)
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = _CREATE_NO_WINDOW
    try:
        completed = subprocess.run(
            probe,
            # The sidecar's stdin is the NDJSON protocol pipe. A probe must not
            # inherit it: with a reader thread blocked on that pipe, the child
            # waits on the inherited handle and the probe times out.
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            **kwargs,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return ToolCheck(tool.name, False, f"{tool.name} 无法执行", str(error))
    output = f"{completed.stdout}\n{completed.stderr}"
    if completed.returncode not in (0, 1):
        return ToolCheck(
            tool.name,
            False,
            f"{tool.name} 探针退出码 {completed.returncode}",
            output.strip()[:500],
            found,
        )
    version = _parse_version(output)
    if tool.min_version:
        if version is None:
            return ToolCheck(
                tool.name,
                False,
                f"{tool.name} 版本无法识别（要求 ≥ {tool.min_version}）",
                output.strip()[:500],
                found,
            )
        if _tuple(version) < _tuple(tool.min_version):
            return ToolCheck(
                tool.name,
                False,
                f"{tool.name} {version} < {tool.min_version}",
                found,
                version,
            )
    return ToolCheck(
        tool.name,
        True,
        f"{tool.name} {version or ''}".strip(),
        found,
        version,
    )


def _parse_version(text: str) -> str | None:
    match = _VERSION_RE.search(text)
    if match is None:
        return None
    return match.group(1) + (f".{match.group(2)}" if match.group(2) else ".0")


def _tuple(value: str) -> tuple[int, int]:
    parts = value.split(".")
    numbers = []
    for part in parts[:2]:
        try:
            numbers.append(int(part))
        except ValueError:
            numbers.append(0)
    while len(numbers) < 2:
        numbers.append(0)
    return numbers[0], numbers[1]
