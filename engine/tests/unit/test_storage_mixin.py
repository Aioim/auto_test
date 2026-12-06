"""StorageMixin 路径语义回归（FakePage）。"""

from __future__ import annotations

from pathlib import Path

from pages.mixins.interaction import StorageMixin


class _FakeContext:
    def storage_state(self, path=None):
        assert path is not None
        Path(path).write_text("{}", encoding="utf-8")
        return {}


class _FakePage:
    context = _FakeContext()


class _Host(StorageMixin):
    def __init__(self) -> None:
        self.page = _FakePage()

    def _require_page(self, capability: str) -> None:
        return None


def test_save_storage_state_returns_absolute_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    host = _Host()

    saved = host.save_storage_state("relative/state.json")

    assert saved.is_absolute()
    assert saved == (tmp_path / "relative/state.json").resolve()
    assert saved.is_file()
