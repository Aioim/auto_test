"""Locate the interpreter behind the manifest's ``{python}`` token.

Two layers live here:

* **resolution** -- ``python_executable`` picks the interpreter a run/adapter
  will use, in a fixed order: the project's saved choice, ``AUTOTEST_PYTHON``,
  the project's virtualenv, the engine's virtualenv, the sidecar's own
  interpreter, then ``PATH``. It never fails: the last fallback is the bare
  name, so a missing interpreter surfaces as a normal preflight error.
* **detection** -- ``detect_pythons`` probes the candidates (``--version`` plus
  ``import pytest``) so the UI can show *which* interpreter was found, with
  evidence, and let the user override it per project. Probing is explicit (a
  button in「项目配置」), never on project open.

A machine-specific path cannot live in the engine manifest (it is shared), so
the per-project choice is stored next to the project configuration in app data.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "PythonCandidate",
    "candidate_pythons",
    "detect_pythons",
    "discovered_pythons",
    "probe_python",
    "project_python",
    "python_executable",
    "venv_python",
]

_WINDOWS = os.name == "nt"
_CREATE_NO_WINDOW = 0x0800_0000
#: Manager discovery spawns `poetry`/`pyenv`; bounded so detection stays snappy.
MANAGER_TIMEOUT = 2.5
#: One subprocess reports both facts; ``pytest`` is optional (a project may not
#: have installed it yet), so the script prints ``-`` instead of failing.
_PROBE = (
    "import sys, importlib.util as u; "
    "print(sys.version.split()[0]); "
    "print(__import__('pytest').__version__ if u.find_spec('pytest') else '-')"
)
#: Per-candidate probe timeout; the whole detection stops after the budget.
PROBE_TIMEOUT = 4.0
DETECT_BUDGET = 10.0

#: Virtualenv directory names, in preference order.
VENV_DIRS: tuple[str, ...] = (".venv", "venv", "env")


@dataclass(frozen=True)
class PythonCandidate:
    path: str
    source: str


def _python_in(directory: str | Path) -> Path | None:
    """The interpreter inside an environment directory."""
    base = Path(directory)
    candidates = (
        (base / "Scripts" / "python.exe", base / "bin" / "python")
        if _WINDOWS
        else (base / "bin" / "python",)
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def venv_python(root: str | Path | None, *, name: str = ".venv") -> Path | None:
    """The interpreter inside ``root/<name>`` (``.venv`` by default)."""
    if root is None:
        return None
    return _python_in(Path(root) / name)


def _venv_candidates(
    root: str | Path | None, label: str
) -> list[PythonCandidate]:
    found: list[PythonCandidate] = []
    if root is None:
        return found
    for name in VENV_DIRS:
        python = venv_python(root, name=name)
        if python is not None:
            found.append(PythonCandidate(str(python), f"{label} {name}"))
    return found


def _run_quiet(
    command: list[str], cwd: str | Path, *, timeout: float = MANAGER_TIMEOUT
):
    """Run an environment manager; ``None`` when it is missing or too slow."""
    kwargs: dict[str, Any] = {}
    if _WINDOWS:
        kwargs["creationflags"] = _CREATE_NO_WINDOW
    try:
        return subprocess.run(
            command,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            **kwargs,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _pyproject_contains(root: Path, needle: str) -> bool:
    try:
        text = (root / "pyproject.toml").read_text(
            encoding="utf-8", errors="replace"
        )[:64_000]
    except OSError:
        return False
    return needle in text


def _poetry_python(root: Path) -> PythonCandidate | None:
    if not (
        (root / "poetry.lock").is_file()
        or _pyproject_contains(root, "[tool.poetry]")
    ):
        return None
    if shutil.which("poetry") is None:
        return None
    completed = _run_quiet(["poetry", "env", "info", "-p"], root)
    if completed is None or completed.returncode != 0:
        return None
    lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    if not lines:
        return None
    python = _python_in(lines[-1])
    return PythonCandidate(str(python), "poetry 环境") if python else None


def _pyenv_python(root: Path) -> PythonCandidate | None:
    if not (root / ".python-version").is_file():
        return None
    if shutil.which("pyenv") is None:
        return None
    completed = _run_quiet(["pyenv", "which", "python"], root)
    if completed is None or completed.returncode != 0:
        return None
    lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    if not lines:
        return None
    path = Path(lines[-1])
    return PythonCandidate(str(path), "pyenv") if path.is_file() else None


def _conda_candidates(root: Path) -> list[PythonCandidate]:
    found: list[PythonCandidate] = []
    envs: list[tuple[Path, str]] = []
    prefix = os.environ.get("CONDA_PREFIX")
    if prefix:
        envs.append((Path(prefix), "conda 环境（CONDA_PREFIX）"))
    if (root / "conda-meta").is_dir():
        envs.append((root, "conda 环境"))
    for directory, label in envs:
        python = _python_in(directory)
        if python is not None:
            found.append(PythonCandidate(str(python), label))
    return found


def discovered_pythons(root: str | Path | None) -> list[PythonCandidate]:
    """Environments managed *outside* the project directory.

    These cost a subprocess (`poetry env info`, `pyenv which`), so they are only
    collected by explicit detection (`detect_pythons`), never by the automatic
    resolution used on open/run. A pick is saved per project.
    """
    if root is None:
        return []
    base = Path(root)
    found: list[PythonCandidate] = []
    poetry = _poetry_python(base)
    if poetry is not None:
        found.append(poetry)
    found.extend(_conda_candidates(base))
    pyenv = _pyenv_python(base)
    if pyenv is not None:
        found.append(pyenv)
    return found


def candidate_pythons(
    project_root: str | Path | None = None,
    *,
    engine_root: str | Path | None = None,
    override: str | None = None,
    discover: bool = False,
) -> list[PythonCandidate]:
    """Every plausible interpreter, in the order a run would try them.

    ``discover`` additionally asks poetry/pyenv/conda (subprocesses); it is only
    used by explicit detection, never by automatic resolution.
    """
    found: list[PythonCandidate] = []
    if override:
        found.append(PythonCandidate(str(override), "项目配置"))
    explicit = os.environ.get("AUTOTEST_PYTHON")
    if explicit:
        found.append(PythonCandidate(explicit, "AUTOTEST_PYTHON"))
    found.extend(_venv_candidates(project_root, "项目"))
    if engine_root is not None and str(engine_root) != str(project_root):
        found.extend(_venv_candidates(engine_root, "引擎"))
    if discover:
        found.extend(discovered_pythons(project_root))
    if not getattr(sys, "frozen", False) and _looks_like_python(sys.executable):
        found.append(PythonCandidate(sys.executable, "当前解释器"))
    for name in ("python", "py") if _WINDOWS else ("python3", "python"):
        executable = shutil.which(name)
        if executable:
            found.append(PythonCandidate(executable, "PATH"))
            break
    # Keep the first occurrence of a path; a later source is less specific.
    seen: set[str] = set()
    unique: list[PythonCandidate] = []
    for item in found:
        key = os.path.normcase(os.path.abspath(item.path))
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def python_executable(
    project_root: str | Path | None = None,
    *,
    engine_root: str | Path | None = None,
    override: str | None = None,
) -> str:
    """Best interpreter for a project/engine pair, in documented order."""
    candidates = candidate_pythons(
        project_root, engine_root=engine_root, override=override
    )
    return candidates[0].path if candidates else "python"


def project_python(
    project_configs: object,
    project_root: str | Path,
    *,
    engine_root: str | Path | None = None,
) -> str:
    """The interpreter for an open project, including its saved override."""
    config = None
    getter = getattr(project_configs, "get", None)
    if callable(getter):
        config = getter(project_root)
    override = getattr(config, "python", None) if config is not None else None
    return python_executable(project_root, engine_root=engine_root, override=override)


def probe_python(path: str, *, timeout: float = PROBE_TIMEOUT) -> dict[str, object]:
    """Run one interpreter and report its version and pytest availability."""
    kwargs: dict[str, Any] = {}
    if _WINDOWS:
        kwargs["creationflags"] = _CREATE_NO_WINDOW
    try:
        completed = subprocess.run(
            [path, "-c", _PROBE],
            # Never inherit the sidecar's stdin: it is the NDJSON protocol pipe,
            # and an inherited handle can leave the probe waiting until timeout.
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            **kwargs,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return {
            "path": path,
            "ok": False,
            "version": None,
            "pytest": None,
            "error": str(error),
        }
    lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    version = lines[0] if lines else None
    pytest_version = lines[1] if len(lines) > 1 and lines[1] != "-" else None
    ok = completed.returncode == 0 and bool(version)
    return {
        "path": path,
        "ok": ok,
        "version": version,
        "pytest": pytest_version,
        "error": None if ok else (completed.stderr.strip()[:400] or "无法启动"),
    }


def detect_pythons(
    project_root: str | Path | None = None,
    *,
    engine_root: str | Path | None = None,
    override: str | None = None,
    timeout: float = PROBE_TIMEOUT,
    budget: float = DETECT_BUDGET,
) -> list[dict[str, object]]:
    """Probe candidates until the budget runs out; order is preserved."""
    deadline = time.monotonic() + max(0.0, budget)
    results: list[dict[str, object]] = []
    for candidate in candidate_pythons(
        project_root,
        engine_root=engine_root,
        override=override,
        discover=True,
    ):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        probe = probe_python(candidate.path, timeout=min(timeout, remaining))
        probe["source"] = candidate.source
        results.append(probe)
    return results


def _looks_like_python(executable: str) -> bool:
    return Path(executable).name.lower().startswith("python")
