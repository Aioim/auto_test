"""Case authoring methods (``cases.*``).

Validation is delegated to the engine adapter so the engine owns its language
rules; the host only resolves the path (authoring boundary) and enforces the
manifest's validation level. ``syntax`` never executes user code.
"""

from __future__ import annotations

import json
from typing import Any

from ..errors import EDIT_FAILED, PROJECT_NOT_FOUND, RpcError
from ..params import Params
from ..path_policy import PathError
from ..registry import ParamDoc, Registry

VALID_LEVELS = ("syntax", "collect", "none")


def register(registry: Registry) -> None:
    for name, summary in (
        ("draft.save", "保存编辑器草稿（2s 去抖，崩溃后可恢复）"),
        ("draft.get", "读取某个文件的草稿"),
        ("draft.list", "列出当前项目的草稿"),
        ("draft.clear", "丢弃草稿（保存或放弃后调用）"),
    ):
        requires = "trusted" if name in ("draft.save", "draft.clear") else "none"
        registry.method(name, summary=summary, requires=requires)(_draft_handler(name))

    registry.method(
        "cases.validate",
        summary="校验待保存的用例文本（level=syntax 只解析，不执行代码）",
        requires="trusted",
        params=(
            ParamDoc("path", "string", True, "项目相对路径"),
            ParamDoc("text", "string", False, "待校验内容；缺省读磁盘"),
            ParamDoc("level", "string", False, "syntax / collect / none；缺省用清单配置", None),
            ParamDoc("rootId", "string", False, "根 id；缺省按项目相对路径解析"),
        ),
    )(_validate)

    registry.method(
        "edit.undo",
        summary="撤销最近一次保存：用 .autotest/edits 里的快照覆盖当前文件",
        positional=("path",),
        requires="trusted",
        params=(
            ParamDoc("path", "string", True, "项目相对路径"),
            ParamDoc("rootId", "string", False, "根 id；缺省按项目相对路径解析"),
        ),
    )(_undo)

    registry.method(
        "cases.create",
        summary="按引擎模板新建用例文件（目标路径受 authoring 边界约束）",
        requires="trusted",
        params=(
            ParamDoc("templateId", "string", True, "清单 authoring.create[].id"),
            ParamDoc("fields", "object", False, "模板字段值", {}),
            ParamDoc("target", "string", False, "覆盖清单里的目标路径模板"),
            ParamDoc("rootId", "string", False, "多个 testCase 根时必须指定"),
        ),
    )(_create)

    registry.method(
        "cases.templates",
        summary="引擎声明的新建用例模板（字段、目标路径、可写入的根）",
    )(_templates)


def _undo(context: Any, params: Params) -> dict[str, Any]:
    project = context.project
    if project is None:
        raise RpcError(
            PROJECT_NOT_FOUND,
            "PROJECT_NOT_FOUND",
            {"code": "E_PROJECT_NOT_FOUND", "message": "尚未打开项目"},
        )
    root_id = params.as_str("rootId", default=None)
    path = params.as_str("path", required=True) or ""
    try:
        resolved = project.policy.resolve_write(root_id, path)
    except PathError as error:
        raise RpcError(EDIT_FAILED, "EDIT_FAILED", error.as_data()) from error
    relative = project.policy.project_relative(resolved.root_id, resolved.relative)
    try:
        restored = project.backups.undo(relative)
    except FileNotFoundError as exc:
        raise RpcError(
            EDIT_FAILED,
            "EDIT_FAILED",
            {
                "code": "E_NOT_FOUND",
                "stage": "undo",
                "message": f"没有可撤销的保存：{relative}",
                "detail": None,
            },
        ) from exc
    return {**restored}


def _draft_handler(name: str):
    def handler(context: Any, params: Params) -> dict[str, Any]:
        project = context.project
        if project is None:
            raise RpcError(
                PROJECT_NOT_FOUND,
                "PROJECT_NOT_FOUND",
                {"code": "E_PROJECT_NOT_FOUND", "message": "尚未打开项目"},
            )
        if name == "draft.list":
            return {"drafts": context.drafts.list(project.id)}
        path = params.as_str("path", required=True) or ""
        normalized = path.replace("\\", "/")
        if name == "draft.save":
            text = params.as_str("text", required=True, allow_empty=True, max_len=2 * 1024 * 1024) or ""
            version = params.as_str("version", default=None)
            try:
                saved = context.drafts.save(project.id, normalized, text, version)
            except ValueError as exc:
                raise RpcError(
                    EDIT_FAILED,
                    "EDIT_FAILED",
                    {"code": "E_TOO_LARGE", "stage": "draft", "message": str(exc), "detail": None},
                ) from exc
            return {"draft": saved}
        if name == "draft.get":
            record = context.drafts.get(project.id, normalized)
            return {"draft": record}
        cleared = context.drafts.clear(project.id, normalized)
        return {"cleared": cleared}

    return handler


def _templates(context: Any, params: Params) -> dict[str, Any]:
    """清单里的新建模板，加上当前项目里可写入的根。

    The create form is engine data, not UI code: a new language only has to
    declare ``authoring.create``. Roots come from the project so the dialog can
    ask when several testCase roots exist.
    """
    workspace = context.workspace_v2
    if workspace is None or workspace.manifest is None:
        return {"schemaVersion": 2, "create": False, "templates": []}
    manifest = workspace.manifest
    if not manifest.available.get("create"):
        return {"schemaVersion": 2, "create": False, "templates": []}
    creates = list(manifest.authoring.create)
    project = context.project
    rules = list(project.policy.project_rules()) if project is not None else []
    templates = [
        {
            "id": template.id,
            "name": template.name,
            "template": template.template,
            "target": template.target,
            "rootKind": template.root_kind,
            "roots": [
                {"id": rule.id, "path": rule.relative, "writable": rule.writable}
                for rule in rules
                if rule.kind == template.root_kind
            ],
            "fields": [
                {
                    "name": item.name,
                    "type": item.type,
                    "required": item.required,
                    **({"default": item.default} if item.default is not None else {}),
                    **({"label": item.label} if item.label else {}),
                    **({"help": item.help} if item.help else {}),
                }
                for item in template.fields
            ],
        }
        for template in creates
    ]
    return {
        "schemaVersion": 2,
        "create": bool(templates),
        "engineId": manifest.id,
        "templates": templates,
    }


def _create(context: Any, params: Params) -> dict[str, Any]:
    project = context.project
    workspace = context.workspace_v2
    manifest = workspace.manifest if workspace is not None else None
    if project is None or manifest is None:
        raise RpcError(
            PROJECT_NOT_FOUND,
            "PROJECT_NOT_FOUND",
            {"code": "E_PROJECT_NOT_FOUND", "message": "尚未打开项目"},
        )
    if not manifest.available["create"]:
        raise RpcError(
            EDIT_FAILED,
            "EDIT_FAILED",
            {
                "code": "E_NOT_AUTHORABLE",
                "stage": "create",
                "message": "该引擎没有提供 authoring.create",
            },
        )
    template_id = params.as_str("templateId", required=True) or ""
    template = next(
        (item for item in manifest.authoring.create if item.id == template_id),
        None,
    )
    if template is None:
        raise RpcError(
            EDIT_FAILED,
            "EDIT_FAILED",
            {
                "code": "E_NOT_AUTHORABLE",
                "stage": "create",
                "message": f"引擎没有提供模板：{template_id}",
            },
        )
    fields = params.as_dict("fields", default={}) or {}
    values: dict[str, str] = {}
    for key, value in fields.items():
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise RpcError(
                EDIT_FAILED,
                "EDIT_FAILED",
                {
                    "code": "E_VALIDATION",
                    "stage": "create",
                    "message": f"模板字段 {key} 必须是字符串或数字",
                },
            )
        values[key] = str(value)
    for field in template.fields:
        if field.name not in values and field.default is not None:
            values[field.name] = str(field.default)
        if field.required and not values.get(field.name):
            raise RpcError(
                EDIT_FAILED,
                "EDIT_FAILED",
                {
                    "code": "E_VALIDATION",
                    "stage": "create",
                    "message": f"缺少模板字段：{field.name}",
                },
            )
        values.setdefault(field.name, "")
    title = (values.get("title") or "").strip() or template.name
    name = (values.get("name") or "").strip() or _slug(title) or "case"
    values["name"] = name
    values["title"] = title
    target_text = params.as_str("target", default=None) or template.target
    try:
        relative = _render_target(target_text, values)
    except ValueError as exc:
        raise RpcError(
            EDIT_FAILED,
            "EDIT_FAILED",
            {
                "code": "E_VALIDATION",
                "stage": "create",
                "message": f"目标路径渲染失败：{exc}",
                "detail": target_text,
            },
        ) from exc
    root_id = params.as_str("rootId", default=None)
    candidates = [
        rule
        for rule in project.policy.project_rules()
        if rule.kind == template.root_kind
    ]
    if root_id is not None and not any(rule.id == root_id for rule in candidates):
        raise RpcError(
            EDIT_FAILED,
            "EDIT_FAILED",
            {
                "code": "E_NOT_AUTHORABLE",
                "stage": "create",
                "message": f"根 {root_id} 不是模板声明的 {template.root_kind} 根",
            },
        )
    if root_id is None:
        if len(candidates) == 1:
            root_id = candidates[0].id
        elif not candidates:
            raise RpcError(
                EDIT_FAILED,
                "EDIT_FAILED",
                {
                    "code": "E_NOT_AUTHORABLE",
                    "stage": "create",
                    "message": f"项目没有 {template.root_kind} 根，无法新建",
                },
            )
        else:
            raise RpcError(
                EDIT_FAILED,
                "EDIT_FAILED",
                {
                    "code": "E_NOT_AUTHORABLE",
                    "stage": "create",
                    "message": f"存在多个 {template.root_kind} 根，请指定 rootId",
                    "detail": [rule.id for rule in candidates],
                },
            )
    try:
        resolved = project.policy.resolve_write(root_id, relative)
    except PathError as error:
        raise RpcError(EDIT_FAILED, "EDIT_FAILED", error.as_data()) from error
    if resolved.path.exists():
        raise RpcError(
            EDIT_FAILED,
            "EDIT_FAILED",
            {
                "code": "E_CONFLICT",
                "stage": "create",
                "message": f"目标已存在：{relative}",
            },
        )
    template_path = (manifest.root / template.template).resolve()
    try:
        template_path.relative_to(manifest.root.resolve())
    except ValueError as exc:
        raise RpcError(
            EDIT_FAILED,
            "EDIT_FAILED",
            {"code": "E_OUTSIDE_ROOT", "message": "模板路径越界"},
        ) from exc
    try:
        source = template_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RpcError(
            EDIT_FAILED,
            "EDIT_FAILED",
            {
                "code": "E_NOT_FOUND",
                "stage": "create",
                "message": f"模板文件不可读：{template.template}",
                "detail": str(exc),
            },
        ) from exc
    payload_text = _render_template(source, values)
    project_path = project.policy.project_relative(resolved.root_id, resolved.relative)
    project_path = project_path.replace("\\", "/")
    if manifest.available.get("validate") and manifest.authoring.validate.level != "none":
        diagnostics = context.analyzer_v2.validate(
            [{"uri": project_path, "text": payload_text}],
            level=manifest.authoring.validate.level,
        )
        error = next(
            (
                item
                for item in diagnostics
                if isinstance(item, dict) and item.get("severity") == "error"
            ),
            None,
        )
        if error is not None:
            line = int(error.get("line") or 0)
            column = int(error.get("column") or 0)
            message = str(error.get("message") or "生成内容未通过校验")
            raise RpcError(
                EDIT_FAILED,
                "EDIT_FAILED",
                {
                    "code": "E_VALIDATION",
                    "stage": "create",
                    "message": f"生成的用例未通过校验：第 {line} 行第 {column} 列：{message}",
                    "detail": json.dumps(diagnostics, ensure_ascii=False),
                },
            )
    written = project.files.write_text(
        resolved.root_id, resolved.relative, payload_text
    )
    return {
        "schemaVersion": 2,
        "rootId": resolved.root_id,
        "path": project_path,
        "version": written["version"],
        "templateId": template.id,
    }


def _scan_placeholders(template: str):
    """Yield ``(kind, key, start, end)`` for single/double brace tokens.

    ``kind`` is ``1`` for ``{field}`` and ``2`` for ``{{field}}``. Braces that
    never close are not tokens; callers preserve them as ordinary text.
    """

    index = 0
    while index < len(template):
        if template.startswith("{{", index):
            close = template.find("}}", index + 2)
            if close != -1:
                yield 2, template[index + 2 : close], index, close + 2
                index = close + 2
                continue
        if template[index] == "{":
            close = template.find("}", index + 1)
            if close != -1:
                yield 1, template[index + 1 : close], index, close + 1
                index = close + 1
                continue
        index += 1


def _render_target(template: str, values: dict[str, str]) -> str:
    rendered: list[str] = []
    cursor = 0
    for kind, key, start, end in _scan_placeholders(template):
        rendered.append(template[cursor:start])
        if kind == 2:
            raise ValueError("目标路径不支持 {{...}} 占位符")
        if key not in values:
            raise ValueError(f"目标路径残留未知占位符 {{{key}}}")
        rendered.append(values[key])
        cursor = end
    rendered.append(template[cursor:])
    return "".join(rendered)


def _render_template(template: str, values: dict[str, str]) -> str:
    rendered: list[str] = []
    cursor = 0
    for kind, key, start, end in _scan_placeholders(template):
        if key not in values:
            continue
        rendered.append(template[cursor:start])
        if kind == 2:
            rendered.append(json.dumps(values[key], ensure_ascii=False))
        else:
            rendered.append(values[key])
        cursor = end
    rendered.append(template[cursor:])
    return "".join(rendered)


def _slug(text: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else "_" for ch in text.strip().lower())
    return "_".join(part for part in cleaned.split("_") if part)


def _validate(context: Any, params: Params) -> dict[str, Any]:
    project = context.project
    if project is None:
        raise RpcError(
            PROJECT_NOT_FOUND,
            "PROJECT_NOT_FOUND",
            {"code": "E_PROJECT_NOT_FOUND", "message": "尚未打开项目"},
        )
    workspace = context.workspace_v2
    manifest = workspace.manifest if workspace is not None else None
    if manifest is None or not manifest.available["validate"]:
        return {
            "ok": True,
            "diagnostics": [],
            "skipped": True,
            "reason": "该引擎没有 validate 能力",
        }
    root_id = params.as_str("rootId", default=None)
    path = params.as_str("path", required=True) or ""
    try:
        resolved = project.policy.resolve(root_id, path)
    except PathError as error:
        raise RpcError(EDIT_FAILED, "EDIT_FAILED", error.as_data()) from error
    text = params.as_str(
        "text", default=None, allow_empty=True, max_len=2 * 1024 * 1024
    )
    if text is None:
        payload = project.files.read_text(resolved.root_id, resolved.relative)
        text = str(payload["text"])
    level = params.as_str("level", default=None, choices=VALID_LEVELS) or (
        manifest.authoring.validate.level
    )
    if level == "none":
        return {"ok": True, "diagnostics": [], "skipped": True, "reason": "level=none"}
    uri = project.policy.project_relative(resolved.root_id, resolved.relative)
    diagnostics = context.analyzer_v2.validate([{"uri": uri, "text": text}], level=level)
    ok = not any(
        isinstance(item, dict) and item.get("severity") == "error"
        for item in diagnostics
    )
    return {
        "ok": ok,
        "level": level,
        "path": uri,
        "diagnostics": diagnostics,
    }


__all__ = ["register"]
