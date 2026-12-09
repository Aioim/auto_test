#!/usr/bin/env python3
"""验证 security.log 的 JSON 事件与敏感信息掩码。

用法：python scripts/verify_security_log.py

不要在脚本里删除 ``security.log``：``logger`` 导入时已持有该文件的
FileHandler，Windows 上删不掉，POSIX 上删除后 handler 继续写旧 inode，
路径也不会再出现。这里改为「记录写入前偏移 → 读新增内容」。
"""

import json
import logging
import sys
from contextlib import suppress
from pathlib import Path
from time import sleep

# 保证未安装本项目时也能直接运行（与 generate_login_state.py 一致）
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from config import PROJECT_ROOT  # noqa: E402
from logger import log_security_event  # noqa: E402


def _flush_security_handlers() -> None:
    for handler in logging.getLogger("security").handlers:
        with suppress(Exception):
            handler.flush()


def _extract_json(line: str) -> dict | None:
    """日志行可能带 ``时间 级别 [file:func:line]`` 前缀，取第一个 { 之后解析"""
    start = line.find("{")
    if start < 0:
        return None
    try:
        event = json.loads(line[start:])
    except json.JSONDecodeError:
        return None
    return event if isinstance(event, dict) else None


def verify_text_masking() -> bool:
    """检查**真实脱敏链路**（SensitiveDataFilter）是否生效。

    旧版脚本只断言自己合成的 ``log_security_event`` 输出，而那个函数除本脚本
    外没有调用方——真实运行的 ``security.log`` 里其实没有审计事件，
    "自检通过"完全说明不了任何问题。这里直接跑日志系统真正挂在 logger 上的
    过滤器，覆盖最容易泄露的四种形态。
    """
    from logger.filters import SensitiveDataFilter

    cases = [
        ('password="my secret pass"', "my secret pass"),
        ("mysql://root:hunter2@10.0.0.1/db", "hunter2"),
        ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc", "eyJhbGciOiJIUzI1NiJ9"),
        ('{"password": "hunter2-secret"}', "hunter2-secret"),
    ]
    print("\n" + "-" * 70)
    print("SensitiveDataFilter check")
    print("-" * 70)
    valid = True
    for raw, secret in cases:
        record = logging.LogRecord("automation", logging.ERROR, __file__, 0, raw, None, None)
        SensitiveDataFilter().filter(record)
        rendered = record.getMessage()
        if secret in rendered:
            print(f"FAILED: {raw!r} -> {rendered!r} 仍含明文")
            valid = False
        else:
            print(f"OK: {raw[:40]!r} -> {rendered[:40]!r}")
    return valid


def verify_security_log() -> bool:
    sec_file = PROJECT_ROOT / "logs" / "security.log"
    print("=" * 70)
    print("Security Log Verification")
    print("=" * 70)
    print(f"Target File: {sec_file.resolve()}")

    masking_ok = verify_text_masking()

    sec_file.parent.mkdir(parents=True, exist_ok=True)
    start_offset = sec_file.stat().st_size if sec_file.exists() else 0

    sensitive_value = "SUPER_SECRET_PASSWORD_123"
    events = [
        ("test_event_1", "user1", "resource1", "success", {"key1": "value1"}),
        ("test_event_2", "user2", "resource2", "failed", {"password": sensitive_value, "token": "abc"}),
    ]
    for action, user, resource, status, details in events:
        log_security_event(action, user, resource, status, details)

    _flush_security_handlers()
    sleep(0.2)

    if not sec_file.exists():
        print("File does not exist after logging!")
        return False

    with open(sec_file, "rb") as handle:
        handle.seek(start_offset)
        new_text = handle.read().decode("utf-8", errors="replace")

    lines = [line for line in new_text.splitlines() if line.strip()]
    print(f"New lines: {len(lines)}")

    valid = True
    for index, line in enumerate(lines, 1):
        event = _extract_json(line)
        if event is None:
            print(f"Line {index}: not a JSON event: {line[:80]}...")
            valid = False
            continue
        if sensitive_value in line:
            print(f"Line {index}: contains unmasked sensitive value!")
            valid = False
            continue
        details = event.get("details") or {}
        if isinstance(details, dict) and details.get("password") not in (None, "***", "******"):
            print(f"Line {index}: password field is not masked")
            valid = False
            continue
        print(f"Line {index}: valid JSON (action={event.get('action')})")

    if valid and len(lines) == len(events) and masking_ok:
        print("\nSUCCESS: security.log events are JSON and masked")
        return True

    print("\nFAILED: security.log has issues")
    return False


if __name__ == "__main__":
    sys.exit(0 if verify_security_log() else 1)
