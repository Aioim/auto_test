#!/usr/bin/env python3
"""Semantic provider worker.

The desktop sidecar starts this process with ``--request <json> --out <json>``.
It reads the engine (pytest / YAML / Git / Allure) in the engine virtualenv and
writes one response object. Nothing is written into the source tree.

Usage::

    cd engine
    .venv\\Scripts\\python scripts/semantic_worker.py \
        --request ../.tmp/semantic-request.json --out ../.tmp/semantic-response.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ENGINE_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = Path(__file__).resolve().parent
for candidate in (str(ENGINE_ROOT), str(SCRIPT_DIR)):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

from scripts.semantic.cases import CollectionError  # noqa: E402
from scripts.semantic.data import TestDataError, classify  # noqa: E402
from scripts.semantic.worker import RequestError, run_request  # noqa: E402


def _error(code: str, stage: str, message: str, detail: str | None) -> dict[str, Any]:
    return {"error": {"code": code, "stage": stage, "message": message, "detail": detail}}


def _classify(exc: BaseException) -> tuple[str, str]:
    if isinstance(exc, RequestError):
        return "E_PARSE", "request"
    if isinstance(exc, CollectionError):
        return exc.code, exc.stage
    if isinstance(exc, TestDataError):
        return exc.code, "parse"
    if isinstance(exc, OSError):
        return "E_IO", "collect"
    return classify(exc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按文件计算桌面端语义单元")
    parser.add_argument("--request", type=Path, required=True, help="请求 JSON 文件")
    parser.add_argument("--out", type=Path, required=True, help="响应 JSON 文件")
    args = parser.parse_args(argv)

    try:
        raw = args.request.read_text(encoding="utf-8")
        request = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(_error("E_PARSE", "parse", "语义请求无法读取", str(exc)), ensure_ascii=False),
            encoding="utf-8",
        )
        return 1

    try:
        payload = run_request(request)
    except SystemExit as exc:
        message = str(exc.code) if exc.code not in (0, None) else "语义计算被中止"
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(_error("E_PARSE", "collect", message, None), ensure_ascii=False),
            encoding="utf-8",
        )
        return 1
    except Exception as exc:  # noqa: BLE001 - process boundary must catch everything
        code, stage = _classify(exc)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(
                _error(code, stage, str(exc) or type(exc).__name__, repr(exc)),
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    # ``make_unit`` already normalizes payloads, but the response envelope also
    # carries provider meta; ``default=str`` keeps one odd value from turning a
    # successful scan into "not valid JSON" on the sidecar.
    args.out.write_text(
        json.dumps(payload, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    kinds: dict[str, int] = {}
    for unit in payload.get("units", []):
        kinds[unit["kind"]] = kinds.get(unit["kind"], 0) + 1
    summary = " ".join(f"{kind}={count}" for kind, count in sorted(kinds.items()))
    print(
        f"units: {summary or 'none'} stale={len(payload.get('stale', []))} ms={payload.get('durationMs')}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
