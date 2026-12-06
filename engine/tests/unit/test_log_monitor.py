"""scripts/log_monitor.py 的泄露检测回归（不启动监控线程）。"""

from __future__ import annotations

from pathlib import Path

from scripts.log_monitor import RealtimeLogMonitor


def _monitor(tmp_path: Path) -> RealtimeLogMonitor:
    return RealtimeLogMonitor(tmp_path)


def test_fully_masked_line_is_not_a_leak(tmp_path):
    monitor = _monitor(tmp_path)

    monitor._scan_content("password=******", tmp_path / "app.log", 1)

    assert monitor.stats["leaks_found"] == 0


def test_masked_field_does_not_hide_unmasked_field_on_same_line(tmp_path):
    """一行里同时有 password=****** 和裸 token 时必须继续报 token。"""
    monitor = _monitor(tmp_path)

    monitor._scan_content(
        "login password=****** token=abcdefghijklmnopqrstuvwxyz123456",
        tmp_path / "app.log",
        1,
    )

    assert monitor.stats["leaks_found"] == 1


def test_rotated_log_files_are_scanned(tmp_path):
    """轮转后的 app.log.1 / app.log.2026-12-04 不能成为监控盲区。"""
    (tmp_path / "app.log.1").write_text("password=hunter2hunter2\n", encoding="utf-8")
    (tmp_path / "app.log.2026-12-04").write_text("api_key=abcdefghijklmnopqrstuvwx\n", encoding="utf-8")
    monitor = _monitor(tmp_path)

    monitor._scan_log_files()

    assert monitor.stats["files_scanned"] == 2
    assert monitor.stats["leaks_found"] == 2
