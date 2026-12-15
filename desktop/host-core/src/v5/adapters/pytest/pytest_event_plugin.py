"""Host-owned pytest event stream for V5 runs.

The host loads this module by absolute path through ``pytest_runner.py``.
The event file is the primary result source; xdist workers do not write it.
The controller receives worker reports through pytest's normal report hooks.
"""

import json
import os
import threading
from datetime import datetime, timezone

SCHEMA_VERSION = 1
_lock = threading.Lock()
_handle = None
_enabled = False
_worker = False
_run_id = os.environ.get("AUTOTEST_RUN_ID", "")
_adapter = os.environ.get("AUTOTEST_ADAPTER_VERSION", "")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _text(value, limit=16000):
    try:
        text = str(value)
    except Exception:
        text = ""
    return text[:limit]


def _emit(event):
    global _handle
    if not _enabled or _worker or _handle is None:
        return
    payload = dict(event)
    payload["type"] = payload.get("type", type(event).__name__)
    payload.setdefault("schemaVersion", SCHEMA_VERSION)
    payload.setdefault("adapterVersion", _adapter)
    payload.setdefault("runId", _run_id)
    payload.setdefault("ts", _now())
    line = json.dumps(payload, ensure_ascii=False)
    with _lock:
        try:
            _handle.write(line + "\n")
            _handle.flush()
        except Exception:
            pass


def pytest_configure(config):
    global _enabled, _worker, _handle
    if hasattr(config, "workerinput"):
        _worker = True
        return
    output = os.environ.get("AUTOTEST_EVENTS_OUT")
    if not output:
        return
    try:
        directory = os.path.dirname(output)
        if directory:
            os.makedirs(directory, exist_ok=True)
        _handle = open(output, "a", encoding="utf-8", buffering=1)
    except OSError:
        return
    _enabled = True
    import pytest

    _emit(
        {
            "type": "run.started",
            "pytestVersion": pytest.__version__,
            "rootdir": _text(config.rootpath, 2000),
            "inipath": _text(config.inipath, 2000) if config.inipath else None,
            "args": [_text(arg, 2000) for arg in getattr(config, "args", [])],
        }
    )


def pytest_runtest_logreport(report):
    if not _enabled or _worker:
        return
    sections = []
    try:
        for title, content in getattr(report, "sections", []) or []:
            sections.append(
                {
                    "title": _text(title, 200),
                    "content": _text(content, 32000),
                }
            )
    except Exception:
        sections = []
    longrepr = getattr(report, "longreprtext", None)
    if longrepr is None and getattr(report, "longrepr", None) is not None:
        longrepr = report.longrepr
    _emit(
        {
            "type": "test.report",
            "nodeid": _text(getattr(report, "nodeid", ""), 4000),
            "when": _text(getattr(report, "when", ""), 32),
            "outcome": _text(getattr(report, "outcome", ""), 32),
            "duration": float(getattr(report, "duration", 0.0) or 0.0),
            "wasxfail": _text(getattr(report, "wasxfail", ""), 4000),
            "longrepr": _text(longrepr, 32000) if longrepr else "",
            "sections": sections,
        }
    )


def pytest_sessionfinish(session, exitstatus):
    global _handle
    if not _enabled or _worker:
        return
    _emit({"type": "run.finished", "exitStatus": int(exitstatus)})
    with _lock:
        try:
            if _handle is not None:
                _handle.flush()
                _handle.close()
        except Exception:
            pass
        _handle = None
