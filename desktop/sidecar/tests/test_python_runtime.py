"""Per-project Python interpreter: resolution, persistence and detection."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from autotest_core.engines.manifest import parse_manifest
from autotest_core.engines.toolchain import (
    candidate_pythons,
    detect_pythons,
    probe_python,
    python_executable,
    venv_python,
)
from autotest_core.errors import RpcError
from autotest_core.execution.command import build_command
from autotest_core.methods import build_registry
from autotest_core.project.config import ProjectConfigStore
from autotest_core.services.project import open_project

from tests.helpers import (
    ROOT,
    make_context,
    make_v2_project,
    new_temp_dir,
    write_project_file,
    write_script,
)


def make_manifest(argv: list[str]):
    return parse_manifest(
        {
            "schemaVersion": 2,
            "id": "py-runtime",
            "kind": "installed",
            "protocol": "2.1",
            "language": {"id": "python", "extensions": [".py"]},
            "runtime": {"kind": "python"},
            "execution": {
                "mode": "command",
                "argv": argv,
                "results": {"format": "junit", "dir": "out"},
            },
        }
    )


def test_venv_python_prefers_the_conventional_directory() -> None:
    root = new_temp_dir()
    assert venv_python(root) is None

    venv = root / ".venv"
    venv.mkdir()
    (venv / "bin").mkdir()
    (venv / "bin" / "python").write_text("", encoding="utf-8")

    assert venv_python(root) == venv / "bin" / "python"


def test_candidate_order_puts_the_project_choice_and_venv_first() -> None:
    root = new_temp_dir()
    candidates = candidate_pythons(root, override="/chosen/python")

    assert candidates[0].path == "/chosen/python"
    assert candidates[0].source == "项目配置"


def test_saved_override_wins_over_everything(monkeypatch) -> None:
    monkeypatch.setenv("AUTOTEST_PYTHON", "/from/env")
    assert (
        python_executable(new_temp_dir(), override="/from/project") == "/from/project"
    )
    assert python_executable(new_temp_dir()) == "/from/env"


def test_detection_discovers_manager_environments(monkeypatch) -> None:
    from autotest_core.engines import toolchain

    root = new_temp_dir()
    (root / "poetry.lock").write_text("", encoding="utf-8")
    (root / ".python-version").write_text("3.13\n", encoding="utf-8")
    venv_root = Path(sys.executable).parent.parent
    pyenv_stub = root / "pyenv-python"
    pyenv_stub.write_text("", encoding="utf-8")

    def fake_which(name: str) -> str | None:
        return f"/fake/{name}" if name in {"poetry", "pyenv"} else None

    def fake_run(command, cwd, *, timeout=2.5):
        stdout = str(venv_root) if command[0] == "poetry" else str(pyenv_stub)
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(toolchain.shutil, "which", fake_which)
    monkeypatch.setattr(toolchain, "_run_quiet", fake_run)

    candidates = candidate_pythons(root, discover=True)
    sources = [item.source for item in candidates]

    assert "poetry 环境" in sources
    assert "pyenv" in sources
    assert all(item.path for item in candidates)
    # Automatic resolution must not pay for (or depend on) manager subprocesses.
    plain = candidate_pythons(root)
    assert not any(item.source == "poetry 环境" for item in plain)


def test_probe_reports_version_and_pytest() -> None:
    result = probe_python(sys.executable)

    assert result["ok"] is True
    assert result["version"]
    assert result["pytest"]


def test_probe_does_not_inherit_the_protocol_stdin() -> None:
    """The sidecar's stdin is the NDJSON pipe; a probe must not inherit it.

    A child that inherits that handle can wait until its timeout while a reader
    thread keeps the pipe open — exactly the real-sidecar situation this helper
    reproduces. Before the fix this line arrived after the 4s probe timeout.
    """
    helper = Path(__file__).with_name("stdin_probe_helper.py")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    proc = subprocess.Popen(
        [sys.executable, str(helper)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=str(ROOT),
    )
    try:
        assert proc.stdout is not None
        line = proc.stdout.readline().strip()
    finally:
        if proc.stdin is not None:
            proc.stdin.close()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()

    assert line.startswith("ok"), line
    assert float(line.split()[1]) < 3.0, line


def test_detect_probes_the_candidates() -> None:
    results = detect_pythons(new_temp_dir(), override=sys.executable)

    assert results
    assert results[0]["path"] == sys.executable
    assert results[0]["source"] == "项目配置"
    assert results[0]["ok"] is True


def test_build_command_uses_the_given_interpreter() -> None:
    manifest = make_manifest(["{python}", "-m", "pytest"])
    plan = build_command(manifest, new_temp_dir(), python="/custom/python.exe")

    assert plan.argv[0] == "/custom/python.exe"


def test_config_store_keeps_python_when_other_fields_change() -> None:
    app_data = new_temp_dir()
    store = ProjectConfigStore(app_data)
    root = new_temp_dir()
    store.set(root, engine_id=None, roots=[], python=sys.executable)

    store.set(root, engine_id=None, roots=[])
    reloaded = ProjectConfigStore(app_data).get(root)

    assert reloaded is not None
    assert reloaded.python == sys.executable
    assert "python" in reloaded.describe()


def test_project_config_set_validates_and_clears_python() -> None:
    root = new_temp_dir() / "project"
    write_script(root, "tests/test_a.py", "def test_a():\n    assert True\n")
    context = make_context(new_temp_dir())
    try:
        registry = build_registry()
        with pytest.raises(RpcError) as excinfo:
            registry.invoke(
                "project.config.set",
                context,
                {
                    "path": str(root),
                    "roots": [],
                    "python": str(root / "missing-python.exe"),
                },
            )
        assert excinfo.value.data.get("code") == "E_PROJECT_INVALID"

        saved = registry.invoke(
            "project.config.set",
            context,
            {"path": str(root), "roots": [], "python": sys.executable},
        )
        assert Path(saved["python"]) == Path(sys.executable).resolve()

        cleared = registry.invoke(
            "project.config.set",
            context,
            {"path": str(root), "roots": [], "python": ""},
        )
        assert cleared["python"] is None
    finally:
        context.close()


def test_project_config_set_rejects_a_non_executable_file() -> None:
    root = new_temp_dir() / "project"
    write_script(root, "tests/test_a.py", "def test_a():\n    assert True\n")
    fake = root / "not-python.txt"
    fake.write_text("this is not an interpreter\n", encoding="utf-8")
    context = make_context(new_temp_dir())
    try:
        with pytest.raises(RpcError) as excinfo:
            build_registry().invoke(
                "project.config.set",
                context,
                {"path": str(root), "roots": [], "python": str(fake)},
            )

        assert excinfo.value.data.get("field") == "python"
        assert "不是可执行文件" in str(excinfo.value.data.get("message"))
    finally:
        context.close()


def test_open_reports_the_configured_interpreter() -> None:
    root = new_temp_dir() / "project"
    write_script(root, "tests/test_a.py", "def test_a():\n    assert True\n")
    context = make_context(new_temp_dir())
    try:
        build_registry().invoke(
            "project.config.set",
            context,
            {
                "path": str(root),
                "roots": [{"id": "cases", "kind": "testCase", "path": "tests"}],
                "python": sys.executable,
            },
        )
        project = open_project(context, str(root))
        assert project.python is not None
        assert Path(project.python) == Path(sys.executable).resolve()

        opened = build_registry().invoke("workspace.open", context, {})
        assert Path(opened["python"]) == Path(sys.executable).resolve()
    finally:
        context.close()


def test_python_detect_rpc_reports_candidates() -> None:
    root = new_temp_dir() / "project"
    write_script(root, "tests/test_a.py", "def test_a():\n    assert True\n")
    context = make_context(new_temp_dir())
    try:
        build_registry().invoke(
            "project.config.set",
            context,
            {
                "path": str(root),
                "roots": [{"id": "cases", "kind": "testCase", "path": "tests"}],
                "python": sys.executable,
            },
        )
        open_project(context, str(root))
        detected = build_registry().invoke("project.python.detect", context, {})

        assert detected["root"] == str(root.resolve())
        assert Path(detected["configured"]) == Path(sys.executable).resolve()
        assert Path(detected["effective"]) == Path(sys.executable).resolve()
        assert detected["candidates"]
        assert detected["candidates"][0]["ok"] is True
    finally:
        context.close()


def test_validate_reports_the_effective_interpreter() -> None:
    root = new_temp_dir() / "project"
    write_script(root, "tests/test_a.py", "def test_a():\n    assert True\n")
    context = make_context(new_temp_dir())
    try:
        build_registry().invoke(
            "project.config.set",
            context,
            {
                "path": str(root),
                "roots": [{"id": "cases", "kind": "testCase", "path": "tests"}],
                "python": sys.executable,
            },
        )
        open_project(context, str(root))
        result = build_registry().invoke("project.validate", context, {})

        checks = {item["name"]: item for item in result["checks"]}
        assert checks["python"]["status"] == "ok"
        assert Path(result["python"]) == Path(sys.executable).resolve()
    finally:
        context.close()


def test_run_preflight_error_names_the_interpreter() -> None:
    """A missing tool must not be just a tool name: the UI jumps to the fix."""
    root = new_temp_dir() / "project"
    write_script(root, "tests/test_a.py", "def test_a():\n    assert True\n")
    write_project_file(
        root,
        'schemaVersion: 2\nengine: { id: "bad-tool" }\n'
        'roots: [{ id: "cases", kind: "testCase", path: "tests" }]\n',
    )
    (root / "autotest.engine.yaml").write_text(
        """schemaVersion: 2
id: "bad-tool"
kind: "project"
protocol: "2.1"
language: { id: "python", extensions: [".py"] }
runtime:
  kind: "python"
  tools:
    - { name: "python", probe: ["{python}", "--definitely-not-a-python-flag"] }
execution:
  mode: "command"
  argv: ["{python}", "-c", "print(1)"]
""",
        encoding="utf-8",
    )
    context = make_context(new_temp_dir())
    try:
        open_project(context, str(root))
        build_registry().invoke("engine.trust", context, {"engineId": "bad-tool"})
        with pytest.raises(RpcError) as excinfo:
            build_registry().invoke("run.start", context, {})

        data = excinfo.value.data
        assert data["code"] == "E_TOOLCHAIN"
        assert data["python"]
        assert "项目配置" in data["hint"]
        assert data["fix"] == "project.python.repair"
        assert data["detail"][0]["name"] == "tool:python"
    finally:
        context.close()


# ---------------------------------------------------------------- repair

REPAIR_ENGINE = """schemaVersion: 2
id: "repair-engine"
kind: "project"
protocol: "2.1"
language: { id: "python", extensions: [".py"] }
runtime:
  kind: "python"
  tools:
    - { name: "python", probe: ["{python}", "--version"], minVersion: "3.11" }
    - { name: "pytest", probe: ["{python}", "-c", "import pytest; print(pytest.__version__)"], minVersion: "7.0" }
execution:
  mode: "command"
  argv: ["{python}", "-c", "print(1)"]
"""


def test_config_set_without_python_stays_automatic() -> None:
    """Regression: omitting ``python`` must not store a repr of the sentinel.

    Two modules used to own separate ``_UNSET`` objects; the store did not
    recognise the caller's sentinel and stringified it into
    ``<object object at 0x...>``, which then made every preflight fail.
    """
    root = new_temp_dir() / "project"
    write_script(root, "tests/test_a.py", "def test_a():\n    assert True\n")
    context = make_context(new_temp_dir())
    try:
        saved = build_registry().invoke(
            "project.config.set",
            context,
            {
                "path": str(root),
                "roots": [{"id": "cases", "kind": "testCase", "path": "tests"}],
            },
        )

        assert saved["python"] is None
        config = context.project_configs.get(root)
        assert config is not None
        assert config.python is None
    finally:
        context.close()


def test_config_store_rejects_non_string_python() -> None:
    store = ProjectConfigStore(new_temp_dir())

    with pytest.raises(TypeError):
        store.set(new_temp_dir(), engine_id=None, roots=[], python=object())


def test_config_store_drops_a_stale_saved_interpreter() -> None:
    app_data = new_temp_dir()
    root = new_temp_dir().resolve()
    stale = "<object object at 0x000001DB1C781050>"
    (app_data / "projects.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "projects": {
                    os.path.normcase(str(root)): {
                        "root": str(root),
                        "engineId": "builtin-pytest",
                        "python": stale,
                        "roots": [],
                        "updatedAt": "2026-01-01T00:00:00Z",
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    store = ProjectConfigStore(app_data)
    config = store.get(root)

    assert config is not None
    assert config.python is None
    assert "已恢复自动选择" in (store.warning or "")
    assert stale in (store.warning or "")


def test_repair_skips_a_broken_saved_interpreter() -> None:
    root = new_temp_dir() / "project"
    make_v2_project(root, engine_id="repair-engine", engine_text=REPAIR_ENGINE)
    write_script(root, "tests/test_a.py", "def test_a():\n    assert True\n")
    context = make_context(new_temp_dir())
    try:
        build_registry().invoke(
            "project.config.set",
            context,
            {
                "path": str(root),
                "engineId": "repair-engine",
                "roots": [{"id": "cases", "kind": "testCase", "path": "tests"}],
            },
        )
        config = context.project_configs.get(root)
        assert config is not None
        broken = str(root / "missing-python.exe")
        # Simulate a projects.json written by the old bug: the saved override
        # is a non-existent path.
        context.project_configs.set(
            root,
            engine_id=config.engine_id,
            roots=config.roots,
            python=broken,
        )
        build_registry().invoke("project.open", context, {"path": str(root)})

        repaired = build_registry().invoke("project.python.repair", context, {})

        assert repaired["ok"] is True
        assert Path(repaired["python"]) == Path(sys.executable).resolve()
        assert repaired["previousPython"] == broken
        assert repaired["changed"] is True
        assert repaired["installed"] is False
        assert repaired["canInstall"] is False
        fixed = context.project_configs.get(root)
        assert fixed is not None
        assert fixed.python == repaired["python"]
        # The project page reads the same fact without reopening.
        info = build_registry().invoke("project.info", context, {})
        assert info["project"]["python"] == repaired["python"]

        # With pytest already present, install=true is a no-op (no pip run).
        again = build_registry().invoke(
            "project.python.repair", context, {"install": True}
        )
        assert again["ok"] is True
        assert again["installed"] is False
        assert again["python"] == repaired["python"]
    finally:
        context.close()
