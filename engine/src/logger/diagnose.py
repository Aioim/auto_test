"""
诊断工具模块
提供日志系统状态检查
"""

import logging
from pathlib import Path
from typing import Any


def diagnose_logger(logger_name: str = "automation") -> dict[str, Any]:
    """诊断日志器配置"""
    logger = logging.getLogger(logger_name)
    return {
        "name": logger.name,
        "level": logging.getLevelName(logger.level),
        "propagate": logger.propagate,
        "handlers": [
            {
                "type": type(h).__name__,
                "level": logging.getLevelName(h.level),
                "formatter": type(h.formatter).__name__ if h.formatter else "None",
                "filename": getattr(h, "baseFilename", "N/A"),
            }
            for h in logger.handlers
        ],
        "parent": logger.parent.name if logger.parent else "None",
    }


def print_logger_diagnosis(logger_name: str = "automation"):
    """打印日志器诊断信息"""
    diag = diagnose_logger(logger_name)
    print(f"\n🔍 Logger Diagnosis: {logger_name}")
    print(f"   Level     : {diag['level']}")
    print(f"   Propagate : {'❌ ENABLED' if diag['propagate'] else '✅ DISABLED'}")
    print(f"   Parent    : {diag['parent']}")
    print(f"   Handlers  : {len(diag['handlers'])}")
    for i, h in enumerate(diag["handlers"], 1):
        fname = Path(h["filename"]).name if h["filename"] != "N/A" else "N/A"
        print(f"     {i}. {fname:25s} | Level={h['level']:7s} | Formatter={h['formatter']}")
    print()


if __name__ == "__main__":
    print_logger_diagnosis()
