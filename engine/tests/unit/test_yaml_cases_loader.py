"""P2: 重复 group 键必须报错（含文件与行号），不能静默覆盖。"""

from __future__ import annotations

import pytest

from data.yaml_cases_loader import InvalidYamlFormatError, load_yaml_file


def test_duplicate_top_level_group_raises_with_file_and_line(tmp_path):
    path = tmp_path / "cases.yaml"
    path.write_text(
        "login:\n  user: alice\nlogin:\n  user: bob\n",
        encoding="utf-8",
    )

    with pytest.raises(InvalidYamlFormatError) as exc_info:
        load_yaml_file(path)

    message = str(exc_info.value)
    assert str(path) in message
    assert "duplicate key 'login'" in message
    assert "line 3" in message


def test_duplicate_nested_key_raises(tmp_path):
    path = tmp_path / "nested.yaml"
    path.write_text(
        "group:\n  - name: first\n    name: second\n",
        encoding="utf-8",
    )

    with pytest.raises(InvalidYamlFormatError) as exc_info:
        load_yaml_file(path)

    message = str(exc_info.value)
    assert str(path) in message
    assert "line 3" in message


def test_duplicate_nested_group_key_raises(tmp_path):
    path = tmp_path / "nested_group.yaml"
    path.write_text(
        "outer:\n  sub:\n    a: 1\n  sub:\n    b: 2\n",
        encoding="utf-8",
    )

    with pytest.raises(InvalidYamlFormatError):
        load_yaml_file(path)


def test_valid_yaml_still_loads(tmp_path):
    path = tmp_path / "valid.yaml"
    path.write_text(
        "login:\n  - user: alice\n    password: secret\nlogout:\n  user: bob\n",
        encoding="utf-8",
    )

    data = load_yaml_file(path)

    assert data["login"] == [{"user": "alice", "password": "secret"}]
    assert data["logout"] == [{"user": "bob"}]
