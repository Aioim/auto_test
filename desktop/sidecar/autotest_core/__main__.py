from __future__ import annotations

import json
import sys
from typing import Any

PROTOCOL_VERSION = 1
APP_VERSION = "0.1.0"


def dispatch(method: str, params: dict[str, Any]) -> Any:
    if method == "ping":
        return {
            "app_version": APP_VERSION,
            "protocol_version": PROTOCOL_VERSION,
            "pid": None,
        }
    if method == "project.open":
        # Placeholder: wire this to the real Python engine.
        return {"path": params.get("path"), "status": "not_implemented"}
    if method == "doctor":
        return {"ok": True, "checks": []}
    raise ValueError(f"unknown method: {method}")


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        if req.get("method") == "shutdown":
            break
        req_id = req.get("id")
        try:
            result = dispatch(req["method"], req.get("params") or {})
            out = {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:  # noqa: BLE001
            out = {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {
                    "code": -32000,
                    "message": type(exc).__name__,
                    "data": {"detail": str(exc)},
                },
            }
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
