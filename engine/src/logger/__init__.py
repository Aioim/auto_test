"""
安全日志系统包

提供统一日志记录、敏感数据脱敏、性能监控等功能。
主要导出接口：
- LazyLogger：延迟初始化日志实例
- RequestLogger：HTTP请求日志记录器
- log_performance / log_step / log_duration：装饰器和上下文管理器
- mask_sensitive_data：脱敏函数
- SensitiveDataFilter：日志过滤器
- diagnose_logger / print_logger_diagnosis：诊断工具
"""

# 配置重载（pytest --env / settings.reload()）后重建日志 handler，
# 否则日志目录、轮转参数、日志级别仍停留在导入时的环境。
from config import ConfigManager as _ConfigManager

from .core import (
    RequestLogger,
    log_duration,
    log_exception,
    log_performance,
    log_security_event,
    log_step,
)
from .diagnose import diagnose_logger, print_logger_diagnosis
from .filters import SecurityAuditFilter, SensitiveDataFilter
from .lazy import LazyLogger
from .masking import MaskingEngine, mask_dict_values, mask_sensitive_data, mask_structure

_ConfigManager.add_reload_hook(LazyLogger.reconfigure)

logger = LazyLogger.get("automation")
security_logger = LazyLogger.get("security", separate_log_file="security.log")

__all__ = [
    # 核心日志接口
    "logger",
    "security_logger",
    "LazyLogger",
    "RequestLogger",
    "log_performance",
    "log_exception",
    "log_security_event",
    "log_step",
    "log_duration",
    # 脱敏相关
    "mask_sensitive_data",
    "mask_dict_values",
    "mask_structure",
    "MaskingEngine",
    "SensitiveDataFilter",
    "SecurityAuditFilter",
    # 诊断工具
    "diagnose_logger",
    "print_logger_diagnosis",
]
