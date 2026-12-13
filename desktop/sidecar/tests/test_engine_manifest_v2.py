"""Engine manifest v2: strict validation, capability derivation, placeholders."""

from __future__ import annotations

import copy
import json

import pytest
from autotest_core.engines.manifest import (
    MANIFEST_FILE,
    EngineManifest,
    ManifestError,
    load_manifest,
    load_manifest_text,
    parse_manifest,
)

from tests.helpers import new_temp_dir

GO_MANIFEST = """
schemaVersion: 2
id: "go-junit"
name: "Go 测试"
version: "1.0.0"
kind: "installed"
protocol: "2.1"

language:
  id: "go"
  extensions: [".go"]
  testPatterns: ["**/*_test.go"]
  dataPatterns: ["**/testdata/**"]

runtime:
  kind: "go"
  tools:
    - { name: "go", probe: ["go", "version"], minVersion: "1.21" }

execution:
  mode: "command"
  cwd: "."
  argv: ["gotestsum", "--junitfile", "{resultsDir}/junit.xml", "--"]
  targets:
    mode: "file"
    argv: ["{target}"]
    default: ["./..."]
  results:
    format: "junit"
    dir: "output/junit"
    clean: "run"
    artifacts: "copy"
    join: ["key", "resultKeys", "title"]

analysis:
  adapter:
    command: ["./bin/analyzer"]
    cwd: "."
  provides: ["cases"]
  schema: 1
  globalInputs: ["go.mod", "go.sum"]
  extensions: [".go"]
  maxAnalyzeMs: 120000

authoring:
  roots:
    - { rootKind: "testCase", include: ["**/*_test.go"] }
  validate: { level: "syntax" }
  create: []

watch:
  extensions: [".go"]
  ignore: ["**/vendor/**", "**/bin/**"]
"""

JAVA_MANIFEST = """
schemaVersion: 2
id: "java-junit5"
protocol: "2.1"
kind: "installed"
language:
  id: "java"
  extensions: [".java"]
runtime:
  kind: "java"
  tools:
    - { name: "java", probe: ["java", "-version"], minVersion: "17" }
execution:
  mode: "command"
  argv: ["mvn", "-q", "test"]
  targets:
    mode: "case"
    argv: ["-Dtest={targets}"]
    join: ","
    default: []
  results:
    format: "junit"
    dir: "target/surefire-reports"
    clean: "run"
    join: ["key", "resultKeys", "title"]
analysis:
  adapter:
    command: ["java", "-jar", "bin/analyzer.jar"]
  provides: ["cases"]
  globalInputs: ["**/pom.xml", "**/build.gradle"]
authoring:
  roots:
    - { rootKind: "testCase", include: ["**/src/test/**/*.java"] }
  validate: { level: "syntax" }
"""

CI_MANIFEST = """
schemaVersion: 2
id: "ci-junit"
protocol: "2.1"
kind: "installed"
language: { id: "junit", extensions: [".xml"] }
runtime: { kind: "shell", tools: [] }
execution:
  mode: "none"
  results: { format: "junit", dir: "ci-artifacts/junit" }
"""


def base_manifest(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "schemaVersion": 2,
        "id": "test-engine",
        "kind": "project",
        "protocol": "2.1",
        "language": {"id": "go", "extensions": [".go"]},
        "runtime": {"kind": "go"},
    }
    data.update(overrides)
    return data


def test_parse_go_example() -> None:
    manifest = load_manifest_text(GO_MANIFEST)
    assert isinstance(manifest, EngineManifest)
    assert manifest.id == "go-junit"
    assert manifest.protocol.major == 2
    assert manifest.execution.argv[0] == "gotestsum"
    assert manifest.execution.targets is not None
    assert manifest.execution.targets.mode == "file"
    assert manifest.execution.results is not None
    assert manifest.execution.results.join == ("key", "resultKeys", "title")
    assert manifest.analysis is not None
    assert manifest.analysis.provides == ("cases",)
    assert manifest.analysis.global_inputs == ("go.mod", "go.sum")
    assert manifest.authoring.roots[0].root_kind == "testCase"
    assert manifest.available == {
        "run": True,
        "results": True,
        "cases": True,
        "data": False,
        "edit": True,
        "validate": True,
        "create": False,
    }


def test_parse_java_example() -> None:
    manifest = load_manifest_text(JAVA_MANIFEST)
    assert manifest.execution.targets is not None
    assert manifest.execution.targets.mode == "case"
    assert manifest.execution.targets.argv == ("-Dtest={targets}",)
    assert manifest.execution.targets.default == ()
    assert manifest.language.test_patterns == ()
    assert "cases" in manifest.capabilities
    assert "data" not in manifest.capabilities


def test_results_only_engine() -> None:
    manifest = load_manifest_text(CI_MANIFEST)
    assert manifest.execution.mode == "none"
    assert manifest.available["run"] is False
    assert manifest.available["results"] is True
    assert manifest.available["cases"] is False
    assert manifest.available["validate"] is False


def test_validate_requires_opt_in() -> None:
    data = base_manifest()
    data["analysis"] = {"adapter": {"command": ["a"]}, "provides": ["cases"]}
    manifest = parse_manifest(data)
    assert manifest.available["validate"] is False
    data["authoring"] = {"validate": {}}  # block present, level defaults to syntax
    manifest = parse_manifest(data)
    assert manifest.available["validate"] is True


def test_edit_and_create_capabilities() -> None:
    data = base_manifest()
    data["authoring"] = {
        "roots": [{"rootKind": "testCase"}],
        "create": [
            {
                "id": "new-case",
                "template": "templates/case.tpl",
                "target": "tests/{name}_test.go",
            }
        ],
    }
    manifest = parse_manifest(data)
    assert manifest.available["edit"] is True
    assert manifest.available["create"] is True


@pytest.mark.parametrize(
    "overrides",
    [
        {"schemaVersion": 1},
        {"schemaVersion": 3},
        {"id": "Bad_ID"},
        {"id": "x"},
        {"kind": "other"},
        {"protocol": "1.0"},
        {"protocol": "2"},
        {"protocol": 2.1},
    ],
)
def test_top_level_rejections(overrides: dict[str, object]) -> None:
    data = base_manifest(**overrides)
    with pytest.raises(ManifestError):
        parse_manifest(data)


def test_unknown_top_level_field() -> None:
    data = base_manifest(capabilities=["cases"])
    with pytest.raises(ManifestError) as excinfo:
        parse_manifest(data)
    assert "capabilities" in str(excinfo.value)
    assert excinfo.value.field_name == "capabilities"


def test_unknown_nested_field() -> None:
    data = base_manifest(execution={"mode": "command", "argv": ["run"], "shell": True})
    with pytest.raises(ManifestError) as excinfo:
        parse_manifest(data)
    assert excinfo.value.field_name == "execution.shell"


@pytest.mark.parametrize(
    ("execution", "field"),
    [
        ({"mode": "command", "argv": ["run", "{target}"]}, "execution.argv[1]"),
        ({"mode": "command", "argv": ["run"], "targets": {"mode": "file", "argv": ["{resultsDir}"]}}, "execution.targets.argv[0]"),
        ({"mode": "command", "argv": ["run", "-k", "{targets}"]}, "execution.argv[2]"),
        ({"mode": "command", "argv": ["run"], "targets": {"mode": "file", "argv": ["{targets"], }}, "execution.targets.argv[0]"),
        ({"mode": "command", "argv": ["run"], "filters": {"tag": ["-m", "{target}"]}}, "execution.filters.tag[1]"),
        ({"mode": "command", "argv": ["run"], "env": {"argv": ["--env", "{target}"]}}, "execution.env.argv[1]"),
    ],
)
def test_placeholder_scope_is_enforced(execution: dict[str, object], field: str) -> None:
    data = base_manifest(execution=execution)
    with pytest.raises(ManifestError) as excinfo:
        parse_manifest(data)
    assert excinfo.value.field_name == field


@pytest.mark.parametrize(
    "path",
    ["/abs/path", "C:/abs", "..", "a/../../b", "a\\\\b"],
)
def test_relative_paths_rejected(path: str) -> None:
    data = base_manifest(execution={"mode": "command", "cwd": path, "argv": ["run"]})
    with pytest.raises(ManifestError):
        parse_manifest(data)


def test_results_dir_must_be_relative() -> None:
    data = base_manifest(
        execution={"mode": "none", "results": {"format": "junit", "dir": "/tmp/junit"}}
    )
    with pytest.raises(ManifestError) as excinfo:
        parse_manifest(data)
    assert excinfo.value.field_name == "execution.results.dir"


def test_duplicate_provides() -> None:
    data = base_manifest(
        analysis={"adapter": {"command": ["a"]}, "provides": ["cases", "cases"]}
    )
    with pytest.raises(ManifestError):
        parse_manifest(data)


def test_provides_require_adapter() -> None:
    data = base_manifest(analysis={"provides": ["cases"]})
    with pytest.raises(ManifestError) as excinfo:
        parse_manifest(data)
    assert excinfo.value.field_name == "analysis.adapter"


def test_targets_require_execution_mode() -> None:
    data = base_manifest(
        execution={"mode": "none", "targets": {"mode": "file", "argv": ["{target}"]}}
    )
    with pytest.raises(ManifestError):
        parse_manifest(data)


def test_execution_mode_command_requires_argv() -> None:
    data = base_manifest(execution={"mode": "command"})
    with pytest.raises(ManifestError) as excinfo:
        parse_manifest(data)
    assert excinfo.value.field_name == "execution.argv"


def test_results_join_unknown_item() -> None:
    data = base_manifest(
        execution={
            "mode": "none",
            "results": {"format": "junit", "dir": "out", "join": ["key", "guess"]},
        }
    )
    with pytest.raises(ManifestError):
        parse_manifest(data)


def test_analysis_schema_positive() -> None:
    data = base_manifest(
        analysis={"adapter": {"command": ["a"]}, "schema": 0}
    )
    with pytest.raises(ManifestError):
        parse_manifest(data)


def test_runtime_tools_shape() -> None:
    data = base_manifest(runtime={"kind": "go", "tools": [{"name": "go"}]})
    with pytest.raises(ManifestError) as excinfo:
        parse_manifest(data)
    assert excinfo.value.field_name == "runtime.tools[0].probe"


def test_load_manifest_from_directory() -> None:
    tmp_path = new_temp_dir()
    engine_root = tmp_path / "engine"
    engine_root.mkdir()
    (engine_root / MANIFEST_FILE).write_text(GO_MANIFEST, encoding="utf-8")
    manifest = load_manifest(engine_root)
    assert manifest.root == engine_root
    assert manifest.manifest_hash()


def test_adapter_entry_path() -> None:
    tmp_path = new_temp_dir()
    root = tmp_path / "engine"
    (root / "bin").mkdir(parents=True)
    analyzer = root / "bin" / "analyzer.py"
    analyzer.write_text("print('x')", encoding="utf-8")
    text = GO_MANIFEST.replace(
        'command: ["./bin/analyzer"]', 'command: ["python", "./bin/analyzer.py"]'
    )
    (root / MANIFEST_FILE).write_text(text, encoding="utf-8")
    manifest = load_manifest(root)
    assert manifest.adapter_entry_path() == analyzer.resolve()
    assert manifest.adapter_entry_hash()


def test_describe_is_json_serializable() -> None:
    manifest = load_manifest_text(GO_MANIFEST)
    described = manifest.describe()
    assert described["available"]["cases"] is True
    assert described["execution"]["targets"]["mode"] == "file"
    json.dumps(described, ensure_ascii=False)
    assert "capabilities" in described


def test_mutation_of_override_does_not_leak() -> None:
    data = base_manifest()
    snapshot = copy.deepcopy(data)
    parse_manifest(data)
    assert data == snapshot
