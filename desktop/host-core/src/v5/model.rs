//! Serializable V5 workspace model.
//!
//! All paths inside a model are workspace-relative POSIX paths. Absolute
//! machine paths only appear for the workspace root and its Git root. The
//! model is derived state: it can be rebuilt by scanning, except for stable IDs
//! and explicit user overrides, which are reconciled on every scan.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

/// Version of `model.json`, `workspaces.json` and every resolved/runtime file.
pub const SCHEMA_VERSION: u32 = 1;
/// Version of the static scanner. Bump it whenever classification changes.
pub const SCANNER_VERSION: &str = "v5-scan-1";

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum Role {
    Business,
    TestProject,
    TestFramework,
    Shared,
    Infra,
    Container,
    Unknown,
}

impl Role {
    pub fn as_str(self) -> &'static str {
        match self {
            Role::Business => "business",
            Role::TestProject => "test-project",
            Role::TestFramework => "test-framework",
            Role::Shared => "shared",
            Role::Infra => "infra",
            Role::Container => "container",
            Role::Unknown => "unknown",
        }
    }
}

impl Default for Role {
    fn default() -> Self {
        Role::Unknown
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum Side {
    Frontend,
    Backend,
    Desktop,
    Mobile,
    Fullstack,
    Shared,
    Unknown,
}

impl Side {
    pub fn as_str(self) -> &'static str {
        match self {
            Side::Frontend => "frontend",
            Side::Backend => "backend",
            Side::Desktop => "desktop",
            Side::Mobile => "mobile",
            Side::Fullstack => "fullstack",
            Side::Shared => "shared",
            Side::Unknown => "unknown",
        }
    }
}

impl Default for Side {
    fn default() -> Self {
        Side::Unknown
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum ItemStatus {
    Present,
    Missing,
}

impl Default for ItemStatus {
    fn default() -> Self {
        ItemStatus::Present
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "kebab-case")]
pub enum GitKind {
    #[default]
    None,
    Directory,
    File,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Evidence {
    pub file: String,
    pub signal: String,
    #[serde(default)]
    pub weight: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ManifestInfo {
    pub path: String,
    /// `node`, `python`, `java`, `go`, `rust`, `dotnet` or `config`.
    pub ecosystem: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub name: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct VcsInfo {
    /// Workspace-relative POSIX path, or `.` when the repository root is the
    /// workspace root (or above the workspace).
    pub root: String,
    pub kind: GitKind,
}

impl Default for VcsInfo {
    fn default() -> Self {
        Self {
            root: ".".into(),
            kind: GitKind::None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ScopeVariant {
    pub id: String,
    #[serde(default)]
    pub args: Vec<String>,
    #[serde(default)]
    pub env: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TestScope {
    pub id: String,
    pub component_id: String,
    #[serde(default)]
    pub status: ItemStatus,
    pub name: String,
    /// `pytest`, `playwright`, `cypress`, `jest`, `vitest`, `junit`, `go-test`, ...
    pub runner: String,
    /// Workspace-relative directory used as the scope's configuration root.
    pub root: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub config_path: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub config_kind: Option<String>,
    #[serde(default)]
    pub config_files: Vec<String>,
    /// Static candidate test locations. Native resolution replaces these in
    /// `resolved.json`; they are never re-assembled into runner arguments.
    #[serde(default)]
    pub test_paths: Vec<String>,
    #[serde(default)]
    pub test_file_count: usize,
    pub supported: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub unsupported_reason: Option<String>,
    #[serde(default)]
    pub data_roots: Vec<String>,
    #[serde(default)]
    pub code_roots: Vec<String>,
    /// Workspace-relative paths explicitly authorised to live outside the
    /// workspace root (for test/data/code paths).
    #[serde(default)]
    pub external_paths: Vec<String>,
    #[serde(default)]
    pub variants: Vec<ScopeVariant>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub command: Option<Vec<String>>,
    #[serde(default)]
    pub allow_code_edits: bool,
    /// True when at least one field or label came from `autotest.toml`.
    #[serde(default)]
    pub override_source: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Component {
    pub id: String,
    pub name: String,
    /// Workspace-relative POSIX path.
    pub path: String,
    pub role: Role,
    #[serde(default)]
    pub sides: Vec<Side>,
    #[serde(default)]
    pub languages: Vec<String>,
    #[serde(default)]
    pub stacks: Vec<String>,
    #[serde(default)]
    pub manifests: Vec<ManifestInfo>,
    #[serde(default)]
    pub vcs: VcsInfo,
    #[serde(default)]
    pub test_scopes: Vec<TestScope>,
    #[serde(default)]
    pub confidence: f64,
    #[serde(default)]
    pub evidence: Vec<Evidence>,
    #[serde(default)]
    pub status: ItemStatus,
    #[serde(default)]
    pub override_source: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub package_name: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub version: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct WorkspaceWarning {
    pub code: String,
    pub message: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub path: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct ScanStats {
    pub files: usize,
    pub dirs: usize,
    pub truncated: bool,
    pub scan_duration_ms: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Workspace {
    pub schema_version: u32,
    pub id: String,
    pub name: String,
    pub root: String,
    /// Directory the user selected. V5 never silently expands this to the Git
    /// root above it.
    pub scan_root: String,
    #[serde(default)]
    pub git_root: Option<String>,
    #[serde(default)]
    pub git_kind: GitKind,
    pub added_at: String,
    pub scanned_at: String,
    pub scanner_version: String,
    #[serde(default)]
    pub status: ItemStatus,
    #[serde(default)]
    pub stale: bool,
    /// Default runtime discovery stops at this workspace-relative directory.
    #[serde(default = "dot")]
    pub env_root: String,
    #[serde(default)]
    pub components: Vec<Component>,
    #[serde(default)]
    pub warnings: Vec<WorkspaceWarning>,
    #[serde(default)]
    pub stats: ScanStats,
}

fn dot() -> String {
    ".".into()
}

impl Workspace {
    pub fn summary(&self) -> WorkspaceSummary {
        let mut role_counts: BTreeMap<String, u32> = BTreeMap::new();
        let mut runners: BTreeMap<String, u32> = BTreeMap::new();
        let mut test_scopes = 0usize;
        for component in &self.components {
            if component.status == ItemStatus::Present {
                *role_counts.entry(component.role.as_str().into()).or_default() += 1;
            }
            for scope in &component.test_scopes {
                test_scopes += 1;
                *runners.entry(scope.runner.clone()).or_default() += 1;
            }
        }
        WorkspaceSummary {
            schema_version: self.schema_version,
            id: self.id.clone(),
            name: self.name.clone(),
            root: self.root.clone(),
            git_root: self.git_root.clone(),
            git_kind: self.git_kind,
            added_at: self.added_at.clone(),
            scanned_at: self.scanned_at.clone(),
            scanner_version: self.scanner_version.clone(),
            status: self.status,
            component_count: self.components.len(),
            test_scope_count: test_scopes,
            role_counts,
            runners,
        }
    }

    pub fn find_component(&self, id: &str) -> Option<&Component> {
        self.components.iter().find(|component| component.id == id)
    }

    pub fn find_scope(&self, id: &str) -> Option<(&Component, &TestScope)> {
        self.components.iter().find_map(|component| {
            component
                .test_scopes
                .iter()
                .find(|scope| scope.id == id)
                .map(|scope| (component, scope))
        })
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct WorkspaceSummary {
    pub schema_version: u32,
    pub id: String,
    pub name: String,
    pub root: String,
    #[serde(default)]
    pub git_root: Option<String>,
    #[serde(default)]
    pub git_kind: GitKind,
    pub added_at: String,
    pub scanned_at: String,
    #[serde(default)]
    pub scanner_version: String,
    #[serde(default)]
    pub status: ItemStatus,
    pub component_count: usize,
    pub test_scope_count: usize,
    #[serde(default)]
    pub role_counts: BTreeMap<String, u32>,
    #[serde(default)]
    pub runners: BTreeMap<String, u32>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct WorkspacesIndex {
    pub schema_version: u32,
    #[serde(default)]
    pub current: Option<String>,
    #[serde(default)]
    pub workspaces: Vec<WorkspaceSummary>,
}

impl Default for WorkspacesIndex {
    fn default() -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            current: None,
            workspaces: Vec::new(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn roles_and_sides_use_the_v5_tokens() {
        assert_eq!(serde_json::to_string(&Role::TestProject).unwrap(), "\"test-project\"");
        assert_eq!(serde_json::to_string(&Role::TestFramework).unwrap(), "\"test-framework\"");
        assert_eq!(serde_json::to_string(&Side::Fullstack).unwrap(), "\"fullstack\"");
        assert_eq!(serde_json::to_string(&Side::Unknown).unwrap(), "\"unknown\"");
    }

    #[test]
    fn paths_are_camel_case_in_json() {
        let summary = WorkspaceSummary {
            schema_version: 1,
            id: "ws-1".into(),
            name: "demo".into(),
            root: "E:/demo".into(),
            git_root: Some("E:/demo".into()),
            git_kind: GitKind::Directory,
            added_at: "a".into(),
            scanned_at: "b".into(),
            scanner_version: SCANNER_VERSION.into(),
            status: ItemStatus::Present,
            component_count: 1,
            test_scope_count: 2,
            role_counts: BTreeMap::new(),
            runners: BTreeMap::new(),
        };
        let value = serde_json::to_value(summary).unwrap();
        assert_eq!(value["gitRoot"], "E:/demo");
        assert_eq!(value["testScopeCount"], 2);
    }
}
