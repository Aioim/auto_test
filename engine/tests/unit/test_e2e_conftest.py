"""e2e fixture 的失败判定回归：setup/teardown 失败也必须保留 trace/视频。"""

from __future__ import annotations

from types import SimpleNamespace

from tests.e2e.conftest import _test_failed


def _item(**phases):
    return SimpleNamespace(**phases)


def test_call_failure_is_detected():
    item = _item(rep_setup=None, rep_call=SimpleNamespace(failed=True), rep_teardown=None)

    assert _test_failed(item) is True


def test_setup_failure_is_detected():
    """浏览器/登录 fixture 失败时只有 rep_setup，旧实现会当成通过"""
    item = _item(rep_setup=SimpleNamespace(failed=True), rep_call=None, rep_teardown=None)

    assert _test_failed(item) is True


def test_all_passed_is_not_failed():
    item = _item(
        rep_setup=SimpleNamespace(failed=False),
        rep_call=SimpleNamespace(failed=False),
        rep_teardown=SimpleNamespace(failed=False),
    )

    assert _test_failed(item) is False
