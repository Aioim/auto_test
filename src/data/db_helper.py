"""
数据库操作辅助类

提供通用的数据库连接和操作方法，支持MySQL、PostgreSQL、SQLite等常见数据库。
"""
from __future__ import annotations
import re
from typing import Optional, Dict, Any, List
from contextlib import contextmanager
try:
    import pymysql
except ImportError:
    pymysql = None

try:
    import psycopg2
except ImportError:
    psycopg2 = None

try:
    import sqlite3
except ImportError:
    sqlite3 = None
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.exc import SQLAlchemyError
from logger import logger


class DatabaseHelper:
    """
    数据库操作辅助类
    
    提供数据库连接、查询、执行等通用方法
    """
    
    # 数据库类型映射
    DB_TYPES = {
        'mysql': 'mysql+pymysql',
        'postgresql': 'postgresql+psycopg2',
        'sqlite': 'sqlite'
    }

    # SQL 标识符白名单正则（仅允许字母、数字、下划线，必须以字母或下划线开头）
    _IDENTIFIER_RE = re.compile(r'^[a-zA-Z_][a-zA-Z0-9_]*$')

    # condition 中禁止出现的危险 token（防止注入 / 多语句执行）
    _CONDITION_FORBIDDEN = (
        (";", "语句分隔符，可能执行多条语句"),
        ("--", "SQL 行注释，可截断后续条件"),
        ("/*", "块注释起始"),
        ("*/", "块注释结束"),
        ("#", "MySQL 行注释"),
    )

    # condition 中禁止出现的关键字（防止用 OR / UNION 绕过条件）
    # 使用 \b 词边界，避免误伤 org_id、order_no 之类的普通列名
    _CONDITION_KEYWORDS = tuple(
        re.compile(rf"\b{kw}\b", re.IGNORECASE)
        for kw in (
            "OR", "UNION", "SELECT", "INSERT", "UPDATE", "DELETE",
            "DROP", "TRUNCATE", "ALTER", "CREATE", "EXEC", "EXECUTE",
            "SLEEP", "BENCHMARK", "LOAD_FILE", "OUTFILE",
        )
    )

    @staticmethod
    def _validate_identifier(name: str, context: str = "identifier",
                             allow_qualified: bool = False) -> str:
        """
        验证 SQL 标识符（表名、列名）安全，防止注入。

        Args:
            name: 待校验标识符
            context: 错误信息中的上下文描述
            allow_qualified: 是否允许 ``schema.table`` 形式（最多两段）
        """
        if not name or not isinstance(name, str):
            raise ValueError(f"Invalid SQL {context}: 不能为空")

        parts = name.split(".") if allow_qualified else [name]
        if allow_qualified and len(parts) > 2:
            raise ValueError(
                f"Invalid SQL {context}: '{name}'。最多支持 schema.table 两段形式"
            )
        for part in parts:
            if not DatabaseHelper._IDENTIFIER_RE.match(part):
                raise ValueError(
                    f"Invalid SQL {context}: '{name}'. "
                    f"Only alphanumeric characters and underscores are allowed."
                )
        return name

    @classmethod
    def _validate_identifiers(cls, names: list, context: str = "identifiers") -> None:
        """批量验证 SQL 标识符"""
        for name in names:
            cls._validate_identifier(name, context)

    @classmethod
    def _validate_condition(cls, condition: str,
                            params: Optional[Dict[str, Any]] = None) -> None:
        """
        校验 UPDATE/DELETE 的 WHERE 条件，防止 SQL 注入。

        规则：
        1. 不允许为空（避免无条件全表更新/删除）
        2. 不允许出现语句分隔符、注释符（``;`` ``--`` ``/*`` ``*/`` ``#``）
        3. 不允许出现引号字面量，所有值必须通过 ``:name`` 绑定参数传入
        4. condition 中出现的 ``:name`` 必须都能在 params 中找到

        Raises:
            ValueError: 校验失败
        """
        if not condition or not condition.strip():
            raise ValueError(
                "condition 不能为空：禁止无条件 UPDATE/DELETE 整表"
            )

        for token, reason in cls._CONDITION_FORBIDDEN:
            if token in condition:
                raise ValueError(
                    f"condition 含非法字符 {token!r}（{reason}），疑似 SQL 注入：{condition!r}"
                )

        for kw_re in cls._CONDITION_KEYWORDS:
            m = kw_re.search(condition)
            if m:
                raise ValueError(
                    f"condition 含禁止关键字 {m.group(0)!r}，疑似 SQL 注入：{condition!r}"
                )

        if "'" in condition or '"' in condition:
            raise ValueError(
                "condition 禁止包含引号字面量，请改用 :name 绑定参数："
                f"{condition!r}"
            )

        # 提取绑定参数名（(?<!:) 用于排除 PostgreSQL 的 ::type 强制转换）
        placeholders = set(re.findall(r"(?<!:):([a-zA-Z_][a-zA-Z0-9_]*)", condition))
        if placeholders:
            provided = params or {}
            missing = sorted(p for p in placeholders if p not in provided)
            if missing:
                raise ValueError(
                    f"condition 中的绑定参数 {missing} 未在 params 中提供"
                )
        elif params:
            logger.warning(
                "condition 未使用任何绑定参数，但传入了 params=%s，参数将被忽略",
                sorted(params),
            )
    
    def __init__(self):
        """
        初始化数据库辅助类
        """
        self._connections: Dict[str, Any] = {}
        self._engines: Dict[str, Any] = {}
        self._sessions: Dict[str, Any] = {}
    
    def get_connection_string(self, db_type: str, host: Optional[str] = None, port: Optional[int] = None,
                             database: Optional[str] = None, user: Optional[str] = None,
                             password: Optional[str] = None, **kwargs) -> str:
        """
        生成数据库连接字符串
        
        Args:
            db_type: 数据库类型 (mysql, postgresql, sqlite)
            host: 数据库主机
            port: 数据库端口
            database: 数据库名称
            user: 数据库用户
            password: 数据库密码
            **kwargs: 其他连接参数
            
        Returns:
            str: 数据库连接字符串
        """
        # 参数验证
        if not db_type:
            raise ValueError("Database type is required")
        
        if db_type not in self.DB_TYPES:
            raise ValueError(f"Unsupported database type: {db_type}")
        
        # 验证必要参数
        if db_type != 'sqlite':
            if not host:
                raise ValueError("Host is required for non-SQLite databases")
            if not database:
                raise ValueError("Database name is required for non-SQLite databases")

        if db_type == 'sqlite':
            # SQLite 连接字符串
            db_path = database or ':memory:'
            return f"{self.DB_TYPES[db_type]}:///{db_path}"

        # 使用 URL.create 构造连接串：自动对用户名/密码做转义，
        # 避免密码含 @ / : # 等字符时连接串被破坏
        query = {"connect_timeout": "30", **{k: str(v) for k, v in kwargs.items()}}
        url = URL.create(
            drivername=self.DB_TYPES[db_type],
            username=user,
            password=password,
            host=host,
            port=int(port) if port is not None else None,
            database=database,
            query=query,
        )
        # hide_password=False：此处生成的是用于建立连接的真实 DSN，必须保留密码
        return url.render_as_string(hide_password=False)
    
    def get_engine(self, db_type: str, host: Optional[str] = None, port: Optional[int] = None,
                  database: Optional[str] = None, user: Optional[str] = None,
                  password: Optional[str] = None, **kwargs) -> Any:
        """
        获取数据库引擎
        
        Args:
            db_type: 数据库类型 (mysql, postgresql, sqlite)
            host: 数据库主机
            port: 数据库端口
            database: 数据库名称
            user: 数据库用户
            password: 数据库密码
            **kwargs: 其他连接参数
            
        Returns:
            Any: SQLAlchemy 引擎对象
        """
        # 生成连接字符串
        conn_str = self.get_connection_string(
            db_type, host, port, database, user, password, **kwargs
        )
        
        # 检查是否已经存在该连接的引擎
        key = f"{db_type}_{host or 'localhost'}_{port or 'default'}_{database or 'default'}"
        if key not in self._engines:
            # 创建新的引擎
            logger.debug(f"Creating new database engine for: {key}")
            engine_kwargs = {"pool_pre_ping": True}
            if db_type != "sqlite":
                engine_kwargs.update({"pool_size": 10, "max_overflow": 20})
            self._engines[key] = create_engine(conn_str, **engine_kwargs)
        
        return self._engines[key]
    
    @contextmanager
    def get_session(self, db_type: str, host: Optional[str] = None, port: Optional[int] = None,
                   database: Optional[str] = None, user: Optional[str] = None,
                   password: Optional[str] = None, **kwargs) -> Session:
        """
        获取数据库会话（上下文管理器）
        
        Args:
            db_type: 数据库类型 (mysql, postgresql, sqlite)
            host: 数据库主机
            port: 数据库端口
            database: 数据库名称
            user: 数据库用户
            password: 数据库密码
            **kwargs: 其他连接参数
            
        Yields:
            Session: SQLAlchemy 会话对象
        """
        engine = self.get_engine(
            db_type, host, port, database, user, password, **kwargs
        )
        
        # 创建会话工厂
        SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        session = SessionLocal()
        
        try:
            yield session
            session.commit()
        except SQLAlchemyError as e:
            session.rollback()
            logger.error(f"Database session error: {e}")
            raise
        finally:
            session.close()
    
    def execute_sql(self, db_type: str, sql: str, params: Optional[Dict[str, Any]] = None,
                   host: Optional[str] = None, port: Optional[int] = None,
                   database: Optional[str] = None, user: Optional[str] = None,
                   password: Optional[str] = None, **kwargs) -> List[Dict[str, Any]]:
        """
        执行SQL语句
        
        Args:
            db_type: 数据库类型 (mysql, postgresql, sqlite)
            sql: SQL语句
            params: SQL参数
            host: 数据库主机
            port: 数据库端口
            database: 数据库名称
            user: 数据库用户
            password: 数据库密码
            **kwargs: 其他连接参数
            
        Returns:
            List[Dict[str, Any]]: 查询结果
        """
        with self.get_session(
            db_type, host, port, database, user, password, **kwargs
        ) as session:
            try:
                result = session.execute(text(sql), params or {})
                
                # 处理结果
                if result.returns_rows:
                    # 查询语句，返回结果集
                    columns = result.keys()
                    return [dict(zip(columns, row)) for row in result]
                else:
                    # 非查询语句，返回空列表
                    return []
            except SQLAlchemyError as e:
                logger.error(f"SQL execution error: {e}")
                raise
    
    def insert_data(self, db_type: str, table: str, data: Dict[str, Any],
                   host: Optional[str] = None, port: Optional[int] = None,
                   database: Optional[str] = None, user: Optional[str] = None,
                   password: Optional[str] = None, **kwargs) -> int:
        """
        插入数据
        
        Args:
            db_type: 数据库类型 (mysql, postgresql, sqlite)
            table: 表名
            data: 要插入的数据
            host: 数据库主机
            port: 数据库端口
            database: 数据库名称
            user: 数据库用户
            password: 数据库密码
            **kwargs: 其他连接参数
            
        Returns:
            int: 影响的行数
        """
        # 验证标识符（表名允许 schema.table 形式）
        self._validate_identifier(table, "table name", allow_qualified=True)
        self._validate_identifiers(list(data.keys()), "column name")
        if not data:
            raise ValueError("data 不能为空")
        # 生成插入语句
        columns = ', '.join(data.keys())
        placeholders = ', '.join([f':{k}' for k in data.keys()])
        sql = f"INSERT INTO {table} ({columns}) VALUES ({placeholders})"

        with self.get_session(
            db_type, host, port, database, user, password, **kwargs
        ) as session:
            try:
                result = session.execute(text(sql), data)
                return result.rowcount
            except SQLAlchemyError as e:
                logger.error(f"Insert data error: {e}")
                raise

    def update_data(self, db_type: str, table: str, data: Dict[str, Any],
                   condition: str, condition_params: Optional[Dict[str, Any]] = None,
                   host: Optional[str] = None, port: Optional[int] = None,
                   database: Optional[str] = None, user: Optional[str] = None,
                   password: Optional[str] = None, **kwargs) -> int:
        """
        Update data.

        Args:
            db_type: Database type (mysql, postgresql, sqlite)
            table: Table name
            data: Data to update
            condition: WHERE clause (must be parameterized, e.g. "id = :cond_id")
            condition_params: Condition parameters
            host: Database host
            port: Database port
            database: Database name
            user: Database user
            password: Database password
            **kwargs: Additional connection parameters

        Returns:
            int: Number of rows affected
        """
        # 验证标识符（表名允许 schema.table 形式）
        self._validate_identifier(table, "table name", allow_qualified=True)
        self._validate_identifiers(list(data.keys()), "column name")
        if not data:
            raise ValueError("data 不能为空")

        # 合并参数后严格校验 condition（防止 SQL 注入 / 无条件更新）
        params = {**data, **(condition_params or {})}
        self._validate_condition(condition, params)

        # 生成更新语句
        set_clause = ', '.join([f"{k} = :{k}" for k in data.keys()])
        sql = f"UPDATE {table} SET {set_clause} WHERE {condition}"

        with self.get_session(
            db_type, host, port, database, user, password, **kwargs
        ) as session:
            try:
                result = session.execute(text(sql), params)
                return result.rowcount
            except SQLAlchemyError as e:
                logger.error(f"Update data error: {e}")
                raise

    def delete_data(self, db_type: str, table: str, condition: str,
                   condition_params: Optional[Dict[str, Any]] = None,
                   host: Optional[str] = None, port: Optional[int] = None,
                   database: Optional[str] = None, user: Optional[str] = None,
                   password: Optional[str] = None, **kwargs) -> int:
        """
        Delete data.

        Args:
            db_type: Database type (mysql, postgresql, sqlite)
            table: Table name
            condition: WHERE clause (must be parameterized)
            condition_params: Condition parameters
            host: Database host
            port: Database port
            database: Database name
            user: Database user
            password: Database password
            **kwargs: Additional connection parameters

        Returns:
            int: Number of rows affected
        """
        # 验证标识符（表名允许 schema.table 形式）
        self._validate_identifier(table, "table name", allow_qualified=True)
        # 严格校验 condition（防止 SQL 注入 / 无条件删除整表）
        self._validate_condition(condition, condition_params or {})

        # 生成删除语句
        sql = f"DELETE FROM {table} WHERE {condition}"
        
        with self.get_session(
            db_type, host, port, database, user, password, **kwargs
        ) as session:
            try:
                result = session.execute(text(sql), condition_params or {})
                return result.rowcount
            except SQLAlchemyError as e:
                logger.error(f"Delete data error: {e}")
                raise
    
    def batch_insert_data(self, db_type: str, table: str, data_list: List[Dict[str, Any]],
                        host: Optional[str] = None, port: Optional[int] = None,
                        database: Optional[str] = None, user: Optional[str] = None,
                        password: Optional[str] = None, **kwargs) -> int:
        """
        批量插入数据
        
        Args:
            db_type: 数据库类型 (mysql, postgresql, sqlite)
            table: 表名
            data_list: 要插入的数据列表
            host: 数据库主机
            port: 数据库端口
            database: 数据库名称
            user: 数据库用户
            password: 数据库密码
            **kwargs: 其他连接参数
            
        Returns:
            int: 影响的行数
        """
        if not data_list:
            return 0

        # 验证标识符（表名允许 schema.table 形式）
        self._validate_identifier(table, "table name", allow_qualified=True)
        self._validate_identifiers(list(data_list[0].keys()), "column name")
        # 获取所有字段名
        columns = list(data_list[0].keys())

        # 校验所有行字段与首行一致，避免 KeyError 或错列写入
        expected = set(columns)
        for idx, row in enumerate(data_list[1:], start=1):
            if not isinstance(row, dict):
                raise ValueError(f"data_list[{idx}] 不是 dict: {type(row).__name__}")
            if set(row.keys()) != expected:
                raise ValueError(
                    f"data_list[{idx}] 字段与首行不一致: "
                    f"多出={sorted(set(row) - expected)}, 缺少={sorted(expected - set(row))}"
                )
        columns_str = ', '.join(columns)
        
        # 生成占位符
        placeholders = []
        params = {}
        
        for i, data in enumerate(data_list):
            row_placeholders = []
            for col in columns:
                param_name = f"{col}_{i}"
                row_placeholders.append(f":{param_name}")
                params[param_name] = data[col]
            placeholders.append(f"({', '.join(row_placeholders)})")
        
        # 生成批量插入语句
        placeholders_str = ', '.join(placeholders)
        sql = f"INSERT INTO {table} ({columns_str}) VALUES {placeholders_str}"
        
        with self.get_session(
            db_type, host, port, database, user, password, **kwargs
        ) as session:
            try:
                result = session.execute(text(sql), params)
                return result.rowcount
            except SQLAlchemyError as e:
                logger.error(f"Batch insert data error: {e}")
                raise
    
    def get_connection(self, db_type: str, host: Optional[str] = None, port: Optional[int] = None,
                      database: Optional[str] = None, user: Optional[str] = None,
                      password: Optional[str] = None, **kwargs) -> Any:
        """
        获取数据库原始连接
        
        Args:
            db_type: 数据库类型 (mysql, postgresql, sqlite)
            host: 数据库主机
            port: 数据库端口
            database: 数据库名称
            user: 数据库用户
            password: 数据库密码
            **kwargs: 其他连接参数
            
        Returns:
            Any: 数据库连接对象
        """
        # 生成连接键
        key = f"{db_type}_{host or 'localhost'}_{port or 'default'}_{database or 'default'}"
        
        if key not in self._connections:
            # 创建新的连接
            logger.debug(f"Creating new database connection for: {key}")
            
            if db_type == 'mysql':
                # MySQL 连接
                if pymysql is None:
                    raise ImportError("pymysql is not installed. Please install it with 'pip install pymysql'")
                self._connections[key] = pymysql.connect(
                    host=host,
                    port=port or 3306,
                    user=user,
                    password=password,
                    database=database,
                    **kwargs
                )
            elif db_type == 'postgresql':
                # PostgreSQL 连接
                if psycopg2 is None:
                    raise ImportError("psycopg2 is not installed. Please install it with 'pip install psycopg2-binary'")
                self._connections[key] = psycopg2.connect(
                    host=host,
                    port=port or 5432,
                    user=user,
                    password=password,
                    database=database,
                    **kwargs
                )
            elif db_type == 'sqlite':
                # SQLite 连接
                if sqlite3 is None:
                    raise ImportError("sqlite3 is not available in this Python installation")
                db_path = database or ':memory:'
                self._connections[key] = sqlite3.connect(db_path, **kwargs)
            else:
                raise ValueError(f"Unsupported database type: {db_type}")
        
        return self._connections[key]
    
    def close_connections(self):
        """
        关闭所有数据库连接
        """
        for key, conn in self._connections.items():
            try:
                conn.close()
                logger.debug(f"Closed database connection: {key}")
            except Exception as e:
                logger.warning(f"Error closing connection {key}: {e}")
        
        # 清空连接字典
        self._connections.clear()
    
    def close_engines(self):
        """
        关闭所有数据库引擎
        """
        for key, engine in self._engines.items():
            try:
                engine.dispose()
                logger.debug(f"Disposed database engine: {key}")
            except Exception as e:
                logger.warning(f"Error disposing engine {key}: {e}")
        
        # 清空引擎字典
        self._engines.clear()
    
    def close_all(self):
        """
        关闭所有数据库连接和引擎
        """
        self.close_connections()
        self.close_engines()


# 创建全局数据库辅助实例
db_helper = DatabaseHelper()


# 便捷函数
def get_db_helper() -> DatabaseHelper:
    """
    获取数据库辅助实例
    
    Returns:
        DatabaseHelper: 数据库辅助实例
    """
    return db_helper


def execute_sql(db_type: str, sql: str, params: Optional[Dict[str, Any]] = None,
               host: Optional[str] = None, port: Optional[int] = None,
               database: Optional[str] = None, user: Optional[str] = None,
               password: Optional[str] = None, **kwargs) -> List[Dict[str, Any]]:
    """
    执行SQL语句的便捷函数
    
    Args:
        db_type: 数据库类型 (mysql, postgresql, sqlite)
        sql: SQL语句
        params: SQL参数
        host: 数据库主机
        port: 数据库端口
        database: 数据库名称
        user: 数据库用户
        password: 数据库密码
        **kwargs: 其他连接参数
        
    Returns:
        List[Dict[str, Any]]: 查询结果
    """
    return db_helper.execute_sql(
        db_type, sql, params, host, port, database, user, password, **kwargs
    )


def insert_data(db_type: str, table: str, data: Dict[str, Any],
               host: Optional[str] = None, port: Optional[int] = None,
               database: Optional[str] = None, user: Optional[str] = None,
               password: Optional[str] = None, **kwargs) -> int:
    """
    插入数据的便捷函数
    
    Args:
        db_type: 数据库类型 (mysql, postgresql, sqlite)
        table: 表名
        data: 要插入的数据
        host: 数据库主机
        port: 数据库端口
        database: 数据库名称
        user: 数据库用户
        password: 数据库密码
        **kwargs: 其他连接参数
        
    Returns:
        int: 影响的行数
    """
    return db_helper.insert_data(
        db_type, table, data, host, port, database, user, password, **kwargs
    )


def update_data(db_type: str, table: str, data: Dict[str, Any],
               condition: str, condition_params: Optional[Dict[str, Any]] = None,
               host: Optional[str] = None, port: Optional[int] = None,
               database: Optional[str] = None, user: Optional[str] = None,
               password: Optional[str] = None, **kwargs) -> int:
    """
    更新数据的便捷函数
    
    Args:
        db_type: 数据库类型 (mysql, postgresql, sqlite)
        table: 表名
        data: 要更新的数据
        condition: 更新条件
        condition_params: 条件参数
        host: 数据库主机
        port: 数据库端口
        database: 数据库名称
        user: 数据库用户
        password: 数据库密码
        **kwargs: 其他连接参数
        
    Returns:
        int: 影响的行数
    """
    return db_helper.update_data(
        db_type, table, data, condition, condition_params, host, port, database, user, password, **kwargs
    )


def delete_data(db_type: str, table: str, condition: str,
               condition_params: Optional[Dict[str, Any]] = None,
               host: Optional[str] = None, port: Optional[int] = None,
               database: Optional[str] = None, user: Optional[str] = None,
               password: Optional[str] = None, **kwargs) -> int:
    """
    删除数据的便捷函数
    
    Args:
        db_type: 数据库类型 (mysql, postgresql, sqlite)
        table: 表名
        condition: 删除条件
        condition_params: 条件参数
        host: 数据库主机
        port: 数据库端口
        database: 数据库名称
        user: 数据库用户
        password: 数据库密码
        **kwargs: 其他连接参数
        
    Returns:
        int: 影响的行数
    """
    return db_helper.delete_data(
        db_type, table, condition, condition_params, host, port, database, user, password, **kwargs
    )


def get_session(db_type: str, host: Optional[str] = None, port: Optional[int] = None,
               database: Optional[str] = None, user: Optional[str] = None,
               password: Optional[str] = None, **kwargs) -> Session:
    """
    获取数据库会话的便捷函数
    
    Args:
        db_type: 数据库类型 (mysql, postgresql, sqlite)
        host: 数据库主机
        port: 数据库端口
        database: 数据库名称
        user: 数据库用户
        password: 数据库密码
        **kwargs: 其他连接参数
        
    Returns:
        Session: SQLAlchemy 会话对象
    """
    return db_helper.get_session(
        db_type, host, port, database, user, password, **kwargs
    )


def batch_insert_data(db_type: str, table: str, data_list: List[Dict[str, Any]],
                     host: Optional[str] = None, port: Optional[int] = None,
                     database: Optional[str] = None, user: Optional[str] = None,
                     password: Optional[str] = None, **kwargs) -> int:
    """
    批量插入数据的便捷函数
    
    Args:
        db_type: 数据库类型 (mysql, postgresql, sqlite)
        table: 表名
        data_list: 要插入的数据列表
        host: 数据库主机
        port: 数据库端口
        database: 数据库名称
        user: 数据库用户
        password: 数据库密码
        **kwargs: 其他连接参数
        
    Returns:
        int: 影响的行数
    """
    return db_helper.batch_insert_data(
        db_type, table, data_list, host, port, database, user, password, **kwargs
    )