"""App data format: v2 detection, legacy archive, status."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from autotest_core.appdata import (
    APP_DATA_SCHEMA,
    FORMAT_FILE,
    app_data_status,
    archive_app_data,
    ensure_app_data,
)

from tests.helpers import new_temp_dir


def test_empty_directory_gets_format() -> None:
    root = new_temp_dir() / "appdata"
    result = ensure_app_data(root)
    assert result == root
    data = json.loads((root / FORMAT_FILE).read_text(encoding="utf-8"))
    assert data["schema"] == APP_DATA_SCHEMA
    assert app_data_status(root)["current"] is True


def test_current_format_is_untouched() -> None:
    root = new_temp_dir() / "appdata"
    root.mkdir()
    (root / FORMAT_FILE).write_text('{"schema": 2}', encoding="utf-8")
    marker = root / "runs" / "x.json"
    marker.parent.mkdir()
    marker.write_text("{}", encoding="utf-8")
    ensure_app_data(root)
    assert marker.exists()
    assert (root / FORMAT_FILE).read_text(encoding="utf-8") == '{"schema": 2}'


def test_legacy_directory_is_archived() -> None:
    root = new_temp_dir() / "appdata"
    root.mkdir()
    (root / FORMAT_FILE).write_text('{"schema": 1}', encoding="utf-8")
    (root / "trust.json").write_text("legacy", encoding="utf-8")
    now = datetime(2026, 12, 11, 19, 30, tzinfo=UTC)
    backup = archive_app_data(root, now=now)
    assert backup.name == "appdata.bak-20261211-193000"
    assert (backup / "trust.json").read_text(encoding="utf-8") == "legacy"
    assert json.loads((root / FORMAT_FILE).read_text(encoding="utf-8"))["schema"] == 2


def test_ensure_app_data_archives_mismatch() -> None:
    root = new_temp_dir() / "appdata"
    root.mkdir()
    (root / "registry.json").write_text("{}", encoding="utf-8")
    ensure_app_data(root)
    assert app_data_status(root)["current"] is True
    backups = list(root.parent.glob("appdata.bak-*"))
    assert backups
    assert (backups[0] / "registry.json").exists()


def test_status_reports_legacy() -> None:
    root = new_temp_dir() / "appdata"
    root.mkdir()
    status = app_data_status(root)
    assert status["exists"] is True
    assert status["current"] is False
    assert status["legacy"] is True
