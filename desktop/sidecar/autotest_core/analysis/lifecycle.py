"""Analyzer lifecycle: trust-checked, lazy, single-flight.

The analyzer is spawned only when the workspace first needs semantic data and
only after trust passed. One process serves both kinds (design doc 6.1); an
``analyze(all)`` replaces the projection atomically, and a failed analysis
keeps the previous projection.

This module is the only place that starts third-party code. It must therefore
be conservative: no adapter, no trust, or missing tools means no spawn.
"""

from __future__ import annotations

import threading
import uuid
from typing import Any

from ..engines.manifest import ManifestError, load_manifest
from ..errors import (
    ENGINE_CRASH,
    ENGINE_PROTOCOL,
    ENGINE_SCHEMA,
    ENGINE_TOOLCHAIN,
    ENGINE_UNTRUSTED,
    TIMEOUT,
    RpcError,
)
from .client import (
    AnalyzerError,
    AnalyzerProcess,
    AnalyzerProtocolError,
    AnalyzerTimeout,
    HelloInfo,
)
from .units import UnitError, validate_analyze_result, validate_diagnostic

__all__ = ["AnalyzerLifecycle"]


class AnalyzerLifecycle:
    def __init__(self, context: Any, workspace: Any) -> None:
        self.context = context
        self.workspace = workspace
        self._lock = threading.RLock()
        self._process: AnalyzerProcess | None = None
        self._hello: HelloInfo | None = None
        self._loaded = False
        self._diagnostics: list[dict[str, Any]] = []
        self._last_error: str | None = None
        self._manifest_mtime: int | None = None

    # -- public -----------------------------------------------------------
    def load(self, kind: str) -> None:
        """Ensure the projection for ``kind`` has been built once."""
        with self._lock:
            self._refresh_manifest()
            manifest = self._manifest()
            self._sync_namespace(manifest)
            if self._loaded and self._process is not None and self._process.alive:
                return
            self.ensure_started()
            self._analyze_all()
            self._loaded = True

    def reload_all(self) -> None:
        """Force a full rebuild (global input / schema change / refresh)."""
        with self._lock:
            self.ensure_started()
            self._analyze_all()
            self._loaded = True

    def analyze_files(self, files: list[str]) -> None:
        """Incremental rebuild for the given project-relative files."""
        if not files:
            return
        with self._lock:
            self.ensure_started()
            assert self._process is not None
            analysis_id = f"an-{uuid.uuid4().hex[:12]}"
            try:
                raw = self._process.analyze(
                    analysis_id=analysis_id,
                    mode="files",
                    files=files,
                    roots=self.workspace.describe_roots(),
                    options={"projectRoot": str(self.workspace.root)},
                )
                result = validate_analyze_result(raw)
            except AnalyzerError as error:
                self._last_error = str(error)
                raise self._rpc_error(error) from error
            except UnitError as error:
                self._last_error = str(error)
                raise self._schema_error(error) from error
            self._merge_diagnostics(result["diagnostics"], files)
            self.workspace.set_diagnostics(self._diagnostics)
            self.workspace.apply(result["units"], mode="files")
            self._loaded = True

    def _merge_diagnostics(
        self,
        diagnostics: list[dict[str, Any]],
        files: list[str],
    ) -> None:
        changed = set(files)
        kept = [
            item
            for item in self._diagnostics
            if item.get("uri") not in changed
        ]
        self._diagnostics = kept + list(diagnostics)

    def ensure_started(self) -> HelloInfo:
        with self._lock:
            self._refresh_manifest()
            manifest = self._manifest()
            self._sync_namespace(manifest)
            if self._process is not None and self._process.alive:
                assert self._hello is not None
                return self._hello
            self._require_trust(manifest)
            self._require_tools(manifest)
            adapter = manifest.analysis.adapter  # checked by _manifest
            assert adapter is not None
            process = AnalyzerProcess(
                _adapter_command(
                    manifest, adapter, self.workspace.root, python=self._python(manifest)
                ),
                cwd=manifest.adapter_cwd(),
                env=self._env(manifest),
            )
            try:
                hello = process.start()
            except AnalyzerError as error:
                process.close(grace=0.5)
                raise self._rpc_error(error) from error
            if not hello.has("analyze"):
                process.close(grace=0.5)
                raise RpcError(
                    ENGINE_PROTOCOL,
                    "ENGINE_PROTOCOL",
                    {
                        "code": "E_ENGINE_PROTOCOL",
                        "stage": "hello",
                        "message": "适配器没有声明 analyze 能力",
                    },
                )
            self._process = process
            self._hello = hello
            self._last_error = None
            return hello

    def validate(self, files: list[dict[str, str]], *, level: str = "syntax") -> list[dict[str, Any]]:
        with self._lock:
            self.ensure_started()
            assert self._process is not None
            try:
                raw = self._process.validate(files, level=level)
                diagnostics = raw.get("diagnostics", []) if isinstance(raw, dict) else []
                return [
                    validate_diagnostic(item, f"diagnostics[{index}]")
                    for index, item in enumerate(diagnostics)
                ]
            except AnalyzerError as error:
                raise self._rpc_error(error) from error
            except UnitError as error:
                raise self._schema_error(error) from error

    def run_adapter(
        self,
        *,
        run_id: str,
        targets: list[str],
        filters: dict[str, Any],
        env: str | None,
        timeout_sec: int,
        on_log: Any = None,
    ) -> dict[str, Any]:
        """Execute through the optional Executor protocol (``execution.mode: adapter``)."""
        with self._lock:
            self.ensure_started()
            assert self._process is not None
            process = self._process
            finished = threading.Event()
            outcome: dict[str, Any] = {}

            def handler(method: str, params: Any) -> None:
                if not isinstance(params, dict):
                    return
                if method == "run.log":
                    line = params.get("line")
                    if isinstance(line, str) and on_log is not None:
                        on_log(line)
                elif method == "run.finished" and params.get("runId") == run_id:
                    outcome.update(params)
                    finished.set()

            process.set_notification_handler(handler)
            try:
                process.request(
                    "run.start",
                    {
                        "runId": run_id,
                        "targets": list(targets),
                        "filters": dict(filters or {}),
                        "env": env,
                        "timeoutSec": timeout_sec,
                    },
                    timeout=30.0,
                )
            except AnalyzerError as error:
                process.set_notification_handler(None)
                raise self._rpc_error(error) from error
            try:
                if not finished.wait(timeout=max(1, timeout_sec) + 30):
                    raise AnalyzerTimeout(
                        "适配器没有在超时前报告 run.finished",
                        detail=f"runId={run_id}",
                    )
            except AnalyzerTimeout as error:
                raise self._rpc_error(error) from error
            finally:
                process.set_notification_handler(None)
            return outcome

    def cancel_adapter(self, run_id: str) -> None:
        """Best-effort cancel for an Executor-mode run."""
        process = self._process
        if process is None or not process.alive:
            return
        try:
            process.request("run.cancel", {"runId": run_id}, timeout=10.0)
        except AnalyzerError:
            return

    def rows(self, groups: list[dict[str, Any]]) -> dict[str, Any]:
        """Lazy data rows from the analyzer (``rows`` method)."""
        with self._lock:
            self.ensure_started()
            assert self._process is not None
            try:
                raw = self._process.rows(groups)
            except AnalyzerError as error:
                raise self._rpc_error(error) from error
            if not isinstance(raw, dict):
                return {"groups": {}}
            return raw

    def close(self) -> None:
        with self._lock:
            process = self._process
            self._process = None
            self._hello = None
            self._loaded = False
        if process is not None:
            process.close()

    def reset_loaded(self) -> None:
        """Force the next ``load`` to re-analyze (used after ``workspace.refresh``)."""
        with self._lock:
            self._loaded = False

    def status(self) -> dict[str, Any]:
        process = self._process
        return {
            "state": "running" if process is not None and process.alive else "idle",
            "loaded": self._loaded,
            "engine": self._hello.engine_id if self._hello is not None else None,
            "protocol": str(self._hello.version) if self._hello is not None else None,
            "diagnostics": len(self._diagnostics),
            "lastError": self._last_error,
        }

    @property
    def diagnostics(self) -> list[dict[str, Any]]:
        return list(self._diagnostics)

    # -- analysis ---------------------------------------------------------
    def _analyze_all(self) -> None:
        assert self._process is not None
        analysis_id = f"an-{uuid.uuid4().hex[:12]}"
        roots = self.workspace.describe_roots()
        try:
            raw = self._process.analyze(
                analysis_id=analysis_id,
                mode="all",
                roots=roots,
                options={"projectRoot": str(self.workspace.root)},
            )
            result = validate_analyze_result(raw)
        except AnalyzerError as error:
            self._last_error = str(error)
            raise self._rpc_error(error) from error
        except UnitError as error:
            self._last_error = str(error)
            raise self._schema_error(error) from error
        self._diagnostics = result["diagnostics"]
        self.workspace.set_diagnostics(self._diagnostics)
        self.workspace.apply(result["units"], mode="all")

    # -- guards -----------------------------------------------------------
    def _manifest(self) -> Any:
        manifest = self.workspace.manifest
        if manifest is None or manifest.analysis is None or manifest.analysis.adapter is None:
            raise RpcError(
                ENGINE_SCHEMA,
                "ENGINE_SCHEMA",
                {
                    "code": "E_ENGINE_SCHEMA",
                    "stage": "analysis",
                    "message": "引擎没有声明 analysis.adapter",
                },
            )
        return manifest

    def _refresh_manifest(self) -> None:
        """Pick up a changed manifest file without requiring ``engine.reload``."""
        manifest = self.workspace.manifest
        if manifest is None:
            return
        try:
            mtime = manifest.path.stat().st_mtime_ns
        except OSError:
            return
        if self._manifest_mtime is None:
            self._manifest_mtime = mtime
            return
        if mtime == self._manifest_mtime:
            return
        self._manifest_mtime = mtime
        try:
            loaded = load_manifest(manifest.path)
        except ManifestError:
            return
        if loaded.id != manifest.id:
            return
        self.workspace.set_manifest(loaded)
        watcher = getattr(self.context, "watcher_v2", None)
        if watcher is not None:
            watcher.update_manifest(loaded)
        scope = "project" if loaded.kind == "project" else "installed"
        state = self.context.trust_v2.check(loaded, scope=scope)
        self.workspace.set_trust(state.as_dict())

    def _sync_namespace(self, manifest: Any) -> None:
        """Invalidate caches when analysis semantics or adapter bytes change."""
        namespace = (
            f"{manifest.id}:{manifest.analysis.schema}:"
            f"{manifest.adapter_entry_hash() or '-'}:{self._python(manifest)}"
        )
        if self.workspace.set_namespace(namespace):
            self.close()

    def _python(self, manifest: Any) -> str:
        """The interpreter for this project (saved choice or auto)."""
        from ..engines.toolchain import project_python

        return project_python(
            self.context.project_configs,
            self.workspace.root,
            engine_root=manifest.root,
        )

    def _require_trust(self, manifest: Any) -> None:
        state = self.workspace.trust_state or {}
        if state.get("ok"):
            return
        reasons = state.get("reasons") or ["引擎未受信任"]
        raise RpcError(
            ENGINE_UNTRUSTED,
            "ENGINE_UNTRUSTED",
            {
                "code": "E_UNTRUSTED",
                "stage": "trust",
                "message": "；".join(str(item) for item in reasons),
                "engineId": manifest.id,
            },
        )

    def _require_tools(self, manifest: Any) -> None:
        from ..engines.preflight import check_tools, failed_tools

        failed = failed_tools(
            check_tools(
                manifest,
                project_root=self.workspace.root,
                python=self._python(manifest),
            )
        )
        if failed:
            raise RpcError(
                ENGINE_TOOLCHAIN,
                "ENGINE_TOOLCHAIN",
                {
                    "code": "E_TOOLCHAIN",
                    "stage": "preflight",
                    "message": "；".join(check.message for check in failed),
                    "python": self._python(manifest),
                    "hint": "在「项目配置」里选择该项目的 Python 解释器（或修正其依赖）",
                    "fix": "project.python.repair",
                    "detail": [check.as_dict() for check in failed],
                },
            )

    def _env(self, manifest: Any) -> dict[str, str]:
        from ..execution.command import merge_env

        adapter = manifest.analysis.adapter
        return merge_env(
            runtime_env=manifest.runtime.env,
            extra=adapter.env if adapter is not None else None,
        )

    # -- errors -----------------------------------------------------------
    def _rpc_error(self, error: AnalyzerError) -> RpcError:
        if isinstance(error, AnalyzerTimeout):
            return RpcError(
                TIMEOUT,
                "TIMEOUT",
                {"code": "E_ENGINE_TIMEOUT", "stage": "analyze", "message": error.message},
            )
        if isinstance(error, AnalyzerProtocolError):
            return RpcError(
                ENGINE_PROTOCOL,
                "ENGINE_PROTOCOL",
                {
                    "code": "E_ENGINE_PROTOCOL",
                    "stage": "protocol",
                    "message": error.message,
                    "detail": error.detail,
                },
            )
        return RpcError(
            ENGINE_CRASH,
            "ENGINE_CRASH",
            {
                "code": "E_ENGINE_CRASH",
                "stage": "analyze",
                "message": error.message,
                "detail": error.detail,
            },
        )

    def _schema_error(self, error: UnitError) -> RpcError:
        return RpcError(ENGINE_SCHEMA, "ENGINE_SCHEMA", error.as_data())


def _adapter_command(
    manifest: Any, adapter: Any, project_root: Any, *, python: str | None = None
) -> list[str]:
    """Resolve ``{python}`` in the manifest's adapter argv."""
    from ..engines.toolchain import python_executable

    resolved = python or python_executable(project_root, engine_root=manifest.root)
    return [item.replace("{python}", resolved) for item in adapter.command]
