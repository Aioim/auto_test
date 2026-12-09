"""
数据库操作辅助类

提供通用的数据库连接和操作方法，支持MySQL、PostgreSQL、SQLite等常见数据库。
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Any, cast

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from logger import logger


def resolve_db_config() -> dict[str, Any] | None:
    """
    解析数据库连接配置：``settings.database`` 与旧的 ``DB_*`` 环境变量**逐字段合并**。

    历史行为是"要么整段用配置系统，要么整段回退 DB_*"：只要
    ``settings.database`` 少一个键（例如 YAML 里只写了 host/name，user 走
    ``DB_USER``），整段配置就被丢弃、回退到裸环境变量，结果 fixture 莫名 skip。

    返回 ``None`` 表示"没有配置数据库"，调用方应据此 skip 而不是拿空配置去连。
    返回的字典可直接作为 ``DatabaseHelper(defaults=...)`` 的入参。
    """
    import os

    from config import settings

    db_port = os.getenv("DB_PORT")
    legacy: dict[str, Any] = {
        "db_type": (os.getenv("DB_TYPE") or "mysql").lower(),
        "host": os.getenv("DB_HOST") or None,
        "port": int(db_port) if db_port else None,
        "database": os.getenv("DB_NAME") or None,
        "user": os.getenv("DB_USER") or None,
        "password": os.getenv("DB_PASSWORD") or None,
    }

    conf = getattr(settings, "database", None)
    resolved: dict[str, Any] = {}
    if conf is not None and hasattr(conf, "connect_kwargs"):
        resolved = {key: value for key, value in conf.connect_kwargs().items() if value not in (None, "")}

    # 配置系统优先，缺失字段由旧 DB_* 补位（而不是整段丢弃）
    merged: dict[str, Any] = {key: value for key, value in legacy.items() if value not in (None, "")}
    merged.update(resolved)
    db_type = str(merged.get("db_type") or "mysql").lower()
    merged["db_type"] = db_type

    if db_type == "sqlite":
        return merged if merged.get("database") else None
    if merged.get("host") and merged.get("database") and merged.get("user"):
        return merged
    return None


class DatabaseHelper:
    """
    数据库操作辅助类

    提供数据库连接、查询、执行等通用方法
    """

    # 数据库类型映射
    DB_TYPES = {"mysql": "mysql+pymysql", "postgresql": "postgresql+psycopg2", "sqlite": "sqlite"}

    # 批量插入每块的行业数：避免超过 SQLite/其他数据库的绑定参数上限
    _BATCH_INSERT_CHUNK = 500

    # SQL 标识符白名单正则（仅允许字母、数字、下划线，必须以字母或下划线开头）
    _IDENTIFIER_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")

    # condition 中禁止出现的危险 token（防止注入 / 多语句执行）
    _CONDITION_FORBIDDEN = (
        (";", "语句分隔符，可能执行多条语句"),
        ("--", "SQL 行注释，可截断后续条件"),
        ("/*", "块注释起始"),
        ("*/", "块注释结束"),
        ("#", "MySQL 行注释"),
        ("`", "反引号标识符，可能绕过列名校验"),
    )

    # condition 中禁止出现的关键字（防止用 OR / UNION 绕过条件）
    # 使用 \b 词边界，避免误伤 org_id、order_no 之类的普通列名。
    # 注意 ``_`` 是单词字符：``pg_sleep`` 不会被 ``\bSLEEP\b`` 命中，
    # 所以数据库特有的时间盲注函数必须整体列出来。
    _CONDITION_KEYWORDS = tuple(
        re.compile(rf"\b{kw}\b", re.IGNORECASE)
        for kw in (
            "OR",
            "UNION",
            "SELECT",
            "INSERT",
            "UPDATE",
            "DELETE",
            "DROP",
            "TRUNCATE",
            "ALTER",
            "CREATE",
            "EXEC",
            "EXECUTE",
            "SLEEP",
            "BENCHMARK",
            "LOAD_FILE",
            "OUTFILE",
            # 时间盲注 / 文件读写 / 命令执行（PostgreSQL / MySQL / SQL Server）
            "PG_SLEEP",
            "PG_SLEEP_FOR",
            "PG_READ_FILE",
            "PG_LS_DIR",
            "PG_TERMINATE_BACKEND",
            "DBLINK",
            "GET_LOCK",
            "MASTER_POS_WAIT",
            "WAITFOR",
            "XP_CMDSHELL",
            "LO_IMPORT",
            "LO_EXPORT",
            "COPY",
        )
    )

    # 恒真式（等价于无条件 UPDATE/DELETE）的三种典型写法。
    # 旧的"禁止空条件"只挡住了空字符串，``1 = 1`` / ``TRUE`` / ``id = id``
    # 全部能通过，测试里甚至用 ``1 = 1`` 删全表。
    _TAUTOLOGY_BOOL = re.compile(r"(?i)^\s*\(*\s*(?:true|1)\s*\)*\s*$")
    _TAUTOLOGY_SELF_COMPARE = re.compile(
        r"(?i)(?<![\w.])\(*\s*([a-z_]\w*)\s*\)*\s*(?:=|==|<>|!=|<=|>=|<|>)\s*\(*\s*\1\s*\)*(?![\w])"
    )
    _TAUTOLOGY_LITERAL_COMPARE = re.compile(
        r"(?<![\w.])(-?\d+(?:\.\d+)?)\s*(?:=|==|<>|!=|<=|>=|<|>)\s*"
        r"(-?\d+(?:\.\d+)?)(?![\w.])"
    )
    _TAUTOLOGY_NOT_LITERAL = re.compile(r"(?i)\bNOT\s+(?:TRUE|FALSE|NULL|\d+)\b")
    _TAUTOLOGY_KEYWORD_IS = re.compile(r"(?i)\b(?:TRUE|FALSE|NULL)\s+IS\s+(?:NOT\s+)?(?:TRUE|FALSE|NULL)\b")
    _TAUTOLOGY_LITERAL_IN = re.compile(r"(?i)\b\d+\s+IN\s*\(\s*\d+")

    @staticmethod
    def _validate_identifier(name: str, context: str = "identifier", allow_qualified: bool = False) -> str:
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
            raise ValueError(f"Invalid SQL {context}: '{name}'。最多支持 schema.table 两段形式")
        for part in parts:
            if not DatabaseHelper._IDENTIFIER_RE.match(part):
                raise ValueError(
                    f"Invalid SQL {context}: '{name}'. Only alphanumeric characters and underscores are allowed."
                )
        return name

    @classmethod
    def _validate_identifiers(cls, names: list, context: str = "identifiers") -> None:
        """批量验证 SQL 标识符"""
        for name in names:
            cls._validate_identifier(name, context)

    @classmethod
    def _reject_tautology(cls, condition: str) -> None:
        """拒绝恒真条件（``1 = 1`` / ``TRUE`` / ``id = id``）。

        这类条件与"空条件"等价，会让 UPDATE/DELETE 作用于整表，却绕过了
        ``_validate_condition`` 的"禁止无条件操作"检查。
        """
        text = condition.strip()
        if (
            cls._TAUTOLOGY_BOOL.match(text)
            or cls._TAUTOLOGY_SELF_COMPARE.search(text)
            or cls._TAUTOLOGY_LITERAL_COMPARE.search(text)
            or cls._TAUTOLOGY_NOT_LITERAL.search(text)
            or cls._TAUTOLOGY_KEYWORD_IS.search(text)
            or cls._TAUTOLOGY_LITERAL_IN.search(text)
        ):
            raise ValueError(f"condition 是恒真式（等价于无条件操作），请使用真实列与绑定参数：{condition!r}")

    @classmethod
    def _validate_condition(cls, condition: str, params: dict[str, Any] | None = None) -> None:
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
            raise ValueError("condition 不能为空：禁止无条件 UPDATE/DELETE 整表")

        for token, reason in cls._CONDITION_FORBIDDEN:
            if token in condition:
                raise ValueError(f"condition 含非法字符 {token!r}（{reason}），疑似 SQL 注入：{condition!r}")

        for kw_re in cls._CONDITION_KEYWORDS:
            m = kw_re.search(condition)
            if m:
                raise ValueError(f"condition 含禁止关键字 {m.group(0)!r}，疑似 SQL 注入：{condition!r}")

        if "'" in condition or '"' in condition:
            raise ValueError(f"condition 禁止包含引号字面量，请改用 :name 绑定参数：{condition!r}")

        cls._reject_tautology(condition)

        # 提取绑定参数名（(?<!:) 用于排除 PostgreSQL 的 ::type 强制转换）
        placeholders = set(re.findall(r"(?<!:):([a-zA-Z_][a-zA-Z0-9_]*)", condition))
        if placeholders:
            provided = params or {}
            missing = sorted(p for p in placeholders if p not in provided)
            if missing:
                raise ValueError(f"condition 中的绑定参数 {missing} 未在 params 中提供")
        elif params:
            logger.warning(
                "condition 未使用任何绑定参数，但传入了 params=%s，参数将被忽略",
                sorted(params),
            )

    def __init__(self, defaults: dict[str, Any] | None = None):
        """
        初始化数据库辅助类

        Args:
            defaults: 默认连接参数（来自 ``resolve_db_config()``）。各方法仍可
                      显式传入参数覆盖，未传时回退到这里，避免每个调用点都重复
                      搬 host/port/user/password。
        """
        self._engines: dict[str, Any] = {}
        # 事务上下文中共享的 session；非 None 时所有写方法复用它而不是新开连接
        self._active_session: Session | None = None
        # 事务创建时的连接标识：写方法显式传别的库/主机时必须报错，不能静默写错库
        self._active_conn_key: tuple[str, str, str, str, str] | None = None
        self.defaults: dict[str, Any] = dict(defaults or {})

    # ----- 默认连接参数 -----
    def _conn_defaults(self, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
        """合并默认连接参数与调用方覆盖值（值为 None 的键不覆盖）"""
        merged = dict(self.defaults)
        for key, value in (overrides or {}).items():
            if value is not None:
                merged[key] = value
        return merged

    @staticmethod
    def _conn_key(conf: dict[str, Any]) -> tuple[str, str, str, str, str]:
        """连接标识（不含密码），用于判断事务内是否误用了另一套连接参数"""
        return (
            str(conf.get("db_type") or "mysql"),
            str(conf.get("host") or ""),
            str(conf.get("port") or ""),
            str(conf.get("database") or ""),
            str(conf.get("user") or ""),
        )

    @staticmethod
    def _safe_db_error(exc: Exception) -> str:
        """数据库异常的安全摘要：不包含 SQL 与绑定参数（可能含口令/PII）"""
        code = getattr(exc, "code", None) or getattr(getattr(exc, "orig", None), "sqlstate", None)
        return f"{type(exc).__name__}{f' (code={code})' if code else ''}"

    def query(self, sql: str, params: dict[str, Any] | None = None, **kwargs) -> list[dict[str, Any]]:
        """用默认连接执行查询（``SELECT`` 等返回结果集的语句）"""
        conf = self._conn_defaults(kwargs)
        db_type = conf.pop("db_type", None) or "mysql"
        return self.execute_sql(db_type, sql, params, **conf)

    def execute(self, sql: str, params: dict[str, Any] | None = None, **kwargs) -> list[dict[str, Any]]:
        """用默认连接执行写操作（``INSERT`` / ``UPDATE`` / ``DELETE``）"""
        return self.query(sql, params, **kwargs)

    @contextmanager
    def transaction(self, **kwargs):
        """
        事务上下文：退出时**回滚**，测试默认不污染数据库。

        块内通过本 helper 的 ``execute_sql`` / ``insert_data`` /
        ``update_data`` / ``delete_data`` / ``batch_insert_data`` 执行的语句
        都会复用同一个 session（不再各自 commit），因此 ``rollback()`` 能
        真正撤销它们。需要落库时在块内显式 ``session.commit()``。

        注意：
            * 该状态挂在 helper 实例上，不是线程安全的；并发写请自行加锁。
            * ``get_session()`` 仍会另开一条连接，不参与本事务。
            * 不支持嵌套事务（会抛 ``RuntimeError``）。
        """
        if self._active_session is not None:
            raise RuntimeError("不支持嵌套事务：当前 helper 已有活动事务")
        conf = self._conn_defaults(kwargs)
        conn_key = self._conn_key(conf)
        db_type = conf.pop("db_type", None) or "mysql"
        engine = self.get_engine(db_type, **conf)
        session = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
        self._active_session = session
        self._active_conn_key = conn_key
        try:
            yield session
        except BaseException:
            session.rollback()
            raise
        else:
            # 未被显式 commit 的改动一律回滚
            session.rollback()
        finally:
            self._active_session = None
            self._active_conn_key = None
            session.close()

    @contextmanager
    def _session_scope(
        self,
        db_type: str,
        host: str | None = None,
        port: int | None = None,
        database: str | None = None,
        user: str | None = None,
        password: str | None = None,
        **kwargs,
    ) -> Iterator[Session]:
        """写/查方法统一的会话入口。

        事务块内复用 ``_active_session``（由 ``transaction()`` 统一回滚），
        块外走 ``get_session()``（退出时自动 commit）。
        """
        if self._active_session is not None:
            requested = self._conn_key(
                self._conn_defaults(
                    {"db_type": db_type, "host": host, "port": port, "database": database, "user": user}
                )
            )
            if self._active_conn_key is not None and requested != self._active_conn_key:
                raise ValueError(
                    "事务块内的连接参数与 transaction() 不一致："
                    f"transaction={self._active_conn_key}, method={requested}。"
                    "请使用同一连接，或改用 session=... 显式传入事务 session。"
                )
            yield self._active_session
            return
        with self.get_session(db_type, host, port, database, user, password, **kwargs) as session:
            yield session

    @staticmethod
    def resolve_sqlite_path(database: str | None) -> str:
        """把 sqlite 的 ``database`` 解析成稳定的绝对路径（``:memory:`` 原样保留）。

        相对路径按 ``PROJECT_ROOT`` 解析：从仓库根与从 ``engine/`` 跑测试会
        落到两个不同的库文件，数据看起来"时有时无"。
        """
        if not database or database == ":memory:":
            return ":memory:"
        if database.startswith("file:"):
            return database
        from config import PROJECT_ROOT

        path = Path(database).expanduser()
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        # SQLite URL 用正斜杠，Windows 盘符路径同样适用
        return path.resolve().as_posix()

    def get_connection_string(
        self,
        db_type: str | None = None,
        host: str | None = None,
        port: int | None = None,
        database: str | None = None,
        user: str | None = None,
        password: str | None = None,
        **kwargs,
    ) -> str:
        """
        生成数据库连接字符串

        Args:
            db_type: 数据库类型 (mysql, postgresql, sqlite)；None 时用默认配置
            host: 数据库主机
            port: 数据库端口
            database: 数据库名称
            user: 数据库用户
            password: 数据库密码
            **kwargs: 其他连接参数

        Returns:
            str: 数据库连接字符串
        """
        # 未显式传入的参数回退到 defaults（resolve_db_config 的结果）
        conf = self._conn_defaults(
            {
                "db_type": db_type,
                "host": host,
                "port": port,
                "database": database,
                "user": user,
                "password": password,
            }
        )
        db_type = conf.get("db_type") or "mysql"
        host = conf.get("host")
        port = conf.get("port")
        database = conf.get("database")
        user = conf.get("user")
        password = conf.get("password")

        # 参数验证
        if not db_type:
            raise ValueError("Database type is required")

        if db_type not in self.DB_TYPES:
            raise ValueError(f"Unsupported database type: {db_type}")

        # 验证必要参数
        if db_type != "sqlite":
            if not host:
                raise ValueError("Host is required for non-SQLite databases")
            if not database:
                raise ValueError("Database name is required for non-SQLite databases")

        if db_type == "sqlite":
            # SQLite 连接字符串。相对路径按 PROJECT_ROOT 解析：否则从仓库根
            # 和从 engine/ 各跑一次会落到两个不同的库文件（SQLAlchemy 按 CWD
            # 展开相对路径），测试数据看起来"时有时无"。
            db_path = self.resolve_sqlite_path(database)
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

    def get_engine(
        self,
        db_type: str | None = None,
        host: str | None = None,
        port: int | None = None,
        database: str | None = None,
        user: str | None = None,
        password: str | None = None,
        **kwargs,
    ) -> Any:
        """
        获取数据库引擎

        Args:
            db_type: 数据库类型 (mysql, postgresql, sqlite)；None 时用默认配置
            host: 数据库主机
            port: 数据库端口
            database: 数据库名称
            user: 数据库用户
            password: 数据库密码
            **kwargs: 其他连接参数

        Returns:
            Any: SQLAlchemy 引擎对象
        """
        # 先解析默认值再算缓存键，避免"同一连接、两个引擎"
        conf = self._conn_defaults(
            {
                "db_type": db_type,
                "host": host,
                "port": port,
                "database": database,
                "user": user,
                "password": password,
            }
        )
        db_type = conf.get("db_type") or "mysql"
        host = conf.get("host")
        port = conf.get("port")
        database = conf.get("database")
        user = conf.get("user")
        password = conf.get("password")

        # 生成连接字符串
        conn_str = self.get_connection_string(db_type, host, port, database, user, password, **kwargs)

        # 检查是否已经存在该连接的引擎。
        # - sqlite 缺省 database 时 URL 与缓存键统一按 :memory: 处理，避免同一份配置
        #   生成两个互不相通的内存库；
        # - 缓存键只放 user/password 的 SHA-256 摘要，换凭据会新建 engine，且明文
        #   口令不会进入 debug 日志。
        if db_type == "sqlite":
            host_key, port_key, database_key = "localhost", "default", self.resolve_sqlite_path(database)
        else:
            host_key, port_key, database_key = host or "localhost", port or "default", database or "default"
        credential_digest = hashlib.sha256(f"{user or ''}\0{password or ''}".encode()).hexdigest()[:16]
        # 连接选项（connect_timeout/ssl/charset…）也参与缓存键，否则第二次调用
        # 会静默复用第一次的 engine，传入的选项全部失效
        options_digest = hashlib.sha256(repr(sorted((str(k), str(v)) for k, v in kwargs.items())).encode()).hexdigest()[
            :8
        ]
        key = f"{db_type}_{host_key}_{port_key}_{database_key}_{credential_digest}_{options_digest}"
        if key not in self._engines:
            # 创建新的引擎
            logger.debug(f"Creating new database engine for: {key}")
            engine_kwargs: dict[str, Any] = {"pool_pre_ping": True}
            if db_type != "sqlite":
                engine_kwargs.update({"pool_size": 10, "max_overflow": 20})
            self._engines[key] = create_engine(conn_str, **engine_kwargs)

        return self._engines[key]

    @contextmanager
    def get_session(
        self,
        db_type: str,
        host: str | None = None,
        port: int | None = None,
        database: str | None = None,
        user: str | None = None,
        password: str | None = None,
        **kwargs,
    ) -> Iterator[Session]:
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
        engine = self.get_engine(db_type, host, port, database, user, password, **kwargs)

        # 创建会话工厂
        SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        session = SessionLocal()

        try:
            yield session
            session.commit()
        except SQLAlchemyError as e:
            session.rollback()
            logger.error("Database session error: %s", self._safe_db_error(e))
            raise
        finally:
            session.close()

    def execute_sql(
        self,
        db_type: str,
        sql: str,
        params: dict[str, Any] | None = None,
        host: str | None = None,
        port: int | None = None,
        database: str | None = None,
        user: str | None = None,
        password: str | None = None,
        **kwargs,
    ) -> list[dict[str, Any]]:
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
        with self._session_scope(db_type, host, port, database, user, password, **kwargs) as session:
            try:
                result = session.execute(text(sql), params or {})

                # 处理结果
                # returns_rows 是 SQLAlchemy CursorResult 的运行时属性，Result 协议未声明，
                # 故用 cast 收窄（纯类型层，运行期仍返回同一个 Result 对象）
                if cast(Any, result).returns_rows:
                    # 查询语句，返回结果集
                    columns = result.keys()
                    # strict=True：列数与结果行宽度理论上恒等，长度不符时立刻报错而非静默截断
                    return [dict(zip(columns, row, strict=True)) for row in result]
                else:
                    # 非查询语句，返回空列表
                    return []
            except SQLAlchemyError as e:
                logger.error("SQL execution error: %s", self._safe_db_error(e))
                raise

    def insert_data(
        self,
        db_type: str,
        table: str,
        data: dict[str, Any],
        host: str | None = None,
        port: int | None = None,
        database: str | None = None,
        user: str | None = None,
        password: str | None = None,
        **kwargs,
    ) -> int:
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
        columns = ", ".join(data.keys())
        placeholders = ", ".join([f":{k}" for k in data])
        sql = f"INSERT INTO {table} ({columns}) VALUES ({placeholders})"

        with self._session_scope(db_type, host, port, database, user, password, **kwargs) as session:
            try:
                result = session.execute(text(sql), data)
                # 同上：rowcount 为 CursorResult 运行时属性，cast 仅作用于类型检查
                return cast(Any, result).rowcount
            except SQLAlchemyError as e:
                logger.error("Insert data error: %s", self._safe_db_error(e))
                raise

    def update_data(
        self,
        db_type: str,
        table: str,
        data: dict[str, Any],
        condition: str,
        condition_params: dict[str, Any] | None = None,
        host: str | None = None,
        port: int | None = None,
        database: str | None = None,
        user: str | None = None,
        password: str | None = None,
        **kwargs,
    ) -> int:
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

        # SET 参数统一加 __set_ 前缀：否则 data 与 condition_params 同名时
        # （如 data={"name": ...} + condition "name = :name"）后者会覆盖前者，
        # 实际执行 SET name = 旧值 WHERE name = 旧值，更新静默失效。
        condition_params = dict(condition_params or {})
        set_params = {f"__set_{k}": v for k, v in data.items()}
        collision = set(set_params) & set(condition_params)
        if collision:
            raise ValueError(f"data 与 condition_params 存在冲突的绑定参数名: {sorted(collision)}")
        # 条件只依赖 condition_params，避免把 SET 参数误报成"未使用"
        self._validate_condition(condition, condition_params)

        # 生成更新语句（SET 用带前缀的占位符，条件保持调用方写法）
        set_clause = ", ".join([f"{k} = :__set_{k}" for k in data])
        sql = f"UPDATE {table} SET {set_clause} WHERE {condition}"
        params = {**set_params, **condition_params}

        with self._session_scope(db_type, host, port, database, user, password, **kwargs) as session:
            try:
                result = session.execute(text(sql), params)
                return cast(Any, result).rowcount
            except SQLAlchemyError as e:
                logger.error("Update data error: %s", self._safe_db_error(e))
                raise

    def delete_data(
        self,
        db_type: str,
        table: str,
        condition: str,
        condition_params: dict[str, Any] | None = None,
        host: str | None = None,
        port: int | None = None,
        database: str | None = None,
        user: str | None = None,
        password: str | None = None,
        **kwargs,
    ) -> int:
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

        with self._session_scope(db_type, host, port, database, user, password, **kwargs) as session:
            try:
                result = session.execute(text(sql), condition_params or {})
                return cast(Any, result).rowcount
            except SQLAlchemyError as e:
                logger.error("Delete data error: %s", self._safe_db_error(e))
                raise

    def batch_insert_data(
        self,
        db_type: str,
        table: str,
        data_list: list[dict[str, Any]],
        host: str | None = None,
        port: int | None = None,
        database: str | None = None,
        user: str | None = None,
        password: str | None = None,
        **kwargs,
    ) -> int:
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
        columns_str = ", ".join(columns)
        # 单条 INSERT 的参数总数受数据库限制（SQLite 默认 999），必须分块
        chunk_size = max(1, self._BATCH_INSERT_CHUNK)
        total_rowcount = 0

        with self._session_scope(db_type, host, port, database, user, password, **kwargs) as session:
            for chunk_start in range(0, len(data_list), chunk_size):
                chunk = data_list[chunk_start : chunk_start + chunk_size]
                placeholders = []
                params = {}
                for offset, data in enumerate(chunk):
                    row_placeholders = []
                    for col in columns:
                        param_name = f"{col}_{chunk_start + offset}"
                        row_placeholders.append(f":{param_name}")
                        params[param_name] = data[col]
                    placeholders.append(f"({', '.join(row_placeholders)})")

                sql = f"INSERT INTO {table} ({columns_str}) VALUES {', '.join(placeholders)}"
                try:
                    result = session.execute(text(sql), params)
                    total_rowcount += cast(Any, result).rowcount
                except SQLAlchemyError as e:
                    logger.error(
                        "Batch insert data error (rows %s-%s): %s",
                        chunk_start,
                        chunk_start + len(chunk) - 1,
                        self._safe_db_error(e),
                    )
                    raise

        return total_rowcount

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
        关闭所有数据库引擎
        """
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


def execute_sql(
    db_type: str,
    sql: str,
    params: dict[str, Any] | None = None,
    host: str | None = None,
    port: int | None = None,
    database: str | None = None,
    user: str | None = None,
    password: str | None = None,
    **kwargs,
) -> list[dict[str, Any]]:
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
    return db_helper.execute_sql(db_type, sql, params, host, port, database, user, password, **kwargs)


def insert_data(
    db_type: str,
    table: str,
    data: dict[str, Any],
    host: str | None = None,
    port: int | None = None,
    database: str | None = None,
    user: str | None = None,
    password: str | None = None,
    **kwargs,
) -> int:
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
    return db_helper.insert_data(db_type, table, data, host, port, database, user, password, **kwargs)


def update_data(
    db_type: str,
    table: str,
    data: dict[str, Any],
    condition: str,
    condition_params: dict[str, Any] | None = None,
    host: str | None = None,
    port: int | None = None,
    database: str | None = None,
    user: str | None = None,
    password: str | None = None,
    **kwargs,
) -> int:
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


def delete_data(
    db_type: str,
    table: str,
    condition: str,
    condition_params: dict[str, Any] | None = None,
    host: str | None = None,
    port: int | None = None,
    database: str | None = None,
    user: str | None = None,
    password: str | None = None,
    **kwargs,
) -> int:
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


def get_session(
    db_type: str,
    host: str | None = None,
    port: int | None = None,
    database: str | None = None,
    user: str | None = None,
    password: str | None = None,
    **kwargs,
) -> AbstractContextManager[Session]:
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
    return db_helper.get_session(db_type, host, port, database, user, password, **kwargs)


def batch_insert_data(
    db_type: str,
    table: str,
    data_list: list[dict[str, Any]],
    host: str | None = None,
    port: int | None = None,
    database: str | None = None,
    user: str | None = None,
    password: str | None = None,
    **kwargs,
) -> int:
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
    return db_helper.batch_insert_data(db_type, table, data_list, host, port, database, user, password, **kwargs)
