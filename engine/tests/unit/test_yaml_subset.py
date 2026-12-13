"""The analyzer's stdlib YAML fallback must agree with PyYAML on real data.

``semantic.data`` prefers PyYAML but falls back to ``yaml_min`` when the
project's virtualenv only has pytest. A wrong parse would silently change the
data page, so the subset is pinned against the parser it replaces.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.semantic import yaml_min

try:
    import yaml
except ModuleNotFoundError:  # pragma: no cover - the fallback itself
    yaml = None  # type: ignore[assignment]

DATA_ROOT = Path(__file__).resolve().parents[2] / "test_data"


@pytest.mark.skipif(yaml is None, reason="PyYAML 未安装，无法对照")
def test_subset_matches_pyyaml_on_bundled_data() -> None:
    files = sorted(DATA_ROOT.rglob("*.yaml"))
    assert files, f"没有找到示例数据：{DATA_ROOT}"
    for path in files:
        text = path.read_text(encoding="utf-8").lstrip("\ufeff")
        assert yaml_min.loads(text) == yaml.safe_load(text), path


def test_subset_parses_flow_collections_and_quotes() -> None:
    text = """\
groups:
  - id: "a b"
    rows: [ { x: 1 }, { x: 2 } ]
    nested: [[a, b], [c]]
    empty: []
    none: null
"""
    assert yaml_min.loads(text) == {
        "groups": [
            {
                "id": "a b",
                "rows": [{"x": 1}, {"x": 2}],
                "nested": [["a", "b"], ["c"]],
                "empty": [],
                "none": None,
            }
        ]
    }


def test_subset_rejects_what_it_does_not_understand() -> None:
    # A descriptor/data file outside the subset must fail loudly per file, not
    # be interpreted "almost right" (the data provider turns this into a
    # warning instead of crashing the analyzer).
    with pytest.raises(yaml_min.YamlError):
        yaml_min.loads("a: |\n  block\n")
    with pytest.raises(yaml_min.YamlError):
        yaml_min.loads("a: &anchor 1\n")
