"""
日志格式化器模块
提供安全格式化、彩色输出、JSON格式等
"""

import inspect
import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .live_config import LogConfig
from .masking import mask_dict_values, mask_sensitive_data
from .metrics import LogMetrics

# LogRecord 自带字段 + Formatter 运行期生成字段，其余视为调用方 extra
_STANDARD_RECORD_ATTRS = frozenset(
    {
        "name",
        "msg",
        "args",
        "levelname",
        "levelno",
        "pathname",
        "filename",
        "module",
        "exc_info",
        "exc_text",
        "stack_info",
        "lineno",
        "funcName",
        "created",
        "msecs",
        "relativeCreated",
        "thread",
        "threadName",
        "processName",
        "process",
        "taskName",
        "message",
        "asctime",
    }
)


class SecurityFormatter(logging.Formatter):
    """统一日志格式：时间 级别 [文件:函数:行号] 消息"""

    _CRLF_PATTERN = re.compile(r"[\r\n\x1b\x9b]")
    _ANSI_ESCAPE = re.compile(r"\x1b(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

    STANDARD_FORMAT = "%(asctime)s %(levelname)-8s [%(filename)s:%(funcName)s:%(lineno)d] %(message)s"
    DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

    _main_module_cache: dict[tuple[str, int], tuple[str, str]] = {}

    def format(self, record: logging.LogRecord) -> str:
        # 在副本上改 module/filename/msg/args：同一个 record 会依次经过多个
        # handler 的 formatter，原地修改会让后续 handler 看到被改过的字段，
        # 且 super().format() 抛错时原实现来不及恢复。
        safe_record = logging.makeLogRecord(record.__dict__)

        if LogConfig.replace_main_with_filename and safe_record.module == "__main__":
            cache_key = (safe_record.pathname, safe_record.lineno)
            if cache_key in self._main_module_cache:
                safe_record.module, safe_record.filename = self._main_module_cache[cache_key]
            else:
                try:
                    frame = inspect.currentframe()
                    depth = 0
                    while frame and depth < 10:
                        code = frame.f_code
                        filename = code.co_filename
                        if (
                            filename
                            and not filename.startswith("<")
                            and filename != __file__
                            and "logging" not in filename
                            and "secure_logger" not in filename
                        ):
                            module_name = Path(filename).stem
                            file_name = Path(filename).name
                            safe_record.module = module_name
                            safe_record.filename = file_name
                            self._main_module_cache[cache_key] = (module_name, file_name)
                            break
                        frame = frame.f_back
                        depth += 1
                except Exception:
                    safe_record.module = "script"
                    safe_record.filename = "unknown.py"
                    self._main_module_cache[cache_key] = ("script", "unknown.py")

        if isinstance(safe_record.msg, str):
            safe_record.msg = self._sanitize(safe_record.msg)
        if safe_record.args and isinstance(safe_record.args, dict):
            safe_record.args = {
                self._sanitize(k): self._sanitize(v) if isinstance(v, str) else v for k, v in safe_record.args.items()
            }
        return super().format(safe_record)

    @staticmethod
    def _sanitize(text: str) -> str:
        text = SecurityFormatter._ANSI_ESCAPE.sub("", text)
        return SecurityFormatter._CRLF_PATTERN.sub(" ", text)

    @classmethod
    def clear_cache(cls):
        cls._main_module_cache.clear()


class ExceptionFormatter(SecurityFormatter):
    """只在有异常时追加完整堆栈的文件格式化器。

    ``error.log`` 的格式串曾包含 ``%(exc_info)s``，于是无异常时输出
    ``EXCEPTION: None``，有异常时先打印 ``(type, value, tb)`` 的元组 repr，
    再让标准库追加堆栈。这里把 ``exc_info`` 从格式串里彻底移除：

    - ``record.exc_info`` 存在：生成（并脱敏）``record.exc_text``，基类
      ``logging.Formatter.format`` 会把它追加到消息末尾；
    - 无异常：什么都不追加。

    ``JSONFormatter`` 不使用这个类，结构化日志路径保持不变。
    """

    def format(self, record: logging.LogRecord) -> str:
        safe_record = logging.makeLogRecord(record.__dict__)
        if safe_record.exc_info:
            if not safe_record.exc_text:
                # 过滤器通常已经生成并脱敏；直接使用格式化器的场景在这里兜底，
                # 避免异常参数里的口令绕过脱敏。
                safe_record.exc_text = mask_sensitive_data(self.formatException(safe_record.exc_info))
        else:
            # 无异常时不追加任何内容；顺手清掉可能从别处带上的旧 exc_text。
            safe_record.exc_text = None
        return super().format(safe_record)


class ColorCodes:
    """颜色代码定义"""

    RESET = "\x1b[0m"
    CYAN = "\x1b[36m"
    GREEN = "\x1b[32m"
    YELLOW = "\x1b[33m"
    RED = "\x1b[31m"
    BG_RED = "\x1b[41m"
    WHITE = "\x1b[37m"
    BOLD = "\x1b[1m"
    CRITICAL = BOLD + BG_RED + WHITE


class ColoredFormatter(SecurityFormatter):
    """彩色日志格式化器（继承 SecurityFormatter，保留清洗与脱敏）"""

    LEVEL_COLORS = {
        logging.DEBUG: ColorCodes.CYAN,
        logging.INFO: ColorCodes.GREEN,
        logging.WARNING: ColorCodes.YELLOW,
        logging.ERROR: ColorCodes.RED,
        logging.CRITICAL: ColorCodes.CRITICAL,
    }

    def format(self, record: logging.LogRecord) -> str:
        color = self.LEVEL_COLORS.get(record.levelno, "")
        if color and LogConfig.enable_colors:
            original = record.levelname
            try:
                record.levelname = f"{color}{record.levelname}{ColorCodes.RESET}"
                return super().format(record)
            finally:
                record.levelname = original
        return super().format(record)


class JSONFormatter(logging.Formatter):
    """JSON格式日志格式化器"""

    def format(self, record: logging.LogRecord) -> str:
        safe_record = logging.makeLogRecord(record.__dict__)
        SecurityFormatter().format(safe_record)

        log_data = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": mask_sensitive_data(safe_record.getMessage()),
            "module": safe_record.module,
            "function": safe_record.funcName,
            "line": safe_record.lineno,
            "thread": record.thread,
            "process": record.process,
        }

        # 结构化日志必须保留 logger.info(..., extra={...}) 的业务上下文；
        # 同时按 key + 字符串值脱敏，不能因为放进 JSON 就绕过掩码。
        extra = {
            key: value
            for key, value in record.__dict__.items()
            if key not in _STANDARD_RECORD_ATTRS and not key.startswith("_")
        }
        if extra:
            log_data["extra"] = mask_dict_values(extra)

        if record.exc_info:
            # 过滤器可能已生成脱敏后的 exc_text；否则现场生成并脱敏，
            # 不能让 ``raise ValueError(f"...{password}")`` 原样进 JSON
            exc_text = record.exc_text or self.formatException(record.exc_info)
            log_data["exception"] = mask_sensitive_data(exc_text)
        if record.stack_info:
            log_data["stack"] = mask_sensitive_data(self.formatStack(record.stack_info))

        try:
            return json.dumps(log_data, ensure_ascii=False, default=_json_default)
        except Exception:
            LogMetrics.record("serialization_failures")
            return json.dumps(
                {
                    "error": "JSON serialization failed",
                    "raw_msg": str(record.msg)[:200],
                    "timestamp": datetime.now(UTC).isoformat(),
                },
                ensure_ascii=False,
            )


def _json_default(obj: Any) -> Any:
    try:
        if obj is None:
            return None
        if isinstance(obj, (str, int, float, bool, list, dict)):
            return obj
        if hasattr(obj, "__dict__"):
            return {k: v for k, v in obj.__dict__.items() if not k.startswith("_")}
        if hasattr(obj, "__iter__") and not isinstance(obj, (str, bytes)):
            try:
                return list(obj)
            except Exception:
                pass
        if hasattr(obj, "__str__"):
            return str(obj)
        return f"<object: {type(obj).__name__}>"
    except Exception as e:
        return f"<unserializable: {type(obj).__name__}: {str(e)[:50]}>"
