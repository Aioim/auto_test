"""Read the project's pytest configuration without importing project code.

The host never edits a project's pytest config; it only needs two facts:

* is there a pytest config at all (the opener/detector already looks for one);
* does ``addopts`` already declare ``--junitxml``?

The second matters because ``run.start`` appends ``--junitxml=<app path>``, and
pytest's argparse keeps the **last** value. The app's path wins when *we* run
pytest, while the user's own terminal/CI invocation keeps their path. That is
deliberate, but silent override is not: ``project.validate`` and
``project.open`` surface it.

Parsing stays textual (configparser / tomllib) and bounded; nothing here runs
pytest or executes project code.
"""

from __future__ import annotations

import configparser
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

__all__ = ["PytestConfig", "junitxml_conflict", "read_pytest_config"]

_MAX_BYTES = 256_000

#: ``--junitxml=path`` or ``--junitxml path``; quoted paths are unwrapped.
_JUNITXML_RE = re.compile(
    r"--junitxml(?:=|\s+)(?P<value>\"[^\"]+\"|'[^']+'|[^\s\"']+)"
)


@dataclass(frozen=True)
class PytestConfig:
    path: Path
    addopts: str
    #: The value declared in ``addopts``, or ``None`` when it is not there.
    junitxml: str | None


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:_MAX_BYTES]
    except OSError:
        return None


def _ini_addopts(path: Path, section: str) -> str | None:
    text = _read_text(path)
    if text is None:
        return None
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(text)
    except configparser.Error:
        return None
    if not parser.has_section(section):
        return None
    return parser.get(section, "addopts", fallback="") or ""


def _toml_addopts(path: Path) -> str | None:
    text = _read_text(path)
    if text is None:
        return None
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None
    section = data.get("tool", {}).get("pytest", {}).get("ini_options")
    if not isinstance(section, dict):
        return None
    value = section.get("addopts", "")
    if isinstance(value, list):
        return " ".join(str(item) for item in value)
    return str(value or "")


def _junitxml_value(addopts: str) -> str | None:
    match = _JUNITXML_RE.search(addopts)
    if match is None:
        return None
    value = match.group("value").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return value or None


def read_pytest_config(root: str | Path) -> PytestConfig | None:
    """The active pytest config, in pytest's own precedence order.

    ``pytest.ini`` -> ``pyproject.toml`` (only with ``[tool.pytest.ini_options]``)
    -> ``tox.ini`` -> ``setup.cfg`` (both ``[tool:pytest]``).
    """
    base = Path(root)
    candidates: list[tuple[Path, str | None]] = [
        (base / "pytest.ini", "pytest"),
        (base / "pyproject.toml", None),
        (base / "tox.ini", "tool:pytest"),
        (base / "setup.cfg", "tool:pytest"),
    ]
    for path, section in candidates:
        if not path.is_file():
            continue
        addopts = (
            _toml_addopts(path) if section is None else _ini_addopts(path, section)
        )
        if addopts is None:
            continue
        return PytestConfig(
            path=path,
            addopts=addopts.strip(),
            junitxml=_junitxml_value(addopts),
        )
    return None


def junitxml_conflict(root: str | Path) -> PytestConfig | None:
    """The pytest config when its ``addopts`` already sets ``--junitxml``."""
    config = read_pytest_config(root)
    if config is None or not config.junitxml:
        return None
    return config
