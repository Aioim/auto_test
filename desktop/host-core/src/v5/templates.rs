//! Built-in V5 authoring templates.
//!
//! Templates are host-owned code, not engine manifest data. The first template
//! creates a pytest test file below an existing test directory. It writes
//! through the V5 file boundary and never executes project code.

use std::collections::BTreeMap;
use std::path::Path;

use serde::{Deserialize, Serialize};

use crate::error::HostError;
use super::fileops::{self, ApplyOptions, FileChange};
use super::model::{TestScope, Workspace};
use super::state::V5State;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TemplateField {
    pub name: String,
    pub label: String,
    pub help: String,
    pub required: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CaseTemplate {
    pub id: String,
    pub name: String,
    pub description: String,
    pub runner: String,
    pub fields: Vec<TemplateField>,
    pub target_pattern: String,
    /// Shared notes about host built-in capabilities (markers, yaml_data, data
    /// roots). Reused by the frontend hints and AI context.
    #[serde(default)]
    pub capabilities: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CaseCreateOutcome {
    pub path: String,
    pub test_name: String,
    pub title: String,
    pub version: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub data_path: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub data_group: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct BuiltinCapabilities {
    pub runner: String,
    pub markers: Vec<String>,
    pub yaml_data_marker: String,
    pub yaml_data_format: String,
    pub placeholders: Vec<String>,
    pub row_options: Vec<String>,
    pub templates: Vec<String>,
    pub notes: Vec<String>,
    pub test_paths: Vec<String>,
    pub data_roots: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DataTemplate {
    pub id: String,
    pub name: String,
    pub description: String,
    pub format: String,
    pub fields: Vec<TemplateField>,
    pub target_pattern: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DataCreateOutcome {
    pub path: String,
    pub group_id: String,
    pub group: String,
    pub desc: String,
    pub version: String,
}

pub const PYTEST_CASE_TEMPLATE: &str = "pytest-case";
pub const PYTEST_YAML_CASE_TEMPLATE: &str = "pytest-yaml-case";
pub const PYTEST_DATA_TEMPLATE: &str = "pytest-data";

const PYTHON_KEYWORDS: &[&str] = &[
    "False", "None", "True", "and", "as", "assert", "async", "await", "break", "class",
    "continue", "def", "del", "elif", "else", "except", "finally", "for", "from", "global",
    "if", "import", "in", "is", "lambda", "nonlocal", "not", "or", "pass", "raise", "return",
    "try", "while", "with", "yield",
];

/// pytest-owned fixture names that cannot be used as yaml_data parameters.
const RESERVED_PARAM_NAMES: &[&str] = &[
    "request",
    "cache",
    "capsys",
    "capfd",
    "capteesys",
    "caplog",
    "monkeypatch",
    "recwarn",
    "tmp_path",
    "tmp_path_factory",
    "pytestconfig",
    "record_property",
    "record_xml_attribute",
    "record_testsuite_property",
];

fn template_field_error(message: impl Into<String>) -> HostError {
    HostError::new("E_V5_TEMPLATE_FIELD", message)
}

fn json_string(value: &str, label: &str) -> Result<String, HostError> {
    serde_json::to_string(value)
        .map_err(|error| template_field_error(format!("{label}无法写入模板：{error}")))
}

fn first_root<'a>(roots: &'a [String], missing: &str) -> Result<&'a str, HostError> {
    roots
        .iter()
        .map(|value| value.trim())
        .find(|value| !value.is_empty())
        .ok_or_else(|| HostError::new("E_V5_TEMPLATE_ROOT", missing))
}

fn parse_case_name(fields: &BTreeMap<String, String>) -> Result<(String, String), HostError> {
    let raw_name = fields.get("name").map(|value| value.trim()).unwrap_or("");
    let name = raw_name.strip_prefix("test_").unwrap_or(raw_name);
    if name.is_empty()
        || !name
            .chars()
            .all(|character| character.is_ascii_alphanumeric() || character == '_')
    {
        return Err(template_field_error(
            "用例名只允许字母、数字和下划线，且不能为空。",
        ));
    }
    Ok((name.to_string(), format!("test_{name}")))
}

fn parse_title(fields: &BTreeMap<String, String>) -> Result<String, HostError> {
    let title = fields.get("title").map(|value| value.trim()).unwrap_or("");
    if title.is_empty() {
        return Err(template_field_error("标题不能为空。"));
    }
    if title.chars().count() > 300 {
        return Err(template_field_error("标题不能超过 300 个字符。"));
    }
    Ok(title.replace(['\r', '\n'], " "))
}

fn parse_module(fields: &BTreeMap<String, String>) -> String {
    let module = fields
        .get("module")
        .map(|value| value.trim().replace('\\', "/"))
        .unwrap_or_default();
    module.trim_matches('/').to_string()
}

fn parse_data_file(
    fields: &BTreeMap<String, String>,
    default_name: &str,
) -> Result<String, HostError> {
    let raw = fields.get("file").map(|value| value.trim()).unwrap_or("");
    let mut file = if raw.is_empty() {
        format!("{default_name}.yaml")
    } else {
        if raw.starts_with('.')
            || raw.contains(['/', '\\', ':'])
            || raw.chars().any(char::is_control)
        {
            return Err(template_field_error(
                "数据文件名只允许单个文件名，不能包含路径分隔符或控制字符。",
            ));
        }
        raw.to_string()
    };
    match Path::new(&file).extension().and_then(|value| value.to_str()) {
        None => file.push_str(".yaml"),
        Some(extension)
            if extension.eq_ignore_ascii_case("yaml") || extension.eq_ignore_ascii_case("yml") => {}
        Some(_) => {
            return Err(template_field_error(
                "数据文件只支持 .yaml 或 .yml 扩展名。",
            ))
        }
    }
    if file.eq_ignore_ascii_case("group-meta.yaml") {
        return Err(template_field_error(
            "group-meta.yaml 是数据元信息文件，不能作为数据组文件名。",
        ));
    }
    Ok(file)
}

fn parse_group(
    fields: &BTreeMap<String, String>,
    default_name: &str,
) -> Result<String, HostError> {
    let raw = fields.get("group").map(|value| value.trim()).unwrap_or("");
    let group = if raw.is_empty() { default_name } else { raw };
    if group.is_empty()
        || group.contains('#')
        || group.chars().any(char::is_control)
        || group.chars().count() > 120
    {
        return Err(template_field_error(
            "组名不能为空、不能超过 120 个字符，且不能包含 # 或控制字符。",
        ));
    }
    Ok(group.to_string())
}

fn parse_columns(fields: &BTreeMap<String, String>) -> Result<Vec<String>, HostError> {
    let raw = fields.get("columns").map(String::as_str).unwrap_or("");
    let mut columns: Vec<String> = Vec::new();
    for part in raw.split(',') {
        let column = part.trim();
        if column.is_empty() {
            continue;
        }
        if columns.len() >= 100 {
            return Err(template_field_error("字段数量不能超过 100 个。"));
        }
        let mut chars = column.chars();
        let valid = chars
            .next()
            .map(|first| first.is_ascii_alphabetic() || first == '_')
            .unwrap_or(false)
            && chars.all(|character| character.is_ascii_alphanumeric() || character == '_');
        if !valid {
            return Err(template_field_error(format!(
                "字段名不是有效的 Python 标识符：{column}"
            )));
        }
        if column.starts_with('_') {
            return Err(template_field_error(format!(
                "字段名不能以下划线开头（保留给 YAML 行级元数据）：{column}"
            )));
        }
        if column == "desc" {
            return Err(template_field_error("字段名不能使用保留列 desc。"));
        }
        if PYTHON_KEYWORDS.contains(&column) {
            return Err(template_field_error(format!(
                "字段名不能使用 Python 关键字：{column}"
            )));
        }
        if RESERVED_PARAM_NAMES.contains(&column) {
            return Err(template_field_error(format!(
                "字段名不能使用 pytest 内置 fixture 名称：{column}"
            )));
        }
        if columns.iter().any(|existing| existing == column) {
            return Err(template_field_error(format!("字段名重复：{column}")));
        }
        columns.push(column.to_string());
    }
    if columns.is_empty() {
        columns.push("value".to_string());
    }
    Ok(columns)
}

fn build_yaml_group(group: &str, desc: &str, columns: &[String]) -> Result<String, HostError> {
    let group_literal = json_string(group, "组名")?;
    let desc_literal = json_string(desc, "说明")?;
    let mut source = format!("{group_literal}:\n  - desc: {desc_literal}\n");
    for column in columns {
        let literal = json_string(column, "字段名")?;
        source.push_str(&format!("    {literal}: \"\"\n"));
    }
    Ok(source)
}

fn capability_notes(scope: &TestScope) -> Vec<String> {
    let mut notes = vec![
        "yaml_data 与 pytest 标记由宿主内置 pytest 插件提供，无需在项目中复制插件或编写 conftest.py。".to_string(),
        "占位符支持 ${VAR}、${VAR:-default} 与 ENC[...]；单字段数据组传标量，多字段数据组按参数名传值。".to_string(),
        "行级保留字段：desc 转为用例标题，_skip / _xfail / _xfail_strict / _severity 转为 pytest mark。".to_string(),
    ];
    if !scope.data_roots.is_empty() {
        notes.push(format!(
            "数据根：{}；yaml_data(file=...) 相对数据根解析。",
            scope.data_roots.join(", ")
        ));
    }
    if !scope.test_paths.is_empty() {
        notes.push(format!("测试路径：{}。", scope.test_paths.join(", ")));
    }
    notes
}

/// Shared description of host built-in capabilities for AI context and UI.
pub fn builtin_capabilities(
    workspace: &Workspace,
    scope_id: &str,
) -> Result<BuiltinCapabilities, HostError> {
    let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    let templates = if scope.runner == "pytest" {
        vec![
            PYTEST_CASE_TEMPLATE.to_string(),
            PYTEST_YAML_CASE_TEMPLATE.to_string(),
        ]
    } else {
        Vec::new()
    };
    Ok(BuiltinCapabilities {
        runner: scope.runner.clone(),
        markers: vec![
            "yaml_data", "smoke", "regression", "api", "ui", "e2e", "slow",
        ]
        .into_iter()
        .map(str::to_string)
        .collect(),
        yaml_data_marker: "@pytest.mark.yaml_data(file=\"...\", group=\"...\")".into(),
        yaml_data_format:
            "YAML 顶层 mapping：组名 -> 行列表；每行是字段名到值的 mapping，可带 desc/_skip/_xfail/_xfail_strict/_severity。"
                .into(),
        placeholders: vec![
            "${VAR}".into(),
            "${VAR:-default}".into(),
            "ENC[...]".into(),
        ],
        row_options: vec![
            "desc".into(),
            "_skip".into(),
            "_xfail".into(),
            "_xfail_strict".into(),
            "_severity".into(),
        ],
        templates,
        notes: capability_notes(scope),
        test_paths: scope.test_paths.clone(),
        data_roots: scope.data_roots.clone(),
    })
}

pub fn case_templates(workspace: &Workspace, scope_id: &str) -> Result<Vec<CaseTemplate>, HostError> {
    let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    if scope.runner != "pytest" {
        return Ok(Vec::new());
    }
    let capabilities = capability_notes(scope);
    Ok(vec![
        CaseTemplate {
            id: PYTEST_CASE_TEMPLATE.into(),
            name: "pytest 用例".into(),
            description: "在测试目录下创建一个带 pytest.skip 占位的新用例文件；缺失目录会逐级创建。"
                .into(),
            runner: "pytest".into(),
            target_pattern: "test_{name}.py".into(),
            capabilities: capabilities.clone(),
            fields: vec![
                TemplateField {
                    name: "module".into(),
                    label: "模块目录".into(),
                    help: "相对第一个 testPath 的目录；不存在时逐级创建；留空表示直接放在 testPath 下。"
                        .into(),
                    required: false,
                },
                TemplateField {
                    name: "name".into(),
                    label: "用例名".into(),
                    help: "生成 test_<name>.py 和 test_<name>()；只允许字母、数字、下划线。".into(),
                    required: true,
                },
                TemplateField {
                    name: "title".into(),
                    label: "标题".into(),
                    help: "写入模块和函数说明；不能为空。".into(),
                    required: true,
                },
            ],
        },
        CaseTemplate {
            id: PYTEST_YAML_CASE_TEMPLATE.into(),
            name: "pytest YAML 数据用例".into(),
            description: "同时创建 YAML 数据组和 @pytest.mark.yaml_data 用例文件，用例参数与数据列自动对应。"
                .into(),
            runner: "pytest".into(),
            target_pattern: "test_{name}.py + {file}.yaml".into(),
            capabilities,
            fields: vec![
                TemplateField {
                    name: "module".into(),
                    label: "模块目录".into(),
                    help: "相对第一个 testPath 的目录；不存在时逐级创建；留空表示直接放在 testPath 下。"
                        .into(),
                    required: false,
                },
                TemplateField {
                    name: "name".into(),
                    label: "用例名".into(),
                    help: "生成 test_<name>.py 与 test_<name>()；只允许字母、数字、下划线。".into(),
                    required: true,
                },
                TemplateField {
                    name: "title".into(),
                    label: "标题".into(),
                    help: "写入 YAML 行的 desc 和函数说明；不能为空。".into(),
                    required: true,
                },
                TemplateField {
                    name: "file".into(),
                    label: "数据文件".into(),
                    help: "相对第一个 dataRoot 的新 YAML 文件名；留空使用 <name>.yaml；不能包含路径分隔符。"
                        .into(),
                    required: false,
                },
                TemplateField {
                    name: "group".into(),
                    label: "数据组".into(),
                    help: "YAML 顶层组名；留空使用 <name>；不能包含 # 或控制字符。".into(),
                    required: false,
                },
                TemplateField {
                    name: "columns".into(),
                    label: "字段".into(),
                    help: "逗号分隔的参数字段；生成 YAML 列和函数参数；留空默认 value。".into(),
                    required: false,
                },
            ],
        },
    ])
}

pub fn data_templates(
    workspace: &Workspace,
    scope_id: &str,
) -> Result<Vec<DataTemplate>, HostError> {
    let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    if scope.runner != "pytest" {
        return Ok(Vec::new());
    }
    Ok(vec![DataTemplate {
        id: PYTEST_DATA_TEMPLATE.into(),
        name: "pytest 数据组".into(),
        description: "在已有 dataRoot 下创建一个只含单组的 YAML 文件，首行带 desc 和空字段。".into(),
        format: "yaml".into(),
        target_pattern: "{file}#{group}".into(),
        fields: vec![
            TemplateField {
                name: "file".into(),
                label: "文件名".into(),
                help: "第一个 dataRoot 下的新 YAML 文件名；没有扩展名时补 .yaml。".into(),
                required: true,
            },
            TemplateField {
                name: "group".into(),
                label: "组名".into(),
                help: "作为 YAML 顶层 key；不能包含 # 或控制字符。".into(),
                required: true,
            },
            TemplateField {
                name: "desc".into(),
                label: "说明".into(),
                help: "写入首行 desc。".into(),
                required: true,
            },
            TemplateField {
                name: "columns".into(),
                label: "字段".into(),
                help: "逗号分隔；生成首行的空字符串字段，留空只生成 desc。".into(),
                required: false,
            },
        ],
    }])
}

pub fn create_case(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
    template_id: &str,
    fields: &BTreeMap<String, String>,
) -> Result<CaseCreateOutcome, HostError> {
    let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    if scope.runner != "pytest" {
        return Err(HostError::new(
            "E_V5_UNSUPPORTED",
            format!("首期只支持 pytest 用例模板；该作用域为 {}。", scope.runner),
        ));
    }
    if template_id != PYTEST_CASE_TEMPLATE && template_id != PYTEST_YAML_CASE_TEMPLATE {
        return Err(HostError::new(
            "E_V5_TEMPLATE_NOT_FOUND",
            format!("未知用例模板：{template_id}"),
        ));
    }
    let base = first_root(
        &scope.test_paths,
        "该作用域没有 testPath，无法确定新用例文件位置。",
    )?;
    let (name, test_name) = parse_case_name(fields)?;
    let title = parse_title(fields)?;
    let title_literal = json_string(&title, "标题")?;
    let module = parse_module(fields);
    let file_name = format!("test_{name}.py");
    let test_relative = if module.is_empty() {
        format!("{base}/{file_name}")
    } else {
        format!("{base}/{module}/{file_name}")
    };

    if template_id == PYTEST_CASE_TEMPLATE {
        let source = format!(
            "{title_literal}\n\nfrom __future__ import annotations\n\nimport pytest\n\n\ndef {test_name}() -> None:\n    {title_literal}\n    pytest.skip(\"TODO: implement test\")\n"
        );
        let created = fileops::create_file(state, workspace, scope_id, &test_relative, &source)?;
        return Ok(CaseCreateOutcome {
            path: created.path,
            test_name,
            title,
            version: created.version,
            data_path: None,
            data_group: None,
        });
    }

    let data_base = first_root(
        &scope.data_roots,
        "该作用域没有 dataRoot，无法确定新数据文件位置。",
    )?;
    let data_file = parse_data_file(fields, &name)?;
    let group = parse_group(fields, &name)?;
    let columns = parse_columns(fields)?;
    let data_relative = format!("{}/{}", data_base.trim_end_matches('/'), data_file);
    let yaml_source = build_yaml_group(&group, &title, &columns)?;
    let file_literal = json_string(&data_file, "数据文件名")?;
    let group_literal = json_string(&group, "组名")?;
    let params = columns.join(", ");
    let source = format!(
        "{title_literal}\n\nfrom __future__ import annotations\n\nimport pytest\n\n\n@pytest.mark.yaml_data(file={file_literal}, group={group_literal})\ndef {test_name}({params}) -> None:\n    {title_literal}\n    pytest.skip(\"TODO: implement test\")\n"
    );
    let changes = vec![
        FileChange {
            path: data_relative.clone(),
            action: Some("create".into()),
            content: yaml_source,
            expected_version: None,
        },
        FileChange {
            path: test_relative.clone(),
            action: Some("create".into()),
            content: source,
            expected_version: None,
        },
    ];
    let outcome = fileops::apply_changes(
        state,
        workspace,
        scope_id,
        &changes,
        &ApplyOptions::default(),
    )?;
    let test_suffix = format!("/{file_name}");
    let data_suffix = format!("/{data_file}");
    let test_applied = outcome
        .applied
        .iter()
        .find(|item| item.path == test_relative || item.path.ends_with(&test_suffix))
        .or_else(|| outcome.applied.iter().find(|item| item.path.ends_with(".py")));
    let data_applied = outcome
        .applied
        .iter()
        .find(|item| item.path == data_relative || item.path.ends_with(&data_suffix));
    Ok(CaseCreateOutcome {
        path: test_applied
            .map(|item| item.path.clone())
            .unwrap_or(test_relative),
        test_name,
        title,
        version: test_applied
            .map(|item| item.version.clone())
            .unwrap_or_default(),
        data_path: Some(
            data_applied
                .map(|item| item.path.clone())
                .unwrap_or(data_relative),
        ),
        data_group: Some(group),
    })
}

pub fn create_data_group(
    state: &V5State,
    workspace: &Workspace,
    scope_id: &str,
    template_id: &str,
    fields: &BTreeMap<String, String>,
) -> Result<DataCreateOutcome, HostError> {
    let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
        HostError::new(
            "E_V5_SCOPE_NOT_FOUND",
            format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
        )
    })?;
    if scope.runner != "pytest" {
        return Err(HostError::new(
            "E_V5_UNSUPPORTED",
            format!("首期只支持 pytest 数据模板；该作用域为 {}。", scope.runner),
        ));
    }
    if template_id != PYTEST_DATA_TEMPLATE {
        return Err(HostError::new(
            "E_V5_TEMPLATE_NOT_FOUND",
            format!("未知数据模板：{template_id}"),
        ));
    }
    let base = scope
        .data_roots
        .iter()
        .map(|value| value.trim())
        .find(|value| !value.is_empty())
        .ok_or_else(|| {
            HostError::new(
                "E_V5_TEMPLATE_ROOT",
                "该作用域没有 dataRoot，无法确定新数据文件位置。",
            )
        })?;
    let raw_file = fields.get("file").map(|value| value.trim()).unwrap_or("");
    if raw_file.is_empty()
        || raw_file.starts_with('.')
        || raw_file.contains(['/', '\\', ':'])
        || raw_file.chars().any(char::is_control)
    {
        return Err(HostError::new(
            "E_V5_TEMPLATE_FIELD",
            "文件名只允许单个文件名，不能包含路径分隔符或控制字符。",
        ));
    }
    let mut file = raw_file.to_string();
    match Path::new(&file).extension().and_then(|value| value.to_str()) {
        None => file.push_str(".yaml"),
        Some(extension) if extension.eq_ignore_ascii_case("yaml") || extension.eq_ignore_ascii_case("yml") => {}
        Some(_) => {
            return Err(HostError::new(
                "E_V5_TEMPLATE_FIELD",
                "数据文件只支持 .yaml 或 .yml 扩展名。",
            ))
        }
    }
    if file.eq_ignore_ascii_case("group-meta.yaml") {
        return Err(HostError::new(
            "E_V5_TEMPLATE_FIELD",
            "group-meta.yaml 是数据元信息文件，不能作为数据组模板文件名。",
        ));
    }
    let group = fields.get("group").map(|value| value.trim()).unwrap_or("");
    if group.is_empty()
        || group.contains('#')
        || group.chars().any(char::is_control)
        || group.chars().count() > 120
    {
        return Err(HostError::new(
            "E_V5_TEMPLATE_FIELD",
            "组名不能为空、不能超过 120 个字符，且不能包含 # 或控制字符。",
        ));
    }
    let desc = fields
        .get("desc")
        .map(|value| value.trim())
        .unwrap_or("")
        .replace(['\r', '\n'], " ");
    if desc.is_empty() || desc.chars().count() > 300 {
        return Err(HostError::new(
            "E_V5_TEMPLATE_FIELD",
            "说明不能为空且不能超过 300 个字符。",
        ));
    }
    let mut columns = Vec::new();
    for part in fields
        .get("columns")
        .map(String::as_str)
        .unwrap_or("")
        .split(',')
    {
        let column = part.trim();
        if column.is_empty() {
            continue;
        }
        if columns.len() >= 100 {
            return Err(HostError::new(
                "E_V5_TEMPLATE_FIELD",
                "字段数量不能超过 100 个。",
            ));
        }
        let mut chars = column.chars();
        let valid = chars
            .next()
            .map(|first| first.is_ascii_alphabetic() || first == '_')
            .unwrap_or(false)
            && chars.all(|character| character.is_ascii_alphanumeric() || character == '_');
        if !valid {
            return Err(HostError::new(
                "E_V5_TEMPLATE_FIELD",
                format!("字段名不是有效的 Python 标识符：{column}"),
            ));
        }
        if column == "desc" {
            return Err(HostError::new(
                "E_V5_TEMPLATE_FIELD",
                "字段名不能使用保留列 desc。",
            ));
        }
        if columns.contains(&column.to_string()) {
            return Err(HostError::new(
                "E_V5_TEMPLATE_FIELD",
                format!("字段名重复：{column}"),
            ));
        }
        columns.push(column.to_string());
    }
    let group_literal = serde_json::to_string(group).map_err(|error| {
        HostError::new(
            "E_V5_TEMPLATE_FIELD",
            format!("组名无法写入模板：{error}"),
        )
    })?;
    let desc_literal = serde_json::to_string(&desc).map_err(|error| {
        HostError::new(
            "E_V5_TEMPLATE_FIELD",
            format!("说明无法写入模板：{error}"),
        )
    })?;
    let mut source = format!("{group_literal}:\n  - desc: {desc_literal}\n");
    for column in &columns {
        let literal = serde_json::to_string(column).map_err(|error| {
            HostError::new(
                "E_V5_TEMPLATE_FIELD",
                format!("字段名无法写入模板：{error}"),
            )
        })?;
        source.push_str(&format!("    {literal}: \"\"\n"));
    }
    let relative = format!("{}/{}", base.trim_end_matches('/'), file);
    let created = fileops::create_file(state, workspace, scope_id, &relative, &source)?;
    Ok(DataCreateOutcome {
        path: created.path,
        group_id: format!("{file}#{group}"),
        group: group.to_string(),
        desc,
        version: created.version,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v5::model::{
        Component, GitKind, ItemStatus, Role, TestScope, Workspace, SCANNER_VERSION,
    };
    use std::fs;
    use std::path::{Path, PathBuf};
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "autotest-v5-template-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        fs::create_dir_all(&path).expect("temp");
        path
    }

    fn fixture(root: &Path) -> Workspace {
        let root_display = root.to_string_lossy().replace('\\', "/");
        Workspace {
            schema_version: 1,
            id: "ws-test".into(),
            name: "test".into(),
            root: root_display.clone(),
            scan_root: root_display,
            git_root: None,
            git_kind: GitKind::None,
            added_at: "a".into(),
            scanned_at: "b".into(),
            scanner_version: SCANNER_VERSION.into(),
            status: ItemStatus::Present,
            stale: false,
            env_root: ".".into(),
            components: vec![Component {
                id: "cmp-test".into(),
                name: "project".into(),
                path: ".".into(),
                role: Role::Business,
                sides: Vec::new(),
                languages: vec!["Python".into()],
                stacks: vec!["pytest".into()],
                manifests: Vec::new(),
                vcs: Default::default(),
                test_scopes: vec![TestScope {
                    id: "scope-test".into(),
                    component_id: "cmp-test".into(),
                    status: ItemStatus::Present,
                    name: "pytest".into(),
                    runner: "pytest".into(),
                    root: ".".into(),
                    config_path: Some("pytest.ini".into()),
                    config_kind: Some("ini".into()),
                    config_files: vec!["pytest.ini".into()],
                    test_paths: vec!["tests".into()],
                    test_file_count: 1,
                    supported: true,
                    unsupported_reason: None,
                    data_roots: vec!["data".into()],
                    code_roots: vec!["src".into()],
                    external_paths: Vec::new(),
                    variants: Vec::new(),
                    command: None,
                    allow_code_edits: false,
                    override_source: false,
                }],
                confidence: 1.0,
                evidence: Vec::new(),
                status: ItemStatus::Present,
                override_source: false,
                package_name: None,
                version: None,
            }],
            warnings: Vec::new(),
            stats: Default::default(),
        }
    }

    #[test]
    fn builtin_template_creates_an_escaped_pytest_case_in_an_existing_directory() {
        let root = temp_dir("project");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        state.ensure().expect("state");
        fs::create_dir_all(root.join("tests/smoke")).expect("tests dir");
        let workspace = fixture(&root);
        let templates = case_templates(&workspace, "scope-test").expect("templates");
        assert_eq!(templates.len(), 2);
        assert_eq!(templates[0].id, PYTEST_CASE_TEMPLATE);
        assert_eq!(templates[1].id, PYTEST_YAML_CASE_TEMPLATE);
        assert!(!templates[0].capabilities.is_empty());

        let mut fields = BTreeMap::new();
        fields.insert("module".into(), "smoke".into());
        fields.insert("name".into(), "test_login".into());
        fields.insert("title".into(), "登录 \"成功\"".into());
        let created =
            create_case(&state, &workspace, "scope-test", PYTEST_CASE_TEMPLATE, &fields)
                .expect("create case");
        assert_eq!(created.path, "tests/smoke/test_login.py");
        assert_eq!(created.test_name, "test_login");
        assert!(created.data_path.is_none());
        let text = fs::read_to_string(root.join("tests/smoke/test_login.py")).expect("text");
        assert!(text.contains("def test_login() -> None:"), "{text}");
        assert!(text.contains("pytest.skip(\"TODO: implement test\")"), "{text}");
        assert!(text.contains("登录 \\\"成功\\\"") || text.contains("登录 \"成功\""), "{text}");

        let mut invalid = fields.clone();
        invalid.insert("name".into(), "bad name".into());
        let bad_name =
            create_case(&state, &workspace, "scope-test", PYTEST_CASE_TEMPLATE, &invalid)
                .expect_err("invalid name");
        assert_eq!(bad_name.code, "E_V5_TEMPLATE_FIELD");

        let mut nested = fields.clone();
        nested.insert("module".into(), "nested/deep".into());
        let created_nested =
            create_case(&state, &workspace, "scope-test", PYTEST_CASE_TEMPLATE, &nested)
                .expect("nested dirs are created");
        assert_eq!(created_nested.path, "tests/nested/deep/test_login.py");
        assert!(root.join("tests/nested/deep/test_login.py").is_file());

        fs::write(root.join("tests/blocker"), "not a directory").expect("blocker");
        let mut blocked = fields.clone();
        blocked.insert("module".into(), "blocker/sub".into());
        let missing_parent =
            create_case(&state, &workspace, "scope-test", PYTEST_CASE_TEMPLATE, &blocked)
                .expect_err("parent is a file");
        assert_eq!(missing_parent.code, "E_V5_FILE_PARENT_MISSING");

        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn builtin_yaml_template_creates_data_group_and_marked_case() {
        let root = temp_dir("yaml-project");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        state.ensure().expect("state");
        fs::create_dir_all(root.join("tests")).expect("tests dir");
        let workspace = fixture(&root);

        let mut fields = BTreeMap::new();
        fields.insert("module".into(), "smoke".into());
        fields.insert("name".into(), "login_flow".into());
        fields.insert("title".into(), "登录 流程".into());
        fields.insert("file".into(), "login".into());
        fields.insert("group".into(), "login_ok".into());
        fields.insert("columns".into(), "user, password".into());
        let created = create_case(
            &state,
            &workspace,
            "scope-test",
            PYTEST_YAML_CASE_TEMPLATE,
            &fields,
        )
        .expect("create yaml case");
        assert_eq!(created.path, "tests/smoke/test_login_flow.py");
        assert_eq!(created.test_name, "test_login_flow");
        assert_eq!(created.data_path.as_deref(), Some("data/login.yaml"));
        assert_eq!(created.data_group.as_deref(), Some("login_ok"));
        let yaml = fs::read_to_string(root.join("data/login.yaml")).expect("yaml");
        assert!(yaml.contains("\"login_ok\":"), "{yaml}");
        assert!(yaml.contains("- desc: \"登录 流程\""), "{yaml}");
        assert!(yaml.contains("\"user\": \"\""), "{yaml}");
        assert!(yaml.contains("\"password\": \"\""), "{yaml}");
        let python =
            fs::read_to_string(root.join("tests/smoke/test_login_flow.py")).expect("python");
        assert!(
            python.contains(
                "@pytest.mark.yaml_data(file=\"login.yaml\", group=\"login_ok\")"
            ),
            "{python}"
        );
        assert!(
            python.contains("def test_login_flow(user, password) -> None:"),
            "{python}"
        );
        assert!(python.contains("pytest.skip(\"TODO: implement test\")"), "{python}");

        // Defaults: <name>.yaml, group <name>, single `value` column.
        let mut defaults = BTreeMap::new();
        defaults.insert("name".into(), "simple".into());
        defaults.insert("title".into(), "简单用例".into());
        let simple = create_case(
            &state,
            &workspace,
            "scope-test",
            PYTEST_YAML_CASE_TEMPLATE,
            &defaults,
        )
        .expect("defaults");
        assert_eq!(simple.path, "tests/test_simple.py");
        assert_eq!(simple.data_path.as_deref(), Some("data/simple.yaml"));
        assert_eq!(simple.data_group.as_deref(), Some("simple"));
        let simple_yaml = fs::read_to_string(root.join("data/simple.yaml")).expect("yaml");
        assert!(simple_yaml.contains("\"value\": \"\""), "{simple_yaml}");
        let simple_python =
            fs::read_to_string(root.join("tests/test_simple.py")).expect("python");
        assert!(
            simple_python.contains("def test_simple(value) -> None:"),
            "{simple_python}"
        );

        for (key, value) in [
            ("columns", "class"),
            ("columns", "_skip"),
            ("columns", "desc"),
            ("columns", "request"),
            ("columns", "a, a"),
            ("file", "sub/orders.yaml"),
            ("group", "bad#group"),
        ] {
            let mut bad = fields.clone();
            bad.insert(key.into(), value.into());
            let error = create_case(
                &state,
                &workspace,
                "scope-test",
                PYTEST_YAML_CASE_TEMPLATE,
                &bad,
            )
            .expect_err("invalid field");
            assert_eq!(error.code, "E_V5_TEMPLATE_FIELD", "{key}={value}");
        }

        // Existing data file: the whole batch is rejected and no test file appears.
        let mut conflict = defaults.clone();
        conflict.insert("name".into(), "simple_again".into());
        conflict.insert("file".into(), "simple.yaml".into());
        let error = create_case(
            &state,
            &workspace,
            "scope-test",
            PYTEST_YAML_CASE_TEMPLATE,
            &conflict,
        )
        .expect_err("data file exists");
        assert_eq!(error.code, "E_V5_FILE_EXISTS");
        assert!(!root.join("tests/test_simple_again.py").exists());

        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn builtin_capabilities_describes_yaml_data_support() {
        let root = temp_dir("capabilities");
        let workspace = fixture(&root);
        let capabilities = builtin_capabilities(&workspace, "scope-test").expect("capabilities");
        assert_eq!(capabilities.runner, "pytest");
        assert!(capabilities.markers.iter().any(|item| item == "yaml_data"));
        assert!(capabilities.templates.iter().any(|item| item == PYTEST_YAML_CASE_TEMPLATE));
        assert!(capabilities.row_options.iter().any(|item| item == "_skip"));
        assert!(capabilities.placeholders.iter().any(|item| item == "${VAR}"));
        assert!(capabilities.notes.iter().any(|item| item.contains("data")));
        assert_eq!(capabilities.test_paths, vec!["tests".to_string()]);
        assert_eq!(capabilities.data_roots, vec!["data".to_string()]);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn builtin_data_template_creates_a_quoted_single_group_yaml_file() {
        let root = temp_dir("data-project");
        let state_root = temp_dir("state");
        let state = V5State::new(&state_root);
        state.ensure().expect("state");
        fs::create_dir_all(root.join("data")).expect("data dir");
        let workspace = fixture(&root);
        let templates = data_templates(&workspace, "scope-test").expect("templates");
        assert_eq!(templates.len(), 1);
        assert_eq!(templates[0].id, PYTEST_DATA_TEMPLATE);

        let mut fields = BTreeMap::new();
        fields.insert("file".into(), "orders".into());
        fields.insert("group".into(), "checkout".into());
        fields.insert("desc".into(), "结算流程".into());
        fields.insert("columns".into(), "user, amount".into());
        let created =
            create_data_group(&state, &workspace, "scope-test", PYTEST_DATA_TEMPLATE, &fields)
                .expect("create data");
        assert_eq!(created.path, "data/orders.yaml");
        assert_eq!(created.group_id, "orders.yaml#checkout");
        let text = fs::read_to_string(root.join("data/orders.yaml")).expect("text");
        assert!(text.contains("\"checkout\":"), "{text}");
        assert!(text.contains("- desc: \"结算流程\""), "{text}");
        assert!(text.contains("\"user\": \"\""), "{text}");
        assert!(text.contains("\"amount\": \"\""), "{text}");

        let mut invalid_file = fields.clone();
        invalid_file.insert("file".into(), "sub/orders".into());
        let path_error =
            create_data_group(&state, &workspace, "scope-test", PYTEST_DATA_TEMPLATE, &invalid_file)
                .expect_err("path");
        assert_eq!(path_error.code, "E_V5_TEMPLATE_FIELD");
        let mut invalid_column = fields.clone();
        invalid_column.insert("columns".into(), "bad name".into());
        let column_error = create_data_group(
            &state,
            &workspace,
            "scope-test",
            PYTEST_DATA_TEMPLATE,
            &invalid_column,
        )
        .expect_err("column");
        assert_eq!(column_error.code, "E_V5_TEMPLATE_FIELD");
        let mut reserved = fields.clone();
        reserved.insert("file".into(), "group-meta.yaml".into());
        let reserved_error =
            create_data_group(&state, &workspace, "scope-test", PYTEST_DATA_TEMPLATE, &reserved)
                .expect_err("reserved");
        assert_eq!(reserved_error.code, "E_V5_TEMPLATE_FIELD");

        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }
}
