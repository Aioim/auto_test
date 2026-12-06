"""测试数据层：数据生成、数据库访问、YAML 用例加载。

注意：不要把 :data:`data.db_helper.db_helper` 这个**全局实例**重导出成包属性
``data.db_helper`` —— 那会遮蔽同名子模块，``import data.db_helper as m`` 拿到
的是 ``DatabaseHelper`` 实例而不是模块（与 ``pages.components`` 当年的问题同类）。
需要默认实例请用 ``get_db_helper()``。
"""

from .data_faker import TestDataGenerator
from .db_helper import (
    DatabaseHelper,
    batch_insert_data,
    delete_data,
    execute_sql,
    get_db_helper,
    get_session,
    insert_data,
    update_data,
)
from .yaml_cases_loader import load_yaml_file

__all__ = [
    "DatabaseHelper",
    "TestDataGenerator",
    "batch_insert_data",
    "delete_data",
    "execute_sql",
    "get_db_helper",
    "get_session",
    "insert_data",
    "load_yaml_file",
    "update_data",
]
