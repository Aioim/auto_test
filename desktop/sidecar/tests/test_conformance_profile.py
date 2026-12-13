"""Conformance CLI profiles: project root, roots and validate fixture."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from conformance.runner import FAKE_ADAPTER, load_profile, main

from tests.helpers import new_temp_dir

PROFILES = Path(__file__).resolve().parents[1] / "conformance" / "profiles"
ENGINE = Path(__file__).resolve().parents[3] / "engine"


def write_profile(data: dict) -> Path:
    directory = new_temp_dir()
    path = directory / "profile.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_load_profile_resolves_project_relative_to_profile() -> None:
    path = write_profile(
        {
            "project": "project",
            "roots": [{"id": "cases", "kind": "testCase", "path": "tests"}],
            "validate": {
                "invalid": {"uri": "tests/bad.py", "text": "SYNTAX_ERROR"},
                "valid": {"uri": "tests/good.py", "text": "pass"},
                "code": "FAKE_SYNTAX",
            },
        }
    )
    profile = load_profile(path)
    assert profile["project"] == str((path.parent / "project").resolve())
    assert profile["roots"][0]["path"] == "tests"
    assert profile["validate"]["code"] == "FAKE_SYNTAX"


def test_load_profile_rejects_bad_json() -> None:
    path = new_temp_dir() / "bad.json"
    path.write_text("{", encoding="utf-8")
    try:
        load_profile(path)
    except ValueError as error:
        assert "JSON" in str(error)
    else:  # pragma: no cover - defensive
        raise AssertionError("expected ValueError")


def test_cli_runs_with_fake_adapter(capsys) -> None:
    adapter = f"{sys.executable} {FAKE_ADAPTER}"
    code = main(["--adapter", adapter, "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert any(check["name"] == "validate" for check in payload["checks"])


def test_cli_uses_profile_for_project(capsys) -> None:
    profile = write_profile({"project": "project"})
    adapter = f"{sys.executable} {FAKE_ADAPTER}"
    code = main(["--adapter", adapter, "--profile", str(profile), "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True


def test_repository_profiles_pass(capsys) -> None:
    cases = {
        "python": ENGINE / "analyzer_v2",
        "go": ENGINE / "analyzer_v2_go",
        "java": ENGINE / "analyzer_v2_java",
    }
    for name, engine in cases.items():
        adapter = f"{sys.executable} {engine / 'analyzer.py'}"
        code = main(
            [
                "--adapter",
                adapter,
                "--profile",
                str(PROFILES / f"{name}.json"),
                "--json",
            ]
        )
        payload = json.loads(capsys.readouterr().out)
        assert code == 0, (name, [item for item in payload["checks"] if not item["ok"]])
        assert payload["ok"] is True
