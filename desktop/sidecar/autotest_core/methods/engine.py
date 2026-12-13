"""Engine management methods (``engine.*``).

Registration is the only way an engine becomes known to the host. Everything
here is explicit: no path inference, no language guessing. A broken manifest is
reported per entry instead of failing the whole list, so one bad install cannot
hide the others.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..engines.manifest import MANIFEST_FILE, ManifestError, load_manifest
from ..engines.registry import builtin_root
from ..errors import CONFLICT, ENGINE_NOT_FOUND, ENGINE_SCHEMA, RpcError
from ..params import Params
from ..registry import ParamDoc, Registry


def register(registry: Registry) -> None:
    registry.method(
        "engine.list",
        summary="已安装引擎：清单、信任与运行环境体检",
        params=(ParamDoc("enabledOnly", "boolean", False, "只列启用的引擎", False),),
    )(_list)

    registry.method(
        "engine.register",
        summary="按目录注册引擎（读取并校验 autotest.engine.yaml）",
        positional=("root",),
        params=(
            ParamDoc("root", "string", True, "引擎包目录"),
            ParamDoc("replace", "boolean", False, "覆盖同 id 的既有注册", False),
        ),
    )(_register)

    registry.method(
        "engine.unregister",
        summary="移除引擎注册与信任记录",
        positional=("engineId",),
        params=(ParamDoc("engineId", "string", True, "引擎 id"),),
    )(_unregister)

    registry.method(
        "engine.enable",
        summary="启用/禁用已注册引擎（禁用后项目只读打开）",
        positional=("engineId",),
        params=(
            ParamDoc("engineId", "string", True, "引擎 id"),
            ParamDoc("enabled", "boolean", False, "true 启用 / false 禁用", True),
        ),
    )(_enable)

    registry.method(
        "engine.reload",
        summary="重新读取注册表与清单",
    )(_reload)

    registry.method(
        "engine.trust",
        summary="确认信任当前清单/适配器/完整性哈希",
        positional=("engineId",),
        params=(ParamDoc("engineId", "string", True, "引擎 id"),),
    )(_trust)

    registry.method(
        "engine.info",
        summary="单个引擎的清单、信任与运行环境",
        params=(ParamDoc("engineId", "string", False, "缺省为当前项目的引擎"),),
    )(_info)

    registry.method(
        "engine.doctor",
        summary="引擎环境体检（宿主侧前置检查）",
        requires="trusted",
        params=(ParamDoc("engineId", "string", False, "缺省为当前项目的引擎"),),
    )(_doctor)

    registry.method(
        "engine.logs",
        summary="引擎进程的最近日志（Analyzer 不保留历史日志）",
        params=(
            ParamDoc("engineId", "string", False, "缺省为当前项目的引擎"),
            ParamDoc("limit", "integer", False, "最多行数", 200),
        ),
    )(_logs)


def _list(context: Any, params: Params) -> dict[str, Any]:
    enabled_only = params.as_bool("enabledOnly", default=False) or False
    workspace = context.workspace_v2
    engines: list[dict[str, Any]] = []
    current_id = (
        workspace.manifest.id
        if workspace is not None and workspace.manifest is not None
        else None
    )
    for entry in context.registry_v2.list():
        if enabled_only and not entry.enabled:
            continue
        try:
            manifest = load_manifest(entry.root)
        except ManifestError as exc:
            engines.append(
                {
                    "id": entry.id,
                    "root": str(entry.root),
                    "enabled": entry.enabled,
                    "state": "broken",
                    "error": exc.as_data(),
                }
            )
            continue
        scope = "project" if manifest.kind == "project" else "installed"
        trust = context.trust_v2.check(manifest, scope=scope)
        engines.append(
            {
                "id": manifest.id,
                "name": manifest.name,
                "version": manifest.version,
                "kind": manifest.kind,
                "root": str(manifest.root),
                "enabled": entry.enabled,
                "state": (
                    "disabled" if not entry.enabled else ("ok" if trust.ok else "attention")
                ),
                "manifest": manifest.describe(),
                "manifestPath": str(manifest.path),
                # 停用即只读：能力行不能和「已停用 / 项目只读」的提示互相矛盾。
                "profile": _profile(manifest, trust.ok and entry.enabled),
                "trust": trust.as_dict(),
                "available": manifest.available,
                "active": manifest.id == current_id,
            }
        )
    if (
        workspace is not None
        and workspace.manifest is not None
        and not any(item.get("id") == current_id for item in engines)
    ):
        manifest = workspace.manifest
        registered = context.registry_v2.find(manifest.id)
        enabled = registered.enabled if registered is not None else True
        # 两种到达这里的路径：项目内引擎（注册表里没有），或只被 enabledOnly
        # 过滤掉的停用引擎。后者不能补回来，否则「添加项目」会列出停用引擎。
        if enabled or not enabled_only:
            trust = workspace.trust_state or {}
            trusted = bool(trust.get("ok")) and enabled
            engines.append(
                {
                    "id": manifest.id,
                    "name": manifest.name,
                    "version": manifest.version,
                    "kind": manifest.kind,
                    "root": str(manifest.root),
                    "enabled": enabled,
                    "state": (
                        "disabled"
                        if not enabled
                        else ("ok" if trusted else "attention")
                    ),
                    "manifest": manifest.describe(),
                    "manifestPath": str(manifest.path),
                    "profile": _profile(manifest, trusted),
                    "trust": workspace.trust_state,
                    "available": manifest.available,
                    "active": True,
                }
            )
    bundled = builtin_root()
    return {
        "schemaVersion": 2,
        # 注册表位置与随包引擎根：引擎页要显示「配置存在哪里」，不猜路径。
        "registry": str(context.registry_v2.path),
        "builtinRoot": str(bundled) if bundled is not None else None,
        "engines": engines,
        "current": current_id,
    }


def _register(context: Any, params: Params) -> dict[str, Any]:
    raw_root = params.as_str("root", required=True)
    assert raw_root is not None
    root = Path(raw_root).expanduser()
    if not root.is_dir():
        raise RpcError(
            ENGINE_SCHEMA,
            "ENGINE_SCHEMA",
            {"code": "E_ENGINE_PATH", "message": f"目录不存在：{root}"},
        )
    try:
        manifest = load_manifest(root / MANIFEST_FILE)
    except ManifestError as exc:
        raise RpcError(ENGINE_SCHEMA, "ENGINE_SCHEMA", exc.as_data()) from exc
    try:
        entry = context.registry_v2.register(
            manifest, replace=bool(params.as_bool("replace", default=False))
        )
    except ManifestError as exc:
        # 同 id 已注册：给前端一个可判别的码，由引擎页决定要不要「覆盖注册」。
        raise RpcError(
            CONFLICT,
            "CONFLICT",
            {
                "code": "E_ENGINE_EXISTS",
                "stage": "register",
                "message": str(exc),
                "engineId": manifest.id,
            },
        ) from exc
    scope = "project" if manifest.kind == "project" else "installed"
    trust = context.trust_v2.check(manifest, scope=scope)
    return {
        "schemaVersion": 2,
        "engine": entry.describe(),
        "manifestInfo": manifest.describe(),
        "trust": trust.as_dict(),
    }


def _unregister(context: Any, params: Params) -> dict[str, Any]:
    engine_id = params.as_str("engineId", required=True)
    assert engine_id is not None
    removed = context.registry_v2.unregister(engine_id)
    if not removed:
        # 没移除任何东西就是失败：别让 UI 弹「已移除」的成功提示。
        raise RpcError(
            ENGINE_NOT_FOUND,
            "ENGINE_NOT_FOUND",
            {"code": "E_ENGINE_NOT_FOUND", "engineId": engine_id},
        )
    workspace = context.workspace_v2
    if (
        workspace is not None
        and workspace.manifest is not None
        and workspace.manifest.id == engine_id
    ):
        analyzer = getattr(context, "analyzer_v2", None)
        if analyzer is not None:
            analyzer.close()
        workspace.set_manifest(None)
        workspace.set_trust(None)
        watcher = getattr(context, "watcher_v2", None)
        if watcher is not None:
            watcher.update_manifest(None)
    return {
        "schemaVersion": 2,
        "ok": removed,
        "engineId": engine_id,
    }


def _enable(context: Any, params: Params) -> dict[str, Any]:
    engine_id = params.as_str("engineId", required=True)
    assert engine_id is not None
    enabled = params.as_bool("enabled", default=True)
    if context.registry_v2.find(engine_id) is None:
        raise RpcError(
            ENGINE_NOT_FOUND,
            "ENGINE_NOT_FOUND",
            {"code": "E_ENGINE_NOT_FOUND", "message": f"引擎未安装：{engine_id}"},
        )
    updated = context.registry_v2.set_enabled(engine_id, bool(enabled))
    workspace = context.workspace_v2
    if workspace is not None:
        manifest = workspace.manifest
        if not enabled and manifest is not None and manifest.id == engine_id:
            analyzer = getattr(context, "analyzer_v2", None)
            if analyzer is not None:
                analyzer.close()
            workspace.set_manifest(None)
            workspace.set_trust(None)
            watcher = getattr(context, "watcher_v2", None)
            if watcher is not None:
                watcher.update_manifest(None)
        elif enabled and manifest is None:
            project_v2 = context.project_v2
            if project_v2 is not None and project_v2.engine_id == engine_id:
                loaded = _load_registered(context, engine_id)
                if loaded is not None:
                    workspace.set_manifest(loaded)
                    state = context.trust_v2.check(loaded, scope="installed")
                    workspace.set_trust(state.as_dict())
    return {
        "schemaVersion": 2,
        "engine": updated.describe(),
        "activeProjectUsesThisEngine": bool(
            workspace is not None
            and workspace.manifest is not None
            and workspace.manifest.id == engine_id
        ),
    }


def _reload(context: Any, params: Params) -> dict[str, Any]:
    workspace = context.workspace_v2
    if workspace is None:
        return _list(context, params)
    manifest_path = (
        workspace.manifest.path
        if workspace.manifest is not None
        else context.project.root / MANIFEST_FILE
    )
    loaded = None
    if manifest_path.is_file():
        try:
            loaded = load_manifest(manifest_path)
        except ManifestError as exc:
            raise RpcError(ENGINE_SCHEMA, "ENGINE_SCHEMA", exc.as_data()) from exc
    if loaded is not None:
        registered = context.registry_v2.find(loaded.id)
        if registered is not None and not registered.enabled:
            # 停用状态只能由 engine.enable 解除；重新读取不偷偷把它绑回来。
            loaded = None
    workspace.set_manifest(loaded)
    analyzer = getattr(context, "analyzer_v2", None)
    if analyzer is not None:
        analyzer.close()
    watcher = getattr(context, "watcher_v2", None)
    if watcher is not None:
        watcher.update_manifest(loaded)
    if loaded is not None:
        scope = "project" if loaded.kind == "project" else "installed"
        state = context.trust_v2.check(loaded, scope=scope)
        workspace.set_trust(state.as_dict())
    else:
        workspace.set_trust(None)
    return _list(context, params)


def _profile(manifest: Any, trusted: bool) -> str:
    return manifest.profile(trusted=trusted)


def _load_registered(context: Any, engine_id: str) -> Any | None:
    """读取已注册引擎的清单；清单坏掉时给前端一个可读的 RpcError，而不是内部错误。"""
    try:
        return context.registry_v2.load(engine_id)
    except ManifestError as exc:
        raise RpcError(ENGINE_SCHEMA, "ENGINE_SCHEMA", exc.as_data()) from exc


def _trust(context: Any, params: Params) -> dict[str, Any]:
    engine_id = params.as_str("engineId", required=True)
    assert engine_id is not None
    workspace = context.workspace_v2
    if workspace is None:
        manifest = _load_registered(context, engine_id)
        if manifest is None:
            raise RpcError(
                ENGINE_NOT_FOUND,
                "ENGINE_NOT_FOUND",
                {"code": "E_ENGINE_NOT_FOUND", "engineId": engine_id},
            )
        scope = "project" if manifest.kind == "project" else "installed"
        state = context.trust_v2.trust(manifest, scope=scope)
        return {
            "schemaVersion": 2,
            "engineId": engine_id,
            "trust": state.as_dict(),
            "status": state.as_dict(),
        }
    manifest = workspace.manifest
    if manifest is None or manifest.id != engine_id:
        manifest = _load_registered(context, engine_id)
    if manifest is None or manifest.id != engine_id:
        raise RpcError(
            ENGINE_NOT_FOUND,
            "ENGINE_NOT_FOUND",
            {"code": "E_ENGINE_NOT_FOUND", "engineId": engine_id},
        )
    scope = "project" if manifest.kind == "project" else "installed"
    state = context.trust_v2.trust(manifest, scope=scope)
    if workspace.manifest is not None and workspace.manifest.id == engine_id:
        workspace.set_trust(state.as_dict())
    return {
        "schemaVersion": 2,
        "engineId": engine_id,
        "trust": state.as_dict(),
        "status": state.as_dict(),
    }


def _info(context: Any, params: Params) -> dict[str, Any]:
    engine_id = params.as_str("engineId", default=None)
    workspace = context.workspace_v2
    if (
        engine_id
        and context.registry_v2.find(engine_id) is not None
        and (
            workspace is None
            or workspace.manifest is None
            or workspace.manifest.id != engine_id
        )
    ):
        manifest = context.registry_v2.load(engine_id)
        if manifest is not None:
            scope = "project" if manifest.kind == "project" else "installed"
            trust = context.trust_v2.check(manifest, scope=scope)
            return {
                "schemaVersion": 2,
                "engine": {
                    "id": manifest.id,
                    "manifest": manifest.describe(),
                    "trust": trust.as_dict(),
                    "available": manifest.available,
                },
            }
    if workspace is None:
        if engine_id:
            raise RpcError(
                ENGINE_NOT_FOUND,
                "ENGINE_NOT_FOUND",
                {"code": "E_ENGINE_NOT_FOUND", "engineId": engine_id},
            )
        return {"schemaVersion": 2, "engine": None}
    manifest = workspace.manifest
    if engine_id and (manifest is None or manifest.id != engine_id):
        manifest = context.registry_v2.load(engine_id)
    if manifest is None:
        return {"schemaVersion": 2, "engine": None}
    if engine_id and engine_id != manifest.id:
        raise RpcError(
            ENGINE_NOT_FOUND,
            "ENGINE_NOT_FOUND",
            {"code": "E_ENGINE_NOT_FOUND", "engineId": engine_id},
        )
    scope = "project" if manifest.kind == "project" else "installed"
    trust = context.trust_v2.check(manifest, scope=scope)
    return {
        "schemaVersion": 2,
        "engine": {
            "id": manifest.id,
            "manifest": manifest.describe(),
            "trust": trust.as_dict(),
            "available": manifest.available,
        },
    }


def _doctor(context: Any, params: Params) -> dict[str, Any]:
    engine_id = params.as_str("engineId", default=None)
    workspace = context.workspace_v2
    if workspace is None:
        return {
            "schemaVersion": 2,
            "engineId": engine_id,
            "ok": False,
            "checks": [
                {"name": "engine", "ok": False, "message": "项目没有绑定引擎"}
            ],
        }
    manifest = workspace.manifest
    if manifest is None:
        return {
            "schemaVersion": 2,
            "engineId": None,
            "ok": False,
            "checks": [{"name": "engine", "ok": False, "message": "项目没有绑定引擎"}],
        }
    if engine_id and engine_id != manifest.id:
        raise RpcError(
            ENGINE_NOT_FOUND,
            "ENGINE_NOT_FOUND",
            {"code": "E_ENGINE_NOT_FOUND", "engineId": engine_id},
        )
    state = workspace.trust_state or {"ok": False, "reasons": ["未检查"]}
    checks = [
        {
            "name": "trust",
            "ok": bool(state.get("ok")),
            "message": "引擎已信任" if state.get("ok") else "；".join(state.get("reasons") or []),
        }
    ]
    from ..engines.preflight import check_tools
    from ..engines.toolchain import project_python

    project_root = context.project.root if context.project is not None else None
    python = (
        project_python(context.project_configs, project_root, engine_root=manifest.root)
        if project_root is not None
        else None
    )
    checks.extend(
        tool.as_dict()
        for tool in check_tools(
            manifest,
            project_root=project_root,
            python=python,
        )
    )
    return {
        "schemaVersion": 2,
        "engineId": manifest.id,
        "python": python,
        "ok": all(item["ok"] for item in checks),
        "checks": checks,
    }


def _logs(context: Any, params: Params) -> dict[str, Any]:
    workspace = context.workspace_v2
    engine_id = params.as_str("engineId", default=None) or (
        workspace.manifest.id
        if workspace is not None and workspace.manifest is not None
        else None
    )
    analyzer = getattr(context, "analyzer_v2", None)
    return {
        "schemaVersion": 2,
        "engineId": engine_id,
        "lines": [],
        **({"analyzer": analyzer.status()} if analyzer is not None else {}),
        "note": "v2 Analyzer 按需启动且不保留历史日志",
    }


__all__ = ["register"]
