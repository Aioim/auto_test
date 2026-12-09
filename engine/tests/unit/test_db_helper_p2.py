"""P2: db_helper sqlite 内存库缓存键、凭据摘要、死代码与注解。"""

from __future__ import annotations

import importlib
from contextlib import AbstractContextManager
from typing import get_type_hints

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from data.db_helper import DatabaseHelper

# ``data.db_helper`` 这个包属性会被 data/__init__.py 里的同名全局实例遮蔽，
# 必须用 importlib 拿到真正的模块对象。
db_helper_module = importlib.import_module("data.db_helper")


def test_sqlite_missing_database_url_and_engine_key_agree():
    helper = DatabaseHelper()

    assert helper.get_connection_string("sqlite") == "sqlite:///:memory:"

    engine = helper.get_engine("sqlite")
    key = next(iter(helper._engines))
    assert ":memory:" in key
    # database 省略与显式 :memory: 必须命中同一缓存键
    assert helper.get_engine("sqlite", database=":memory:") is engine

    helper.close_all()


def test_sqlite_relative_path_is_resolved_against_project_root(tmp_path, monkeypatch):
    """相对路径按 PROJECT_ROOT 解析：从仓库根 / engine 跑都落到同一个库文件"""
    from config import PROJECT_ROOT

    helper = DatabaseHelper()

    url = helper.get_connection_string("sqlite", database="test_data/app.db")

    assert url == f"sqlite:///{(PROJECT_ROOT / 'test_data/app.db').resolve().as_posix()}"
    # 两种写法（相对 / 绝对）指向同一个文件，必须命中同一个 engine 缓存键
    engine = helper.get_engine("sqlite", database="test_data/app.db")
    assert helper.get_engine("sqlite", database=str(PROJECT_ROOT / "test_data/app.db")) is engine
    helper.close_all()


def test_sqlite_memory_and_file_prefix_are_preserved():
    helper = DatabaseHelper()

    assert helper.resolve_sqlite_path(":memory:") == ":memory:"
    assert helper.resolve_sqlite_path(None) == ":memory:"
    assert helper.resolve_sqlite_path("file:memdb1?mode=memory") == "file:memdb1?mode=memory"


def test_sqlite_missing_database_reuses_one_memory_db():
    helper = DatabaseHelper()

    with helper.get_session("sqlite") as session:
        session.execute(text("CREATE TABLE only_once (id INTEGER)"))
        session.commit()

    with helper.get_session("sqlite") as session:
        rows = session.execute(text("SELECT name FROM sqlite_master WHERE name = 'only_once'")).fetchall()

    assert rows

    helper.close_all()


def test_engine_cache_key_includes_credential_digest_without_plaintext():
    helper = DatabaseHelper()
    password = "s3cret-value"

    first = helper.get_engine("sqlite", user="alice", password=password)
    same = helper.get_engine("sqlite", user="alice", password=password)
    rotated = helper.get_engine("sqlite", user="alice", password="rotated-value")

    assert first is same
    assert first is not rotated

    keys = list(helper._engines)
    assert all(password not in key and "rotated-value" not in key for key in keys)

    helper.close_all()


def test_module_get_session_annotation_matches_context_manager():
    hints = get_type_hints(db_helper_module.get_session)

    assert hints["return"] == AbstractContextManager[Session]


def test_dead_connection_and_session_helpers_removed():
    assert not hasattr(DatabaseHelper, "get_connection")
    assert not hasattr(DatabaseHelper, "close_connections")

    helper = DatabaseHelper()
    assert not hasattr(helper, "_connections")
    assert not hasattr(helper, "_sessions")


def test_invalid_db_type_still_rejected():
    helper = DatabaseHelper()

    with pytest.raises(ValueError, match="Unsupported database type"):
        helper.get_connection_string("oracle")
