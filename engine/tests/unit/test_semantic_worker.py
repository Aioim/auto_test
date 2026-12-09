"""Semantic worker integration: request → per-file units → response envelope.

The worker is exercised as a subprocess so pytest collection happens in a clean
process, exactly like the sidecar calls it.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ENGINE_ROOT = Path(__file__).resolve().parents[2]
WORKER = ENGINE_ROOT / "scripts" / "semantic_worker.py"

SAMPLE_TEST = """\
import pytest


@pytest.mark.yaml_data(file="demo.yaml", group="g")
def test_from_yaml(value):
    assert value


@pytest.mark.parametrize("value", [1, 2])
def test_param(value):
    assert value


def test_plain():
    assert True


class TestGroup:
    def test_method(self):
        assert True
"""


def _engine(tmp_path: Path) -> Path:
    engine = tmp_path / "engine"
    (engine / "tests/unit").mkdir(parents=True)
    (engine / "test_data/test_cases").mkdir(parents=True)
    (engine / "tests/unit/test_sample.py").write_text(SAMPLE_TEST, encoding="utf-8")
    (engine / "test_data/test_cases/demo.yaml").write_text(
        "g:\n  - value: 1\n  - value: 2\n",
        encoding="utf-8",
    )
    (engine / "test_data/group-meta.yaml").write_text(
        '"demo.yaml#g":\n  desc: 示例数据\n  sources: [beta]\n',
        encoding="utf-8",
    )
    return engine


def _run(engine: Path, tmp_path: Path, request: dict) -> tuple[subprocess.CompletedProcess[str], dict]:
    request_path = tmp_path / "request.json"
    out_path = tmp_path / "response.json"
    request_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    completed = subprocess.run(
        [
            sys.executable,
            str(WORKER),
            "--request",
            str(request_path),
            "--out",
            str(out_path),
        ],
        cwd=str(ENGINE_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=180,
    )
    payload = json.loads(out_path.read_text(encoding="utf-8"))
    return completed, payload


def _base_request(engine: Path, tmp_path: Path, **overrides) -> dict:
    request = {
        "schemaVersion": 1,
        "engineRoot": str(engine),
        "repoRoot": str(tmp_path),
        "mode": "all",
        "kinds": ["cases", "data", "dataMeta", "junit", "git", "runs"],
        "options": {
            "paths": ["tests"],
            "dataRoot": "test_data/test_cases",
            "metaFile": "test_data/group-meta.yaml",
            "historyLimit": 2,
            "maxRuns": 5,
        },
    }
    request.update(overrides)
    return request


def test_worker_all_returns_per_file_units(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    completed, payload = _run(engine, tmp_path, _base_request(engine, tmp_path))

    assert completed.returncode == 0, completed.stderr
    assert "error" not in payload
    assert payload["schemaVersion"] == 1
    by_kind = {unit["kind"]: unit for unit in payload["units"]}
    assert set(by_kind) == {"cases", "data", "dataMeta", "junit", "git", "runs"}

    case_unit = by_kind["cases"]
    assert case_unit["uri"] == "tests/unit/test_sample.py"
    rows = case_unit["payload"]["rows"]
    assert {row["func"] for row in rows} == {"test_from_yaml", "test_param", "test_plain", "test_method"}
    assert len(rows) == 5  # test_param 有两个参数实例
    assert case_unit["payload"]["ranges"]["tests/unit/test_sample.py::::test_plain"]
    bindings = case_unit["payload"]["bindings"]
    assert [seed["testName"] for seed in bindings] == ["test_from_yaml"]
    assert bindings[0]["signature"] == ["value"]
    assert case_unit["payload"]["sourceHash"] == hashlib.sha1(SAMPLE_TEST.encode("utf-8")).hexdigest()[:16]

    data_unit = by_kind["data"]
    assert data_unit["uri"] == "test_data/test_cases/demo.yaml"
    group = data_unit["payload"]["groups"][0]
    assert group["group"] == "g"
    assert group["fields"] == ["value"]
    assert len(group["rows"]) == 2

    meta_unit = by_kind["dataMeta"]
    assert meta_unit["payload"]["meta"]["demo.yaml#g"]["desc"] == "示例数据"

    assert by_kind["junit"]["payload"]["results"] == {}
    assert "repo" in by_kind["git"]["payload"]
    assert by_kind["runs"]["payload"]["runs"] == []
    assert payload["meta"]["pytest"]


def test_worker_files_mode_only_returns_requested_file(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    other = engine / "tests/unit/test_other.py"
    other.write_text("def test_other():\n    assert True\n", encoding="utf-8")

    request = _base_request(
        engine,
        tmp_path,
        mode="files",
        kinds=["cases"],
        files={"cases": ["tests/unit/test_other.py"]},
    )
    completed, payload = _run(engine, tmp_path, request)

    assert completed.returncode == 0, completed.stderr
    assert [unit["uri"] for unit in payload["units"]] == ["tests/unit/test_other.py"]
    assert [row["func"] for row in payload["units"][0]["payload"]["rows"]] == ["test_other"]


def test_worker_drops_stale_expected_hash(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    relative = "tests/unit/test_sample.py"
    request = _base_request(
        engine,
        tmp_path,
        mode="files",
        kinds=["cases"],
        files={"cases": [relative]},
        expectedHashes={relative: "not-the-current-hash"},
    )

    completed, payload = _run(engine, tmp_path, request)

    assert completed.returncode == 0, completed.stderr
    assert payload["stale"] == [relative]
    assert payload["units"] == []
    assert any(item["code"] == "stale-input" for item in payload["warnings"])


def test_worker_isolates_broken_file(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    broken = engine / "tests/unit/test_broken.py"
    broken.write_text("def test_broken(:\n", encoding="utf-8")
    request = _base_request(
        engine,
        tmp_path,
        mode="files",
        kinds=["cases"],
        files={"cases": ["tests/unit/test_sample.py", "tests/unit/test_broken.py"]},
    )

    completed, payload = _run(engine, tmp_path, request)

    assert completed.returncode == 0, completed.stderr
    by_uri = {unit["uri"]: unit for unit in payload["units"]}
    assert "tests/unit/test_sample.py" in by_uri
    broken_unit = by_uri["tests/unit/test_broken.py"]
    assert broken_unit["payload"]["rows"] == []
    assert any(item["code"] == "collection-error" for item in broken_unit["warnings"])


def test_worker_rejects_unknown_schema(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    completed, payload = _run(
        engine,
        tmp_path,
        _base_request(engine, tmp_path, schemaVersion=99),
    )

    assert completed.returncode == 1
    assert payload["error"]["code"] == "E_PARSE"
    assert "版本" in payload["error"]["message"]
