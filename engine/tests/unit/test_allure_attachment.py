"""P2: allure 附件兜底不得让用例失败；attach_file 根目录与大小限制。"""

from __future__ import annotations

import pytest

from utils import allure_attachment
from utils.allure_attachment import attach_file, attach_text


def test_attach_error_fallback_failure_only_logs(monkeypatch):
    def broken_attach(*_args, **_kwargs):
        raise RuntimeError("allure backend unavailable")

    monkeypatch.setattr(allure_attachment.allure, "attach", broken_attach)

    # 主 attach 与兜底 attach 都失败时也不能向调用方抛异常
    attach_text("hello")


def test_attach_file_rejects_path_outside_project_root(monkeypatch, tmp_path):
    # 显式钉住"项目根"，不依赖 tmp_path 恰好落在工程目录之外（沙箱/CI 下会变）
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.setattr(allure_attachment, "PROJECT_ROOT", project)
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"data")

    with pytest.raises(ValueError, match="项目根目录"):
        attach_file(str(outside))


def test_attach_file_rejects_oversized_file(monkeypatch, tmp_path):
    monkeypatch.setattr(allure_attachment, "PROJECT_ROOT", tmp_path.resolve())
    monkeypatch.setattr(allure_attachment, "MAX_ATTACHMENT_SIZE", 4)

    too_big = tmp_path / "big.bin"
    too_big.write_bytes(b"12345")

    with pytest.raises(ValueError, match="上限"):
        allure_attachment.AllureAttachment.file(str(too_big))


def test_attach_file_within_root_still_attaches(monkeypatch, tmp_path):
    monkeypatch.setattr(allure_attachment, "PROJECT_ROOT", tmp_path.resolve())
    target = tmp_path / "data.json"
    target.write_text('{"ok": true}', encoding="utf-8")
    calls: list[tuple[bytes, dict]] = []

    def fake_attach(data, **kwargs):
        calls.append((data, kwargs))

    monkeypatch.setattr(allure_attachment.allure, "attach", fake_attach)

    attach_file(str(target), name="payload")

    assert calls
    assert calls[0][0] == b'{"ok": true}'
    assert calls[0][1]["name"] == "payload"
