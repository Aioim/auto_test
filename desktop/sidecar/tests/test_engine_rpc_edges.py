"""引擎 RPC 的边界行为：重复注册、未知 id、停用引擎的 profile 与重新读取。

这些用例覆盖的是「用户能点到的死路」：重复注册要能给出可判别的冲突码，
停用引擎不能一边说只读一边宣称可编辑/可运行，重新读取不能把停用引擎偷偷
绑回当前项目。
"""

from __future__ import annotations

import pytest
from autotest_core.errors import CONFLICT, RpcError
from autotest_core.methods import build_registry

from tests.helpers import make_context, new_temp_dir
from tests.test_engine_manifest_v2 import GO_MANIFEST
from tests.test_engine_registry_v2 import make_engine
from tests.test_engine_v2_rpc import make_project


def test_duplicate_register_is_a_conflict_with_a_stable_code() -> None:
    root = make_engine()
    context = make_context(new_temp_dir())
    registry = build_registry()
    registry.invoke("engine.register", context, {"root": str(root)})

    with pytest.raises(RpcError) as caught:
        registry.invoke("engine.register", context, {"root": str(root)})

    error = caught.value
    assert error.code == CONFLICT
    assert isinstance(error.data, dict)
    assert error.data["code"] == "E_ENGINE_EXISTS"
    assert error.data["engineId"] == "installed-engine"
    # 给人看的那句话来自 ManifestError，不是 RPC 层的内部错误文案。
    assert "已注册" in error.data["message"]

    replaced = registry.invoke(
        "engine.register", context, {"root": str(root), "replace": True}
    )
    assert replaced["engine"]["id"] == "installed-engine"
    context.close()


def test_unregister_unknown_engine_is_not_found() -> None:
    context = make_context(new_temp_dir())
    registry = build_registry()
    with pytest.raises(RpcError) as caught:
        registry.invoke("engine.unregister", context, {"engineId": "missing"})
    assert caught.value.data == {"code": "E_ENGINE_NOT_FOUND", "engineId": "missing"}
    context.close()


def test_disabled_engine_reports_readonly_profile() -> None:
    root = new_temp_dir() / "engine"
    root.mkdir()
    (root / "autotest.engine.yaml").write_text(GO_MANIFEST, encoding="utf-8")
    context = make_context(new_temp_dir())
    registry = build_registry()
    registry.invoke("engine.register", context, {"root": str(root)})
    registry.invoke("engine.trust", context, {"engineId": "go-junit"})

    enabled = registry.invoke("engine.list", context, {})["engines"][0]
    assert enabled["state"] == "ok"
    assert enabled["profile"] == "full"

    registry.invoke(
        "engine.enable", context, {"engineId": "go-junit", "enabled": False}
    )
    disabled = registry.invoke("engine.list", context, {})["engines"][0]
    assert disabled["state"] == "disabled"
    # 停用即只读：能力行不能和「项目只读打开」的提示互相矛盾。
    assert disabled["profile"] == "readonly"
    context.close()


def test_reload_does_not_rebind_a_disabled_engine() -> None:
    root, context = make_project()
    registry = build_registry()
    registry.invoke("engine.register", context, {"root": str(root)})
    registry.invoke("engine.trust", context, {"engineId": "trust-engine"})
    registry.invoke(
        "engine.enable", context, {"engineId": "trust-engine", "enabled": False}
    )
    assert context.workspace_v2.manifest is None

    reloaded = registry.invoke("engine.reload", context, {})
    assert context.workspace_v2.manifest is None
    assert reloaded["current"] is None
    assert [item["state"] for item in reloaded["engines"]] == ["disabled"]

    # 「添加项目」只列启用的引擎：停用的当前引擎不能借兜底条目混进来。
    enabled_only = registry.invoke("engine.list", context, {"enabledOnly": True})
    assert enabled_only["engines"] == []
    context.close()
