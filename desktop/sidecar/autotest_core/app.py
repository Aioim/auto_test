"""CLI entrypoint and server wiring."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import signal
import sys
from pathlib import Path
from typing import Any

from . import APP_NAME, PROTOCOL_VERSION, __version__
from .context import Context
from .errors import RpcError
from .log import configure_logging, get_logger
from .methods import build_registry
from .protocol import MAX_LINE_BYTES, OVERLONG_LINE
from .server import SidecarServer
from .services.policy import BuildPolicy
from .services.project import open_project, open_saved_project
from .state import StateStore

logger = get_logger("app")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="autotest-core",
        description="AutoTest Desktop sidecar: JSON-RPC 2.0 over NDJSON stdio",
    )
    parser.add_argument("--version", action="store_true", help="打印版本后退出")
    parser.add_argument("--list-methods", action="store_true", help="打印方法表后退出")
    parser.add_argument("--call", metavar="METHOD", help="只调用一个方法后退出（调试）")
    parser.add_argument("--params", default="{}", help="--call 的 params JSON")
    parser.add_argument("--project", help="启动时打开的项目根目录")
    parser.add_argument("--app-data", help="应用数据目录（注册表/信任/账本/草稿/日志）")
    parser.add_argument("--state-file", help="状态文件路径（默认按平台）")
    parser.add_argument(
        "--build-timeout",
        type=float,
        default=None,
        help="覆盖所有 provider 的单次构建超时秒数（默认按域：data 60 / cases 300 / git 180 / runs 300；也可用 AUTOTEST_BUILD_TIMEOUTS）",
    )
    parser.add_argument("--max-workers", type=int, default=4, help="RPC 并发 worker 数")
    parser.add_argument("--log-level", default=os.environ.get("AUTOTEST_SIDECAR_LOG_LEVEL", "INFO"))
    return parser


def create_context(args: argparse.Namespace) -> Context:
    state = StateStore(Path(args.state_file).expanduser() if args.state_file else None)
    policy = BuildPolicy.from_env(all_timeout=args.build_timeout)
    app_data = Path(args.app_data).expanduser() if getattr(args, "app_data", None) else None
    context = Context.create(state=state, build_policy=policy, app_data=app_data)
    _seed_builtin_v2(context)
    return context


def _seed_builtin_v2(context: Context) -> None:
    """Register the bundled v2 engine and auto-trust only our own record.

    Seeding runs on every start so an app upgrade or a moved checkout replaces
    the stale path. The policy lives in :mod:`autotest_core.engines.builtin`
    because the project opener needs the same rule when it binds the engine of
    a pytest project that carries no manifest.
    """
    from .engines.builtin import ensure_bundled

    ensure_bundled(context)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.log_level)

    if args.version:
        print(f"{APP_NAME} {__version__} (protocol {PROTOCOL_VERSION})")
        return 0

    registry = build_registry()
    if args.list_methods:
        print(json.dumps(registry.describe(), ensure_ascii=False, indent=2))
        return 0

    context = create_context(args)
    if args.project:
        try:
            open_project(context, args.project)
        except RpcError as error:
            print(
                json.dumps({"error": error.to_error()}, ensure_ascii=False),
                file=sys.stderr,
            )
            return 1
    else:
        warning = open_saved_project(context)
        if warning:
            logger.warning("startup project warning", extra={"detail": warning})

    if args.call:
        return _call_once(registry, context, args.call, args.params)

    return _serve(registry, context, max_workers=args.max_workers)


def _call_once(registry: Any, context: Context, method: str, raw_params: str) -> int:
    try:
        try:
            params = json.loads(raw_params)
        except json.JSONDecodeError as exc:
            print(
                json.dumps(
                    {
                        "error": {
                            "code": -32602,
                            "message": "INVALID_PARAMS",
                            "data": {"detail": str(exc)},
                        }
                    }
                )
            )
            return 2
        try:
            result = registry.invoke(method, context, params)
        except RpcError as error:
            print(
                json.dumps(
                    {"jsonrpc": "2.0", "id": 1, "error": error.to_error()},
                    ensure_ascii=False,
                )
            )
            return 1
        print(json.dumps({"jsonrpc": "2.0", "id": 1, "result": result}, ensure_ascii=False))
        return 0
    finally:
        # One-shot calls can start a run; never leave its process behind.
        context.close()


def _read_stdin_line() -> str | None:
    raw = sys.stdin.buffer.readline(MAX_LINE_BYTES + 1)
    if not raw:
        return None
    if len(raw) > MAX_LINE_BYTES:
        # Drain the rest so the next request starts on a clean line. Reject the
        # frame regardless of whether the trailing newline was already read.
        while raw and not raw.endswith(b"\n"):
            raw = sys.stdin.buffer.readline(MAX_LINE_BYTES)
        return OVERLONG_LINE
    return raw.decode("utf-8", errors="replace")


def _write_stdout_line(line: str) -> None:
    sys.stdout.buffer.write(line.encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


def _install_signal_handlers() -> None:
    def stop(signum: int, _frame: Any) -> None:
        raise SystemExit(0)

    for name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        # Non-main thread or unsupported platform; the host will kill us.
        with contextlib.suppress(OSError, ValueError):
            signal.signal(sig, stop)


def _serve(registry: Any, context: Context, *, max_workers: int) -> int:
    _install_signal_handlers()
    server = SidecarServer(
        registry,
        context,
        read_line=_read_stdin_line,
        write_line=_write_stdout_line,
        max_workers=max_workers,
    )
    server.serve()
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through __main__
    raise SystemExit(main())
