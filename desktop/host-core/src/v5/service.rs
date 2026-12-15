//! Workspace lifecycle on top of the V5 scan and state layers.
//!
//! This is the shared implementation behind desktop commands and any future
//! CLI. It never touches the old project/engine state.

use std::fs;
use std::path::{Path, PathBuf};
use std::time::Duration;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::error::HostError;
use crate::time::now_iso8601;
use super::model::{
    ItemStatus, Role, Side, Workspace, WorkspaceSummary, WorkspacesIndex, SCANNER_VERSION,
    SCHEMA_VERSION,
};
use super::overrides::ProjectOverrides;
use super::scan::{scan_workspace, ScanOptions, ScanOutcome};
use super::state::{V5State, OVERRIDE_ERROR};
use super::resolve::{self, ResolvedExecution, RESOLVED_SCHEMA_VERSION};
use super::run::{self, RunAttachmentContent, RunRecord, RunRequest, RunSummary};
use super::runtime::{self, BootstrapProgress, RuntimeBootstrapOptions, RuntimeReport};
use super::scan_control::ScanControl;
use super::semantic::{self, SemanticSummary};
use super::validate::{self, FileValidation};
use super::templates::{
    self, BuiltinCapabilities, CaseCreateOutcome, CaseTemplate, DataCreateOutcome, DataTemplate,
};
use super::scaffold::{self, ProjectInitRequest};
use super::fileops::{
    self, ApplyOptions, ApplyOutcome, FileChange, SnapshotEntry, SourceFile,
};
use super::drafts::{self, DraftRecord};
use super::gitops;

pub const ROOT_ERROR: &str = "E_V5_ROOT";
pub const NOT_FOUND: &str = "E_V5_WORKSPACE_NOT_FOUND";
pub const OVERLAP: &str = "E_V5_WORKSPACE_OVERLAP";
pub const NO_WORKSPACE: &str = "E_V5_NO_WORKSPACE";

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct NestedLocation {
    pub workspace_id: String,
    /// Path of the nested directory relative to that workspace.
    pub path: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AddOutcome {
    pub workspace: Workspace,
    pub created: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub nested: Option<NestedLocation>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct WorkspaceList {
    pub current: Option<String>,
    pub workspaces: Vec<WorkspaceSummary>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RemoveOutcome {
    pub removed: bool,
    #[serde(default)]
    pub workspace_id: String,
    pub current: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RelocateOutcome {
    pub workspace: Workspace,
    pub current: Option<String>,
}

#[derive(Debug, Clone)]
pub struct WorkspaceService {
    state: V5State,
    options: ScanOptions,
}

impl WorkspaceService {
    pub fn new(state: V5State) -> Self {
        Self {
            state,
            options: ScanOptions::default(),
        }
    }

    pub fn from_env() -> Self {
        Self::new(V5State::new(V5State::default_dir()))
    }

    pub fn with_options(mut self, options: ScanOptions) -> Self {
        self.options = options;
        self
    }

    pub fn state(&self) -> &V5State {
        &self.state
    }

    pub fn list(&self) -> Result<WorkspaceList, HostError> {
        let index = self.state.load_index()?;
        Ok(WorkspaceList {
            current: index.current,
            workspaces: index.workspaces,
        })
    }

    /// Return the selected workspace model. `id` selects a specific workspace;
    /// otherwise the current workspace is used.
    pub fn get(&self, id: Option<&str>) -> Result<Option<Workspace>, HostError> {
        let index = self.state.load_index()?;
        let target = match id {
            Some(id) if !id.trim().is_empty() => Some(id.to_string()),
            _ => index.current.clone(),
        };
        let Some(target) = target else {
            return Ok(None);
        };
        if !index
            .workspaces
            .iter()
            .any(|workspace| workspace.id == target)
        {
            return Err(HostError::new(
                NOT_FOUND,
                format!("工作区 {target} 不在工作区列表中，请重新添加该目录。"),
            ));
        }
        Ok(Some(self.state.load_model(&target)?))
    }

    pub fn add(&self, root: &Path) -> Result<AddOutcome, HostError> {
        let target = canonical_dir(root)?;
        let _lock = self.state.lock("workspaces", Duration::from_secs(60))?;
        self.state.ensure()?;
        let mut index = self.state.load_index()?;

        let mut overlap: Vec<(String, PathBuf)> = Vec::new();
        for summary in &index.workspaces {
            let existing = PathBuf::from(&summary.root);
            if same_path(&existing, &target) {
                let workspace = self.state.load_model(&summary.id)?;
                index.current = Some(workspace.id.clone());
                self.state.save_index(&index)?;
                return Ok(AddOutcome {
                    workspace,
                    created: false,
                    nested: None,
                });
            }
            if is_ancestor(&existing, &target) {
                // A nested add is normalised to the existing workspace.
                let workspace = self.state.load_model(&summary.id)?;
                index.current = Some(workspace.id.clone());
                self.state.save_index(&index)?;
                return Ok(AddOutcome {
                    workspace,
                    created: false,
                    nested: Some(NestedLocation {
                        workspace_id: summary.id.clone(),
                        path: relative_display(&existing, &target),
                    }),
                });
            }
            if is_ancestor(&target, &existing) {
                overlap.push((summary.id.clone(), existing));
            }
        }
        if !overlap.is_empty() {
            let paths = overlap
                .iter()
                .map(|(_, path)| display_path(path))
                .collect::<Vec<_>>()
                .join("、");
            return Err(HostError::new(
                OVERLAP,
                format!(
                    "新工作区包含已有工作区（{paths}）。工作区根不能重叠；请移除子工作区或选择更具体的目录。"
                ),
            ));
        }

        let workspace_id = self.state.new_workspace_id(&target);
        let name = workspace_name(&target);
        let outcome = scan_workspace(
            &workspace_id,
            &target,
            &name,
            None,
            &self.options,
        )?;
        let workspace = workspace_from_scan(&workspace_id, &name, now_iso8601(), outcome);
        self.state.save_model(&workspace)?;
        upsert_summary(&mut index, workspace.summary());
        index.current = Some(workspace.id.clone());
        self.state.save_index(&index)?;
        Ok(AddOutcome {
            workspace,
            created: true,
            nested: None,
        })
    }

    /// Create a minimal pytest project in an empty/new directory and add it as
    /// the current workspace. The directory is scaffolded first and scanned by
    /// the normal `add` path.
    pub fn create_project(
        &self,
        request: ProjectInitRequest,
    ) -> Result<AddOutcome, HostError> {
        let outcome = scaffold::init_project(&request)?;
        self.add(Path::new(&outcome.root))
    }

    pub fn select(&self, id: &str) -> Result<WorkspaceList, HostError> {
        let _lock = self.state.lock("workspaces", Duration::from_secs(10))?;
        let mut index = self.state.load_index()?;
        if !index.workspaces.iter().any(|workspace| workspace.id == id) {
            return Err(HostError::new(
                NOT_FOUND,
                format!("工作区 {id} 不存在，请重新添加该目录。"),
            ));
        }
        // Fail early when the model file is missing or corrupt.
        self.state.load_model(id)?;
        index.current = Some(id.to_string());
        self.state.save_index(&index)?;
        Ok(WorkspaceList {
            current: index.current,
            workspaces: index.workspaces,
        })
    }

    pub fn rescan(&self, id: &str) -> Result<Workspace, HostError> {
        let _lock = self.state.lock("workspaces", Duration::from_secs(60))?;
        let mut index = self.state.load_index()?;
        let summary = index
            .workspaces
            .iter()
            .find(|workspace| workspace.id == id)
            .cloned()
            .ok_or_else(|| {
                HostError::new(
                    NOT_FOUND,
                    format!("工作区 {id} 不存在，请重新添加该目录。"),
                )
            })?;
        let mut previous = self.state.load_model(id)?;

        if !Path::new(&summary.root).is_dir() {
            mark_workspace_missing(&mut previous);
            self.state.save_model(&previous)?;
            upsert_summary(&mut index, previous.summary());
            self.state.save_index(&index)?;
            return Ok(previous);
        }

        let target = canonical_dir(Path::new(&summary.root))?;
        let name = workspace_name(&target);
        let outcome = scan_workspace(
            id,
            &target,
            &name,
            Some(&previous),
            &self.options,
        )?;
        let mut workspace = workspace_from_scan(
            id,
            &name,
            previous.added_at.clone(),
            outcome,
        );
        workspace.name = name;
        self.state.save_model(&workspace)?;
        upsert_summary(&mut index, workspace.summary());
        if index.current.is_none() {
            index.current = Some(workspace.id.clone());
        }
        self.state.save_index(&index)?;
        Ok(workspace)
    }

    pub fn remove(&self, id: &str) -> Result<RemoveOutcome, HostError> {
        let _lock = self.state.lock("workspaces", Duration::from_secs(10))?;
        let mut index = self.state.load_index()?;
        let before = index.workspaces.len();
        index.workspaces.retain(|workspace| workspace.id != id);
        let removed = index.workspaces.len() != before;
        if !removed {
            return Err(HostError::new(
                NOT_FOUND,
                format!("工作区 {id} 不存在。"),
            ));
        }
        if index.current.as_deref() == Some(id) {
            index.current = index
                .workspaces
                .first()
                .map(|workspace| workspace.id.clone());
        }
        // Removing a workspace removes only application state (history,
        // snapshots, caches). Project files are never touched.
        self.state.delete_workspace_state(id)?;
        self.state.save_index(&index)?;
        Ok(RemoveOutcome {
            removed,
            workspace_id: id.to_string(),
            current: index.current,
        })
    }

    pub fn relocate(&self, id: &str, new_root: &Path) -> Result<RelocateOutcome, HostError> {
        let target = canonical_dir(new_root)?;
        let _lock = self.state.lock("workspaces", Duration::from_secs(60))?;
        let mut index = self.state.load_index()?;
        let previous_index = index
            .workspaces
            .iter()
            .find(|workspace| workspace.id == id)
            .cloned()
            .ok_or_else(|| {
                HostError::new(NOT_FOUND, format!("工作区 {id} 不存在。"))
            })?;
        let previous = self.state.load_model(id)?;

        for summary in &index.workspaces {
            if summary.id == id {
                continue;
            }
            let existing = PathBuf::from(&summary.root);
            if same_path(&existing, &target)
                || is_ancestor(&existing, &target)
                || is_ancestor(&target, &existing)
            {
                return Err(HostError::new(
                    OVERLAP,
                    format!(
                        "目标目录 {} 与已有工作区 {} 重叠。",
                        display_path(&target),
                        display_path(&existing)
                    ),
                ));
            }
        }

        let name = workspace_name(&target);
        // Relocation re-derives components. Stable IDs for relative paths match
        // automatically because they derive from workspace ID + relative path.
        let outcome = scan_workspace(id, &target, &name, None, &self.options)?;
        let mut workspace =
            workspace_from_scan(id, &name, previous.added_at.clone(), outcome);
        workspace.name = name;
        self.state.save_model(&workspace)?;
        // Path/runtime caches are invalid after relocation; history and drafts
        // stay in the workspace state directory.
        let scopes = self.state.workspace_dir(id).join("scopes");
        if scopes.exists() {
            fs::remove_dir_all(&scopes).map_err(|error| {
                HostError::new(
                    super::state::STATE_SCHEMA_ERROR,
                    format!("无法清理重定位后的作用域缓存：{error}"),
                )
            })?;
        }
        let runtime = self.state.runtime_path(id);
        if runtime.exists() {
            let _ = fs::remove_file(runtime);
        }
        upsert_summary(&mut index, workspace.summary());
        self.state.save_index(&index)?;
        let _ = previous_index;
        Ok(RelocateOutcome {
            workspace,
            current: index.current,
        })
    }

    /// Explicitly correct one component's labels in the user-authored
    /// `autotest.toml`. This is the only host operation that writes a project
    /// file, and it only happens when the user invokes it.
    pub fn set_component_override(
        &self,
        id: &str,
        component_path: &str,
        role: Option<Role>,
        sides: Option<Vec<Side>>,
        remove: bool,
    ) -> Result<Workspace, HostError> {
        if !remove && role.is_none() && sides.is_none() {
            return Err(HostError::new(
                "E_INVALID_PARAMS",
                "至少需要指定 role 或 sides，或显式移除覆盖。",
            ));
        }
        {
            let _lock = self.state.lock("workspaces", Duration::from_secs(30))?;
            let model = self.state.load_model(id)?;
            if !remove
                && !model
                    .components
                    .iter()
                    .any(|component| component.path == component_path)
            {
                return Err(HostError::new(
                    NOT_FOUND,
                    format!("组件 {component_path} 不在当前工作区模型中。"),
                ));
            }
            let root = PathBuf::from(&model.root);
            let file = ProjectOverrides::path(&root);
            let existing = if file.exists() {
                fs::read_to_string(&file).map_err(|error| {
                    HostError::new(
                        OVERRIDE_ERROR,
                        format!("无法读取 {}：{error}", file.display()),
                    )
                })?
            } else {
                String::new()
            };
            // Parsing first gives a structured error instead of writing a file
            // that a later scan would reject.
            if file.exists() {
                ProjectOverrides::parse_text(&existing, &file)?;
            }
            let mut document: toml_edit::Document = if existing.is_empty() {
                let mut document = toml_edit::Document::new();
                document["schemaVersion"] = toml_edit::value(1);
                document
            } else {
                existing.parse::<toml_edit::Document>().map_err(|error| {
                    HostError::new(
                        OVERRIDE_ERROR,
                        format!("{} 解析失败：{error}", file.display()),
                    )
                })?
            };
            if !document.as_table().contains_key("schemaVersion") {
                document["schemaVersion"] = toml_edit::value(1);
            }
            let known = document
                .as_table()
                .get("components")
                .map(toml_edit::Item::is_array_of_tables)
                .unwrap_or(false);
            if document.as_table().contains_key("components") && !known {
                return Err(HostError::new(
                    OVERRIDE_ERROR,
                    "autotest.toml 的 components 必须是 [[components]] 数组表。",
                ));
            }
            if !document.as_table().contains_key("components") {
                document["components"] = toml_edit::Item::ArrayOfTables(
                    toml_edit::ArrayOfTables::new(),
                );
            }
            let mut found = false;
            let mut remove_entry = false;
            {
                let components = document["components"]
                    .as_array_of_tables_mut()
                    .ok_or_else(|| {
                        HostError::new(
                            OVERRIDE_ERROR,
                            "autotest.toml 的 components 必须是 [[components]] 数组表。",
                        )
                    })?;
                for table in components.iter_mut() {
                    if table.get("path").and_then(toml_edit::Item::as_str)
                        != Some(component_path)
                    {
                        continue;
                    }
                    found = true;
                    if remove {
                        table.remove("role");
                        table.remove("sides");
                        remove_entry = !table.contains_key("role")
                            && !table.contains_key("sides");
                    } else {
                        if let Some(role) = role {
                            table["role"] = toml_edit::value(role.as_str());
                        }
                        if let Some(sides) = &sides {
                            let mut array = toml_edit::Array::new();
                            for side in sides {
                                array.push(side.as_str());
                            }
                            table["sides"] = toml_edit::value(array);
                        }
                    }
                    break;
                }
                if !found && !remove {
                    let mut table = toml_edit::Table::new();
                    table["path"] = toml_edit::value(component_path);
                    if let Some(role) = role {
                        table["role"] = toml_edit::value(role.as_str());
                    }
                    if let Some(sides) = &sides {
                        let mut array = toml_edit::Array::new();
                        for side in sides {
                            array.push(side.as_str());
                        }
                        table["sides"] = toml_edit::value(array);
                    }
                    components.push(table);
                }
            }
            if remove && !found {
                return Err(HostError::new(
                    OVERRIDE_ERROR,
                    format!("autotest.toml 中没有组件 {component_path} 的覆盖项。"),
                ));
            }
            if remove_entry {
                let components = document["components"]
                    .as_array_of_tables_mut()
                    .ok_or_else(|| {
                        HostError::new(
                            OVERRIDE_ERROR,
                            "autotest.toml 的 components 必须是 [[components]] 数组表。",
                        )
                    })?;
                components.retain(|table| {
                    table.get("path").and_then(toml_edit::Item::as_str)
                        != Some(component_path)
                });
            }
            let empty_components = document
                .as_table()
                .get("components")
                .and_then(toml_edit::Item::as_array_of_tables)
                .map(|components| components.is_empty())
                .unwrap_or(false);
            if empty_components {
                document.as_table_mut().remove("components");
            }
            let text = document.to_string();
            ProjectOverrides::parse_text(&text, &file)?;
            write_project_text(&root, &file, &text)?;
        }
        self.rescan(id)
    }

    /// Resolve a test scope through the runner adapter. Runtime/config errors
    /// are recorded in `resolved.json` and returned as a failed resolution, not
    /// as a transport error.
    pub fn resolve_scope(
        &self,
        id: &str,
        scope_id: &str,
    ) -> Result<ResolvedExecution, HostError> {
        let _lock = self
            .state
            .lock(&format!("scope-{scope_id}"), Duration::from_secs(120))?;
        let workspace = self.state.load_model(id)?;
        let resolved = resolve::resolve_scope(&self.state, &workspace, scope_id)?;
        self.state.write_json(
            &self.state.resolved_path(id, scope_id),
            &resolved,
        )?;
        Ok(resolved)
    }

    /// Return the cached resolution with a fresh stale check. No pytest process
    /// is started here; only file hashes and the runtime probe are checked.
    pub fn get_resolved(
        &self,
        id: &str,
        scope_id: &str,
    ) -> Result<Option<ResolvedExecution>, HostError> {
        let workspace = self.state.load_model(id)?;
        let (_, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
            HostError::new(
                "E_V5_SCOPE_NOT_FOUND",
                format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
            )
        })?;
        let path = self.state.resolved_path(id, scope_id);
        if !path.exists() {
            return Ok(None);
        }
        let resolved: ResolvedExecution = self.state.read_json(&path)?;
        if resolved.schema_version != RESOLVED_SCHEMA_VERSION {
            return Err(HostError::new(
                super::state::STATE_SCHEMA_ERROR,
                format!(
                    "resolved.json 的 schemaVersion 是 {}，当前只支持 {}。",
                    resolved.schema_version, RESOLVED_SCHEMA_VERSION
                ),
            ));
        }
        Ok(Some(resolve::refresh_stale(
            &self.state,
            &workspace,
            scope,
            &resolved,
        )?))
    }

    /// Start a run. The project's own pytest configuration is the execution
    /// source of truth; only typed targets/filters and host bookkeeping are
    /// appended by the adapter.
    pub fn start_run(
        &self,
        id: &str,
        scope_id: &str,
        request: &RunRequest,
    ) -> Result<RunRecord, HostError> {
        let workspace = self.state.load_model(id)?;
        let (component, scope) = workspace.find_scope(scope_id).ok_or_else(|| {
            HostError::new(
                "E_V5_SCOPE_NOT_FOUND",
                format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
            )
        })?;
        let fingerprint = run::config_fingerprint(&self.state, id, scope_id);
        run::start_run(
            &self.state,
            &workspace,
            component,
            scope,
            request,
            fingerprint,
        )
    }

    pub fn list_runs(
        &self,
        id: &str,
        scope_id: &str,
        limit: Option<usize>,
    ) -> Result<Vec<RunSummary>, HostError> {
        run::list_runs(&self.state, id, scope_id, limit)
    }

    pub fn list_workspace_runs(
        &self,
        id: &str,
        limit: Option<usize>,
    ) -> Result<Vec<RunSummary>, HostError> {
        let workspace = self.state.load_model(id)?;
        run::list_workspace_runs(&self.state, &workspace, limit)
    }

    pub fn get_run(
        &self,
        id: &str,
        scope_id: &str,
        run_id: &str,
    ) -> Result<Option<RunRecord>, HostError> {
        run::get_run(&self.state, id, scope_id, run_id)
    }

    pub fn cancel_run(
        &self,
        id: &str,
        scope_id: &str,
        run_id: &str,
    ) -> Result<bool, HostError> {
        run::request_cancel(&self.state, id, scope_id, run_id)
    }

    pub fn read_run_log(
        &self,
        id: &str,
        scope_id: &str,
        run_id: &str,
    ) -> Result<Option<String>, HostError> {
        run::read_run_log(&self.state, id, scope_id, run_id)
    }

    pub fn read_run_attachment(
        &self,
        id: &str,
        scope_id: &str,
        run_id: &str,
        name: &str,
    ) -> Result<RunAttachmentContent, HostError> {
        run::read_attachment(&self.state, id, scope_id, run_id, name)
    }

    fn component_config_root(component: &super::model::Component, explicit: Option<&str>) -> String {
        if let Some(root) = explicit.filter(|root| !root.trim().is_empty()) {
            return root.to_string();
        }
        component
            .test_scopes
            .iter()
            .find(|scope| scope.runner == "pytest")
            .map(|scope| scope.root.clone())
            .unwrap_or_else(|| component.path.clone())
    }

    pub fn detect_runtime(
        &self,
        id: &str,
        component_id: &str,
        config_root: Option<&str>,
    ) -> Result<RuntimeReport, HostError> {
        let workspace = self.state.load_model(id)?;
        let component = workspace.find_component(component_id).ok_or_else(|| {
            HostError::new(
                NOT_FOUND,
                format!("组件 {component_id} 不在当前工作区模型中。"),
            )
        })?;
        let root = Self::component_config_root(component, config_root);
        runtime::detect_python(&self.state, &workspace, component_id, &root)
    }

    pub fn select_runtime(
        &self,
        id: &str,
        component_id: &str,
        language: &str,
        path: Option<&str>,
        config_root: Option<&str>,
    ) -> Result<RuntimeReport, HostError> {
        if language != "python" {
            return Err(HostError::new(
                "E_V5_UNSUPPORTED",
                format!("首期运行时选择只支持 python，收到 {language}。"),
            ));
        }
        let workspace = self.state.load_model(id)?;
        let component = workspace.find_component(component_id).ok_or_else(|| {
            HostError::new(
                NOT_FOUND,
                format!("组件 {component_id} 不在当前工作区模型中。"),
            )
        })?;
        let root = Self::component_config_root(component, config_root);
        runtime::select_python(
            &self.state,
            &workspace,
            component_id,
            path,
            &root,
        )
    }

    /// Create or repair the project virtual environment for a component and
    /// install pytest plus the project's requirements.
    pub fn bootstrap_runtime(
        &self,
        id: &str,
        component_id: &str,
        config_root: Option<&str>,
        options: &RuntimeBootstrapOptions,
        control: Option<&ScanControl>,
        progress: Option<BootstrapProgress<'_>>,
    ) -> Result<RuntimeReport, HostError> {
        let workspace = self.state.load_model(id)?;
        let component = workspace.find_component(component_id).ok_or_else(|| {
            HostError::new(
                NOT_FOUND,
                format!("组件 {component_id} 不在当前工作区模型中。"),
            )
        })?;
        let root = Self::component_config_root(component, config_root);
        runtime::bootstrap_python(
            &self.state,
            &workspace,
            component_id,
            &root,
            options,
            control,
            progress,
        )
    }

    /// Build/refresh the case and data index for a scope. This may execute
    /// pytest collection (conftest/test-module imports), so it is only started
    /// by an explicit user action.
    pub fn analyze_scope(
        &self,
        id: &str,
        scope_id: &str,
    ) -> Result<SemanticSummary, HostError> {
        let _lock = self
            .state
            .lock(&format!("semantic-{scope_id}"), Duration::from_secs(360))?;
        let workspace = self.state.load_model(id)?;
        semantic::analyze_scope(&self.state, &workspace, scope_id)
    }

    pub fn get_semantic(
        &self,
        id: &str,
        scope_id: &str,
    ) -> Result<Option<SemanticSummary>, HostError> {
        let workspace = self.state.load_model(id)?;
        if workspace.find_scope(scope_id).is_none() {
            return Err(HostError::new(
                "E_V5_SCOPE_NOT_FOUND",
                format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
            ));
        }
        semantic::get_summary(&self.state, &workspace, scope_id)
    }

    pub fn get_semantic_analysis(
        &self,
        id: &str,
        scope_id: &str,
    ) -> Result<Option<Value>, HostError> {
        let workspace = self.state.load_model(id)?;
        if workspace.find_scope(scope_id).is_none() {
            return Err(HostError::new(
                "E_V5_SCOPE_NOT_FOUND",
                format!("测试作用域 {scope_id} 不在当前工作区模型中，请重新扫描。"),
            ));
        }
        semantic::get_analysis(&self.state, id, scope_id)
    }

    pub fn read_file(
        &self,
        id: &str,
        scope_id: &str,
        path: &str,
    ) -> Result<SourceFile, HostError> {
        let workspace = self.state.load_model(id)?;
        fileops::read_file(&workspace, scope_id, path)
    }

    pub fn write_file(
        &self,
        id: &str,
        scope_id: &str,
        path: &str,
        text: &str,
        expected_version: Option<&str>,
    ) -> Result<SourceFile, HostError> {
        let workspace = self.state.load_model(id)?;
        fileops::write_file(
            &self.state,
            &workspace,
            scope_id,
            path,
            text,
            expected_version,
        )
    }

    pub fn undo_file(
        &self,
        id: &str,
        scope_id: &str,
        path: &str,
    ) -> Result<SourceFile, HostError> {
        let workspace = self.state.load_model(id)?;
        fileops::undo_file(&self.state, &workspace, scope_id, path)
    }

    pub fn list_file_snapshots(
        &self,
        id: &str,
        scope_id: &str,
        path: &str,
    ) -> Result<Vec<SnapshotEntry>, HostError> {
        let workspace = self.state.load_model(id)?;
        fileops::list_snapshots(&self.state, &workspace, scope_id, path)
    }

    pub fn restore_file_snapshot(
        &self,
        id: &str,
        scope_id: &str,
        path: &str,
        snapshot_id: &str,
    ) -> Result<SourceFile, HostError> {
        let workspace = self.state.load_model(id)?;
        fileops::restore_snapshot(
            &self.state,
            &workspace,
            scope_id,
            path,
            snapshot_id,
        )
    }

    pub fn save_draft(
        &self,
        id: &str,
        scope_id: &str,
        path: &str,
        text: &str,
        base_version: Option<&str>,
    ) -> Result<DraftRecord, HostError> {
        let workspace = self.state.load_model(id)?;
        drafts::save_draft(
            &self.state,
            &workspace,
            scope_id,
            path,
            text,
            base_version,
        )
    }

    pub fn get_draft(
        &self,
        id: &str,
        scope_id: &str,
        path: &str,
    ) -> Result<Option<DraftRecord>, HostError> {
        let workspace = self.state.load_model(id)?;
        drafts::get_draft(&self.state, &workspace, scope_id, path)
    }

    pub fn clear_draft(
        &self,
        id: &str,
        scope_id: &str,
        path: &str,
    ) -> Result<bool, HostError> {
        let workspace = self.state.load_model(id)?;
        drafts::clear_draft(&self.state, &workspace, scope_id, path)
    }

    pub fn validate_file(
        &self,
        id: &str,
        scope_id: &str,
        path: &str,
        text: Option<&str>,
    ) -> Result<FileValidation, HostError> {
        let workspace = self.state.load_model(id)?;
        validate::validate_file(&self.state, &workspace, scope_id, path, text)
    }

    pub fn validate_text(
        &self,
        id: &str,
        scope_id: &str,
        path: &str,
        text: &str,
    ) -> Result<FileValidation, HostError> {
        let workspace = self.state.load_model(id)?;
        validate::validate_text(&self.state, &workspace, scope_id, path, text)
    }

    pub fn apply_changes(
        &self,
        id: &str,
        scope_id: &str,
        changes: &[FileChange],
        options: &ApplyOptions,
    ) -> Result<ApplyOutcome, HostError> {
        let workspace = self.state.load_model(id)?;
        fileops::apply_changes(&self.state, &workspace, scope_id, changes, options)
    }

    pub fn builtin_capabilities(
        &self,
        id: &str,
        scope_id: &str,
    ) -> Result<BuiltinCapabilities, HostError> {
        let workspace = self.state.load_model(id)?;
        templates::builtin_capabilities(&workspace, scope_id)
    }

    pub fn git_status(
        &self,
        id: &str,
        scope_id: Option<&str>,
    ) -> Result<Value, HostError> {
        let workspace = self.state.load_model(id)?;
        Ok(gitops::status(&workspace, scope_id))
    }

    pub fn git_diff(
        &self,
        id: &str,
        scope_id: &str,
        path: &str,
    ) -> Result<Value, HostError> {
        let workspace = self.state.load_model(id)?;
        gitops::diff(&workspace, scope_id, path)
    }

    pub fn case_templates(
        &self,
        id: &str,
        scope_id: &str,
    ) -> Result<Vec<CaseTemplate>, HostError> {
        let workspace = self.state.load_model(id)?;
        templates::case_templates(&workspace, scope_id)
    }

    pub fn data_templates(
        &self,
        id: &str,
        scope_id: &str,
    ) -> Result<Vec<DataTemplate>, HostError> {
        let workspace = self.state.load_model(id)?;
        templates::data_templates(&workspace, scope_id)
    }

    pub fn create_case(
        &self,
        id: &str,
        scope_id: &str,
        template_id: &str,
        fields: &std::collections::BTreeMap<String, String>,
    ) -> Result<CaseCreateOutcome, HostError> {
        let workspace = self.state.load_model(id)?;
        templates::create_case(
            &self.state,
            &workspace,
            scope_id,
            template_id,
            fields,
        )
    }

    pub fn create_data_group(
        &self,
        id: &str,
        scope_id: &str,
        template_id: &str,
        fields: &std::collections::BTreeMap<String, String>,
    ) -> Result<DataCreateOutcome, HostError> {
        let workspace = self.state.load_model(id)?;
        templates::create_data_group(
            &self.state,
            &workspace,
            scope_id,
            template_id,
            fields,
        )
    }
}

fn workspace_from_scan(
    id: &str,
    name: &str,
    added_at: String,
    outcome: ScanOutcome,
) -> Workspace {
    Workspace {
        schema_version: SCHEMA_VERSION,
        id: id.to_string(),
        name: name.to_string(),
        root: outcome.root,
        scan_root: outcome.scan_root,
        git_root: outcome.git_root,
        git_kind: outcome.git_kind,
        added_at,
        scanned_at: now_iso8601(),
        scanner_version: SCANNER_VERSION.to_string(),
        status: ItemStatus::Present,
        stale: false,
        env_root: outcome.env_root,
        components: outcome.components,
        warnings: outcome.warnings,
        stats: outcome.stats,
    }
}

fn mark_workspace_missing(workspace: &mut Workspace) {
    workspace.status = ItemStatus::Missing;
    workspace.stale = true;
    for component in &mut workspace.components {
        component.status = ItemStatus::Missing;
        for scope in &mut component.test_scopes {
            scope.status = ItemStatus::Missing;
        }
    }
    if !workspace
        .warnings
        .iter()
        .any(|warning| warning.code == "workspace_missing")
    {
        workspace.warnings.push(super::model::WorkspaceWarning {
            code: "workspace_missing".into(),
            message: "工作区目录不存在。历史和模型仍保留；恢复目录后重新扫描。".into(),
            path: None,
        });
    }
}

fn upsert_summary(index: &mut WorkspacesIndex, summary: WorkspaceSummary) {
    if let Some(existing) = index
        .workspaces
        .iter_mut()
        .find(|workspace| workspace.id == summary.id)
    {
        *existing = summary;
    } else {
        index.workspaces.push(summary);
        index.workspaces.sort_by(|left, right| left.name.cmp(&right.name).then(left.id.cmp(&right.id)));
    }
}

fn canonical_dir(root: &Path) -> Result<PathBuf, HostError> {
    if !root.exists() {
        return Err(HostError::new(
            ROOT_ERROR,
            format!("目录不存在：{}", root.display()),
        ));
    }
    if !root.is_dir() {
        return Err(HostError::new(
            ROOT_ERROR,
            format!("路径不是目录：{}", root.display()),
        ));
    }
    let canonical = root.canonicalize().map_err(|error| {
        HostError::new(
            ROOT_ERROR,
            format!("目录无法读取（{}）：{error}", root.display()),
        )
    })?;
    Ok(simplify_path(canonical))
}

fn simplify_path(path: PathBuf) -> PathBuf {
    let text = path.to_string_lossy();
    if let Some(rest) = text.strip_prefix(r"\\?\UNC\") {
        return PathBuf::from(format!(r"\\{rest}"));
    }
    if let Some(rest) = text.strip_prefix(r"\\?\") {
        return PathBuf::from(rest);
    }
    path
}

fn workspace_name(root: &Path) -> String {
    root.file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .filter(|name| !name.trim().is_empty())
        .unwrap_or_else(|| display_path(root))
}

fn display_path(path: &Path) -> String {
    let text = path.to_string_lossy();
    text.strip_prefix(r"\\?\")
        .unwrap_or(&text)
        .replace('\\', "/")
}

fn relative_display(parent: &Path, child: &Path) -> String {
    match child.strip_prefix(parent) {
        Ok(relative) => {
            let text = display_path(relative);
            if text.is_empty() {
                ".".into()
            } else {
                text
            }
        }
        Err(_) => display_path(child),
    }
}

fn same_path(left: &Path, right: &Path) -> bool {
    let left = left.canonicalize().unwrap_or_else(|_| left.to_path_buf());
    let right = right.canonicalize().unwrap_or_else(|_| right.to_path_buf());
    path_key(&left) == path_key(&right)
}

fn is_ancestor(ancestor: &Path, child: &Path) -> bool {
    if same_path(ancestor, child) {
        return false;
    }
    let ancestor = ancestor
        .canonicalize()
        .unwrap_or_else(|_| ancestor.to_path_buf());
    let child = child
        .canonicalize()
        .unwrap_or_else(|_| child.to_path_buf());
    let ancestor = path_key(&ancestor);
    let child = path_key(&child);
    let prefix = if ancestor.ends_with('/') {
        ancestor
    } else {
        format!("{ancestor}/")
    };
    child.starts_with(&prefix)
}

fn path_key(path: &Path) -> String {
    let text = display_path(path).trim_end_matches('/').to_string();
    if cfg!(windows) {
        text.to_ascii_lowercase()
    } else {
        text
    }
}

fn write_project_text(root: &Path, file: &Path, text: &str) -> Result<(), HostError> {
    let original = fs::read(file).ok();
    let bom = original
        .as_ref()
        .map(|bytes| bytes.starts_with(&[0xef, 0xbb, 0xbf]))
        .unwrap_or(false);
    let mut bytes = Vec::new();
    if bom {
        bytes.extend_from_slice(&[0xef, 0xbb, 0xbf]);
    }
    bytes.extend_from_slice(text.as_bytes());
    let temp = root.join(format!(
        ".autotest-toml-{}-{}.tmp",
        std::process::id(),
        chrono_like_stamp()
    ));
    fs::write(&temp, &bytes).map_err(|error| {
        HostError::new(
            OVERRIDE_ERROR,
            format!("无法写入 {}：{error}", file.display()),
        )
    })?;
    if let Err(error) = fs::rename(&temp, file) {
        let _ = fs::remove_file(&temp);
        return Err(HostError::new(
            OVERRIDE_ERROR,
            format!("无法替换 {}：{error}", file.display()),
        ));
    }
    Ok(())
}

fn chrono_like_stamp() -> u128 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| duration.as_nanos())
        .unwrap_or(0)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "autotest-v5-service-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        fs::create_dir_all(&path).expect("temp dir");
        path
    }

    fn write(root: &Path, relative: &str, text: &str) {
        let path = root.join(relative);
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).expect("parent");
        }
        fs::write(path, text).expect("write");
    }

    fn make_service() -> (WorkspaceService, PathBuf) {
        let state = temp_dir("state");
        (WorkspaceService::new(V5State::new(&state)), state)
    }

    #[test]
    fn add_list_get_select_and_rescan() {
        let (service, state) = make_service();
        let root = temp_dir("project");
        write(&root, "app/package.json", r#"{"name":"app","dependencies":{"react":"^19"}}"#);
        let first = service.add(&root).expect("add");
        assert!(first.created);
        assert_eq!(first.workspace.name, root.file_name().unwrap().to_string_lossy());
        assert_eq!(service.list().unwrap().current.as_deref(), Some(first.workspace.id.as_str()));
        assert_eq!(service.get(None).unwrap().unwrap().id, first.workspace.id);
        write(&root, "apps/b/package.json", r#"{"name":"b","dependencies":{"express":"^5"}}"#);
        let rescanned = service.rescan(&first.workspace.id).expect("rescan");
        assert!(rescanned.components.iter().any(|component| component.path == "apps/b"));
        let list = service.list().unwrap();
        assert_eq!(list.workspaces.len(), 1);
        assert!(service.state().workspace_dir(&first.workspace.id).exists());
        let removed = service.remove(&first.workspace.id).expect("remove");
        assert!(removed.removed);
        assert!(service.get(None).unwrap().is_none());
        assert!(!service.state().workspace_dir(&first.workspace.id).exists());
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state);
    }

    #[test]
    fn nested_and_overlapping_roots_are_normalised_or_rejected() {
        let (service, state) = make_service();
        let parent = temp_dir("parent");
        let child = parent.join("apps/web");
        fs::create_dir_all(&child).expect("child");
        write(&child, "package.json", r#"{"name":"web","dependencies":{"react":"^19"}}"#);
        let parent_workspace = service.add(&parent).expect("parent add");
        let nested = service.add(&child).expect("nested add");
        assert!(!nested.created);
        assert_eq!(nested.workspace.id, parent_workspace.workspace.id);
        assert_eq!(nested.nested.unwrap().path, "apps/web");
        let (service2, state2) = make_service();
        let child_workspace = service2.add(&child).expect("child add");
        let error = service2.add(&parent).expect_err("overlap");
        assert_eq!(error.code, OVERLAP);
        assert!(error.message.contains("apps/web"));
        let _ = child_workspace;
        let _ = fs::remove_dir_all(&parent);
        let _ = fs::remove_dir_all(&state);
        let _ = fs::remove_dir_all(&state2);
    }

    #[test]
    fn rescan_retains_missing_workspace_and_recovers() {
        let (service, state) = make_service();
        let root = temp_dir("missing");
        write(&root, "package.json", r#"{"name":"x","dependencies":{"react":"^19"}}"#);
        let added = service.add(&root).expect("add");
        fs::remove_dir_all(&root).unwrap();
        let missing = service.rescan(&added.workspace.id).expect("rescan missing");
        assert_eq!(missing.status, ItemStatus::Missing);
        assert!(missing.components.iter().all(|component| component.status == ItemStatus::Missing));
        write(&root, "package.json", r#"{"name":"x","dependencies":{"react":"^19"}}"#);
        let restored = service.rescan(&added.workspace.id).expect("rescan restored");
        assert_eq!(restored.status, ItemStatus::Present);
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state);
    }

    #[test]
    fn relocate_keeps_workspace_id_and_drops_path_caches() {
        let (service, state) = make_service();
        let old = temp_dir("old");
        write(&old, "package.json", r#"{"name":"app","dependencies":{"react":"^19"}}"#);
        let added = service.add(&old).expect("add");
        let id = added.workspace.id.clone();
        let cache = service.state().scope_dir(&id, "scope-test");
        fs::create_dir_all(cache.join("cache")).unwrap();
        fs::write(cache.join("cache/file"), "cached").unwrap();
        let new = temp_dir("new");
        write(&new, "package.json", r#"{"name":"app","dependencies":{"react":"^19"}}"#);
        let relocated = service.relocate(&id, &new).expect("relocate");
        assert_eq!(relocated.workspace.id, id);
        assert_eq!(relocated.workspace.root, display_path(&new.canonicalize().unwrap()));
        assert!(!service.state().scope_dir(&id, "scope-test").exists());
        let _ = fs::remove_dir_all(&old);
        let _ = fs::remove_dir_all(&new);
        let _ = fs::remove_dir_all(&state);
    }

    #[test]
    fn selected_workspace_and_errors() {
        let (service, state) = make_service();
        assert!(service.get(None).unwrap().is_none());
        assert_eq!(
            service.select("missing").unwrap_err().code,
            NOT_FOUND
        );
        let _ = fs::remove_dir_all(&state);
    }

    #[test]
    fn label_override_writes_only_the_explicit_file_and_can_be_removed() {
        let (service, state) = make_service();
        let root = temp_dir("override");
        write(
            &root,
            "package.json",
            r#"{"name":"web","dependencies":{"react":"^19"}}"#,
        );
        let added = service.add(&root).expect("add");
        let id = added.workspace.id;
        let updated = service
            .set_component_override(
                &id,
                ".",
                Some(Role::TestProject),
                Some(vec![Side::Backend]),
                false,
            )
            .expect("override");
        let component = updated.components.iter().find(|c| c.path == ".").unwrap();
        assert_eq!(component.role, Role::TestProject);
        assert_eq!(component.sides, vec![Side::Backend]);
        assert!(component.override_source);
        let text = fs::read_to_string(root.join("autotest.toml")).expect("file");
        assert!(text.contains("[[components]]"));
        assert!(text.contains("path = \".\""));
        assert!(text.contains("role = \"test-project\""));
        assert!(text.contains("sides = [\"backend\"]"));

        let cleaned = service
            .set_component_override(&id, ".", None, None, true)
            .expect("remove override");
        let component = cleaned.components.iter().find(|c| c.path == ".").unwrap();
        assert_eq!(component.role, Role::Business);
        assert!(!component.override_source);
        let text = fs::read_to_string(root.join("autotest.toml")).expect("file");
        assert!(!text.contains("[[components]]"));
        assert!(!text.contains("role = "));
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state);
    }

    #[test]
    fn create_project_scaffolds_and_scans_a_pytest_scope() {
        let (service, state) = make_service();
        let parent = temp_dir("parent");
        let outcome = service
            .create_project(ProjectInitRequest {
                parent_dir: display_path(&parent),
                name: "demo-project".into(),
                template: None,
                python: None,
                git_init: false,
            })
            .expect("create project");
        assert!(outcome.created);
        let workspace = outcome.workspace;
        assert!(workspace.root.ends_with("/demo-project"));
        let scopes: Vec<_> = workspace
            .components
            .iter()
            .flat_map(|component| component.test_scopes.iter())
            .filter(|scope| scope.runner == "pytest")
            .collect();
        assert_eq!(scopes.len(), 1, "{:?}", workspace.components);
        let scope = scopes[0];
        assert_eq!(scope.root, ".");
        assert!(scope.test_paths.iter().any(|path| path == "tests"));
        assert!(scope.test_file_count >= 2);
        assert!(scope
            .data_roots
            .iter()
            .any(|path| path == "test_data/test_cases"));
        assert_eq!(service.list().unwrap().current.as_deref(), Some(workspace.id.as_str()));
        let _ = fs::remove_dir_all(&parent);
        let _ = fs::remove_dir_all(&state);
    }
}
