"""
日志记录过滤器
提供敏感数据拦截与指标统计功能，可附加到日志处理器
"""

import logging
import re

from .live_config import LogConfig
from .masking import mask_sensitive_data
from .metrics import LogMetrics

# 复用一个 Formatter 生成异常堆栈文本，避免每条日志都新建对象
_STACK_FORMATTER = logging.Formatter()

# 敏感词按“独立单词”匹配：前后不能是字母/数字/下划线，否则
# ``shipping`` 命中 ``pin``、``passed`` 命中 ``pass``，审计指标全是误报。
# 用前后非 \w 的 lookaround 而不是 \b，才能正确处理 ``x-api-key`` 这类
# 内部带连字符的键；``password=...`` / ``token: ...`` 仍然命中。
_AUDIT_PATTERN_CACHE: dict[frozenset[str], re.Pattern[str]] = {}


def _audit_pattern() -> re.Pattern[str] | None:
    keys = frozenset(key.lower() for key in LogConfig.SENSITIVE_KEYS)
    if not keys:
        return None
    pattern = _AUDIT_PATTERN_CACHE.get(keys)
    if pattern is None:
        alternation = "|".join(re.escape(key) for key in sorted(keys))
        pattern = re.compile(rf"(?<![a-z0-9_])(?:{alternation})(?![a-z0-9_])")
        _AUDIT_PATTERN_CACHE[keys] = pattern
    return pattern


class SensitiveDataFilter(logging.Filter):
    """
    敏感数据过滤器

    在日志记录被处理器处理之前：
    1. 对消息内容进行脱敏
    2. 对参数字典中的敏感字段值进行遮蔽
    3. 更新监控指标

    使用方法：
        logger.addFilter(SensitiveDataFilter())
    """

    def filter(self, record: logging.LogRecord) -> bool:
        """
        过滤日志记录，执行脱敏操作

        Args:
            record: 日志记录对象

        Returns:
            True（始终允许记录通过，仅修改内容）
        """
        try:
            # 0. 异常堆栈与 stack_info 也必须脱敏
            #
            # 历史问题：exc_text 是 Formatter.format() 内部由 exc_info 生成的，
            # 晚于所有 filter，所以 ``raise ValueError(f"password={pwd}")`` 的
            # 堆栈会原样落进 error.log。这里预先生成并脱敏，Formatter 发现
            # exc_text 非空就不会再自己生成。
            if record.exc_info and not record.exc_text:
                record.exc_text = mask_sensitive_data(_STACK_FORMATTER.formatException(record.exc_info))
            if record.stack_info:
                record.stack_info = mask_sensitive_data(record.stack_info)

            # 1. 先渲染成最终文本，再脱敏。
            #
            # 历史问题：直接改写 ``record.msg``（格式串）会把 ``"password=%s"``
            # 变成 ``"password=******"``，随后 ``getMessage()`` 执行
            # ``"password=******" % ("hunter2",)`` 抛 TypeError，整条日志被丢弃；
            # 默认 raiseExceptions=True 时 handleError 还会把原始 args 打到 stderr。
            try:
                message = record.getMessage()
            except Exception:
                message = str(record.msg)
            record.msg = mask_sensitive_data(message)
            record.args = ()

            # 3. 更新监控指标
            # 这个过滤器只脱敏、不丢弃记录，因此不能记 filtered_logs；
            # 该指标只应统计真正被丢弃（filter 返回 False）的记录。
            LogMetrics.record("total_logs")

            return True

        except Exception as e:
            # 过滤过程发生异常时，尽量不影响日志记录本身
            LogMetrics.record("handler_errors")
            if not LogConfig.quiet:
                import sys

                print(f"⚠️  SensitiveDataFilter error: {e}", file=sys.stderr)
            return True  # 仍然允许日志通过，只是可能未脱敏


class SecurityAuditFilter(logging.Filter):
    """
    安全审计过滤器

    用于检测并记录潜在的敏感信息泄露尝试，但不修改日志内容。
    可配合 SensitiveDataFilter 使用。
    """

    def filter(self, record: logging.LogRecord) -> bool:
        """
        检测日志中是否包含明显敏感字段名，并记录告警指标

        Returns:
            True（不阻断日志）
        """
        try:
            msg = record.getMessage()
            if isinstance(msg, str):
                pattern = _audit_pattern()
                if pattern is not None and pattern.search(msg.lower()):
                    LogMetrics.record("password_leak_attempts")
            return True
        except Exception:
            return True
