"""Cases disk cache: per-file reuse, support invalidation and force bypass.

Collection is the dominant cost of opening the case page (pytest imports +
collection of every test module), so the second launch must reuse the first
launch's unit payloads without running pytest again.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from scripts.semantic import cache as semantic_cache
from scripts.semantic import cases as semantic_cases


class _FakeItem:
    """The subset of ``pytest.Item`` that ``_row_of``/``_split_by_file`` need."""

    def __init__(self, nodeid: str, path: Path) -> None:
        self.nodeid = nodeid
        self.path = str(path)
        self.location = (str(path), 0)
        self.name = nodeid.rsplit("::", 1)[-1]
        self.originalname = self.name
        self.parent = None
        self.obj = None
        self.fixturenames: list[str] = []
        self.callspec = None

    def get_closest_marker(self, name: str):
        return None

    def iter_markers(self, name: str | None = None):
        return iter(())


def _make_engine(tmp_path: Path) -> Path:
    engine = tmp_path / "engine"
    (engine / "tests").mkdir(parents=True)
    (engine / "tests" / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
    (engine / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    (engine / "tests" / "test_b.py").write_text("def test_b():\n    assert True\n", encoding="utf-8")
    (engine / "test_data" / "test_cases").mkdir(parents=True)
    (engine / "test_data" / "test_cases" / "demo.yaml").write_text("g:\n  - value: 1\n", encoding="utf-8")
    return engine


def _install_collector(monkeypatch) -> list[tuple[str, ...]]:
    calls: list[tuple[str, ...]] = []

    def fake_collect(engine_root: Path, paths):
        calls.append(tuple(str(path) for path in paths))
        items = []
        for relative in paths:
            name = Path(relative).name
            if name in ("test_a.py", "test_b.py"):
                func = name[: -len(".py")]
                items.append(_FakeItem(f"{relative}::{func}", engine_root / relative))
        return items, "9.0.2"

    monkeypatch.setattr(semantic_cases, "collect_items", fake_collect)
    return calls


def _compute(engine: Path, tmp_path: Path, *, force: bool = False):
    return semantic_cases.compute(
        engine,
        cache_root=tmp_path,
        mode="all",
        options={"paths": ["tests"]},
        force=force,
    )


def test_second_full_build_reuses_cache_without_collecting(tmp_path: Path, monkeypatch) -> None:
    engine = _make_engine(tmp_path)
    calls = _install_collector(monkeypatch)

    first, first_meta, _ = _compute(engine, tmp_path)
    assert len(calls) == 1
    assert set(calls[0]) == {"tests/test_a.py", "tests/test_b.py"}
    assert {unit.uri for unit in first} == {"tests/test_a.py", "tests/test_b.py"}
    assert first_meta["pytest"] == "9.0.2"
    assert semantic_cache.cache_file(tmp_path, "cases").is_file()

    second, second_meta, _ = _compute(engine, tmp_path)

    assert calls == [("tests/test_a.py", "tests/test_b.py")], "cache hit must not run pytest again"
    assert [unit.as_dict() for unit in second] == [unit.as_dict() for unit in first]
    assert second_meta["pytest"] == "9.0.2"


def test_editing_one_test_file_recollects_only_that_file(tmp_path: Path, monkeypatch) -> None:
    engine = _make_engine(tmp_path)
    calls = _install_collector(monkeypatch)
    _compute(engine, tmp_path)

    (engine / "tests" / "test_a.py").write_text(
        "def test_a():\n    assert True\n\ndef test_extra():\n    assert True\n",
        encoding="utf-8",
    )
    units, _, _ = _compute(engine, tmp_path)

    assert len(calls) == 2
    assert calls[1] == ("tests/test_a.py",)
    assert {unit.uri for unit in units} == {"tests/test_a.py", "tests/test_b.py"}


def test_editing_a_support_module_invalidates_everything(tmp_path: Path, monkeypatch) -> None:
    engine = _make_engine(tmp_path)
    calls = _install_collector(monkeypatch)
    _compute(engine, tmp_path)

    (engine / "tests" / "helper.py").write_text("VALUE = 2\n", encoding="utf-8")
    _compute(engine, tmp_path)

    assert len(calls) == 2
    assert set(calls[1]) == {"tests/test_a.py", "tests/test_b.py"}


def test_editing_test_data_invalidates_collection(tmp_path: Path, monkeypatch) -> None:
    """``yaml_data`` parametrization is evaluated during collection."""
    engine = _make_engine(tmp_path)
    calls = _install_collector(monkeypatch)
    _compute(engine, tmp_path)

    (engine / "test_data" / "test_cases" / "demo.yaml").write_text(
        "g:\n  - value: 1\n  - value: 2\n",
        encoding="utf-8",
    )
    _compute(engine, tmp_path)

    assert len(calls) == 2


def test_support_key_skips_rehashing_unchanged_files(tmp_path: Path, monkeypatch) -> None:
    """At 10k data files, hashing every support file per build is ~1s."""
    engine = _make_engine(tmp_path)
    # Age the tree first: files written moments ago are "racily clean" and are
    # deliberately re-hashed until their timestamp stops being reusable.
    aged = time.time_ns() - 3_600_000_000_000
    for relative in ("tests/helper.py", "test_data/test_cases/demo.yaml"):
        path = engine / relative
        info = path.stat()
        os.utime(path, ns=(info.st_atime_ns, aged))
    seen: list[str] = []
    original = semantic_cache._digest

    def spy(path: Path) -> str:
        seen.append(path.name)
        return original(path)

    monkeypatch.setattr(semantic_cache, "_digest", spy)

    first = semantic_cache.support_key(engine, paths=("tests",), env="beta", provider_version=1)
    assert {"helper.py", "demo.yaml"} <= set(seen)

    seen.clear()
    second = semantic_cache.support_key(engine, paths=("tests",), env="beta", provider_version=1)
    assert second == first
    assert seen == [], "an unchanged support tree must not be read again"

    helper = engine / "tests" / "helper.py"
    helper.write_text("VALUE = 2\n", encoding="utf-8")
    info = helper.stat()
    os.utime(helper, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000))
    seen.clear()
    third = semantic_cache.support_key(engine, paths=("tests",), env="beta", provider_version=1)

    assert third != first
    assert seen == ["helper.py"], "only the file whose stat moved is re-read"


def test_racy_support_file_is_rehashed(tmp_path: Path) -> None:
    """Windows reuses an mtime inside one tick; a same-size edit must still count."""
    engine = _make_engine(tmp_path)
    helper = engine / "tests" / "helper.py"
    info = helper.stat()
    first = semantic_cache.support_key(engine, paths=("tests",), env="beta", provider_version=1)

    helper.write_text("VALUE = 2\n", encoding="utf-8")
    os.utime(helper, ns=(info.st_atime_ns, info.st_mtime_ns))

    second = semantic_cache.support_key(engine, paths=("tests",), env="beta", provider_version=1)

    assert second != first


def test_force_bypasses_the_cache(tmp_path: Path, monkeypatch) -> None:
    engine = _make_engine(tmp_path)
    calls = _install_collector(monkeypatch)
    _compute(engine, tmp_path)

    units, _, _ = _compute(engine, tmp_path, force=True)

    assert len(calls) == 2
    assert {unit.uri for unit in units} == {"tests/test_a.py", "tests/test_b.py"}


def test_corrupt_cache_is_a_miss_not_a_failure(tmp_path: Path, monkeypatch) -> None:
    engine = _make_engine(tmp_path)
    calls = _install_collector(monkeypatch)
    _compute(engine, tmp_path)
    semantic_cache.cache_file(tmp_path, "cases").write_text("{not json", encoding="utf-8")

    units, _, _ = _compute(engine, tmp_path)

    assert len(calls) == 2
    assert {unit.uri for unit in units} == {"tests/test_a.py", "tests/test_b.py"}
    # A miss rewrites a valid cache for the next launch.
    assert json.loads(semantic_cache.cache_file(tmp_path, "cases").read_text(encoding="utf-8"))["schema"] == 1


def test_collection_error_is_not_cached(tmp_path: Path, monkeypatch) -> None:
    engine = _make_engine(tmp_path)

    def fake_collect(engine_root: Path, paths):
        paths = tuple(str(path) for path in paths)
        if any("test_b" in path for path in paths):
            raise semantic_cases.CollectionError("E_PARSE", "collect", "boom", "trace")
        return [_FakeItem(f"{paths[0]}::test_a", engine_root / paths[0])], "9.0.2"

    monkeypatch.setattr(semantic_cases, "collect_items", fake_collect)

    units, _, _ = _compute(engine, tmp_path)

    assert {unit.uri for unit in units} == {"tests/test_a.py", "tests/test_b.py"}
    payload = json.loads(semantic_cache.cache_file(tmp_path, "cases").read_text(encoding="utf-8"))
    # The good file is cached; a transient collection error must be retried.
    assert "tests/test_a.py" in payload["units"]
    assert "tests/test_b.py" not in payload["units"]


def test_deleted_test_file_disappears_from_units(tmp_path: Path, monkeypatch) -> None:
    engine = _make_engine(tmp_path)
    calls = _install_collector(monkeypatch)
    _compute(engine, tmp_path)

    (engine / "tests" / "test_b.py").unlink()
    units, _, _ = _compute(engine, tmp_path)

    assert len(calls) == 1, "the unchanged file must still come from the cache"
    assert {unit.uri for unit in units} == {"tests/test_a.py"}
