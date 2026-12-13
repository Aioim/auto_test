"""The v2 JSON Schemas are the language-neutral contract; they must parse."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schemas" / "v2"

EXPECTED = {
    "engine.schema.json",
    "case.schema.json",
    "data-group.schema.json",
    "diagnostic.schema.json",
    "unit.schema.json",
    "run.schema.json",
    "hello.schema.json",
    "analyze-request.schema.json",
    "analyze-response.schema.json",
    "run-finished.schema.json",
}


def schema_files() -> list[Path]:
    return sorted(SCHEMA_DIR.glob("*.json"))


def test_expected_schemas_exist() -> None:
    names = {path.name for path in schema_files()}
    assert names >= EXPECTED


@pytest.mark.parametrize("path", schema_files(), ids=lambda path: path.name)
def test_schema_is_valid_json_schema(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert data["$id"].startswith("https://autotest.local/schemas/v2/")
    assert data["type"] == "object" or "oneOf" in data or "allOf" in data


def test_manifest_schema_is_strict() -> None:
    data = json.loads((SCHEMA_DIR / "engine.schema.json").read_text(encoding="utf-8"))
    assert data["additionalProperties"] is False
    required = set(data["required"])
    assert required == {"schemaVersion", "id", "kind", "protocol", "language", "runtime"}
    assert set(data["properties"]) >= required


def test_unit_payload_branches_reference_case_and_data() -> None:
    data = json.loads((SCHEMA_DIR / "unit.schema.json").read_text(encoding="utf-8"))
    refs = json.dumps(data)
    assert "case.schema.json" in refs
    assert "data-group.schema.json" in refs
