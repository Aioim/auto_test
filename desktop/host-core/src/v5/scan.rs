//! V5 static workspace scan.
//!
//! The scan is read-only. It enumerates files, reads manifests/config files,
//! classifies components and attaches test scopes. It never executes project
//! code and never resolves a runner's effective configuration; that is a
//! separate, explicitly triggered `scope.resolve` operation.

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Instant;

use crate::error::HostError;
use super::files::{self, FileEnumeration, Limits};
use super::manifests::{self, ManifestFacts};
use super::model::{
    Component, Evidence, GitKind, ItemStatus, Role, ScanStats, ScopeVariant, Side,
    TestScope, Workspace, WorkspaceWarning,
};
use super::overrides::{ComponentOverride, ProjectOverrides, ScopeOverride};
use super::scan_control::ScanControl;

const MAX_CONFIG_BYTES: usize = 512_000;
const MAX_SOURCE_HINT_FILES: usize = 160;
const MAX_SOURCE_HINT_BYTES: usize = 96_000;
const MAX_TEST_PATHS: usize = 200;

pub type ScanProgress = Arc<dyn Fn(&str, Option<u8>, &str) + Send + Sync>;

#[derive(Clone, Default)]
pub struct ScanOptions {
    pub limits: Limits,
    pub control: Option<ScanControl>,
    pub progress: Option<ScanProgress>,
}

impl fmt::Debug for ScanOptions {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter
            .debug_struct("ScanOptions")
            .field("limits", &self.limits)
            .field("controlled", &self.control.is_some())
            .field("progress", &self.progress.is_some())
            .finish()
    }
}

impl ScanOptions {
    fn check(&self) -> Result<(), HostError> {
        match &self.control {
            Some(control) => control.check(),
            None => Ok(()),
        }
    }

    fn report(&self, phase: &str, percent: Option<u8>, message: &str) {
        if let Some(progress) = &self.progress {
            progress(phase, percent, message);
        }
    }
}

#[derive(Debug, Clone)]
pub struct ScanOutcome {
    /// Absolute workspace root as displayed in the model (forward slashes).
    pub root: String,
    pub scan_root: String,
    pub git_root: Option<String>,
    pub git_kind: GitKind,
    pub env_root: String,
    pub components: Vec<Component>,
    pub warnings: Vec<WorkspaceWarning>,
    pub stats: ScanStats,
}

struct Draft {
    dir: String,
    facts: ManifestFacts,
    scopes: Vec<TestScope>,
    evidence: Vec<Evidence>,
    generated: bool,
    forced_role: Option<Role>,
    source_sides: BTreeSet<Side>,
    languages: BTreeSet<String>,
    stacks: BTreeSet<String>,
    override_component: Option<ComponentOverride>,
}

impl Draft {
    fn new(dir: &str, facts: ManifestFacts) -> Self {
        let evidence = facts.evidence.clone();
        Self {
            dir: dir.to_string(),
            facts,
            scopes: Vec::new(),
            evidence,
            generated: false,
            forced_role: None,
            source_sides: BTreeSet::new(),
            languages: BTreeSet::new(),
            stacks: BTreeSet::new(),
            override_component: None,
        }
    }

    fn evidence(&mut self, file: &str, signal: impl Into<String>, weight: f64) {
        if self.evidence.len() >= 24 {
            return;
        }
        let signal = signal.into();
        if self
            .evidence
            .iter()
            .any(|existing| existing.file == file && existing.signal == signal)
        {
            return;
        }
        self.evidence.push(Evidence {
            file: file.to_string(),
            signal,
            weight,
        });
    }
}

#[derive(Debug, Clone)]
struct ScopeCandidate {
    runner: String,
    root: String,
    config_path: Option<String>,
    config_kind: Option<String>,
    config_files: Vec<String>,
    identity: String,
}

#[derive(Default)]
struct CandidateBuild {
    configs: Vec<(u8, String, String)>,
    config_files: BTreeSet<String>,
}

pub fn scan_workspace(
    workspace_id: &str,
    root: &Path,
    workspace_name: &str,
    previous: Option<&Workspace>,
    options: &ScanOptions,
) -> Result<ScanOutcome, HostError> {
    let started = Instant::now();
    let canonical = root.canonicalize().map_err(|error| {
        HostError::new(
            "E_V5_ROOT",
            format!("工作区目录无法读取（{}）：{error}", root.display()),
        )
    })?;
    let canonical = normalize_absolute(&canonical);
    if !canonical.is_dir() {
        return Err(HostError::new(
            "E_V5_ROOT",
            format!("工作区路径不是目录：{}", canonical.display()),
        ));
    }
    let overrides = ProjectOverrides::load(&canonical)?;
    options.report("preparing", Some(0), "准备扫描工作区");
    options.check()?;
    let enumeration = files::enumerate_with_control(
        &canonical,
        &overrides.workspace.ignored,
        options.limits,
        options.control.as_ref(),
    )?;
    options.report("files", Some(15), "文件发现完成");
    options.check()?;
    let mut warnings = enumeration.warnings.clone();

    let facts = manifests::collect_manifests(&canonical, &enumeration.files, &mut warnings);
    options.report("manifests", Some(35), "清单与测试配置读取完成");
    options.check()?;
    let allowed_override_paths = override_paths(&overrides);

    let mut drafts: BTreeMap<String, Draft> = BTreeMap::new();
    let mut checked_drafts = 0usize;
    for (dir, fact) in facts {
        checked_drafts += 1;
        if checked_drafts % 256 == 0 {
            options.check()?;
        }
        if manifests::is_fixture_like_path(&dir)
            && !path_allowed_by_overrides(&dir, &allowed_override_paths)
        {
            continue;
        }
        let mut draft = Draft::new(&dir, fact);
        if dir == "." {
            // Root facts are aggregated by the root component.
        }
        draft.override_component = component_override_for(&overrides, &dir);
        drafts.insert(dir, draft);
    }
    // Explicit runner configuration roots. Their config files only seed the
    // scope; the real effective values come from native resolution later.
    let candidates =
        discover_runner_configs(&canonical, &enumeration.files, &drafts, &allowed_override_paths);
    options.report("configs", Some(48), "测试框架配置发现完成");
    options.check()?;
    let candidates: Vec<ScopeCandidate> = candidates
        .into_values()
        .filter(|candidate| {
            count_runner_tests(
                &enumeration.files,
                &candidate.root,
                &candidate.runner,
                &allowed_override_paths,
            ) > 0
        })
        .collect();

    let mut candidate_roots: BTreeSet<(String, String)> = BTreeSet::new();
    for candidate in &candidates {
        candidate_roots.insert((candidate.runner.clone(), candidate.root.clone()));
    }

    let mut candidate_count = 0usize;
    for candidate in candidates {
        candidate_count += 1;
        if candidate_count % 32 == 0 {
            options.check()?;
        }
        let owner = match nearest_component_dir(&drafts, &candidate.root) {
            Some(owner_dir) => {
                if owner_dir == candidate.root {
                    Some(owner_dir)
                } else if drafts
                    .get(&owner_dir)
                    .map(|draft| draft.facts.container)
                    .unwrap_or(false)
                {
                    None
                } else {
                    Some(owner_dir)
                }
            }
            None => None,
        };
        let owner_dir = owner.unwrap_or_else(|| {
            ensure_generated_component(
                &mut drafts,
                workspace_id,
                workspace_name,
                &canonical,
                &candidate.root,
                &candidate.runner,
                "config",
            )
        });
        attach_scope(
            &mut drafts,
            workspace_id,
            &owner_dir,
            &candidate.runner,
            &candidate.root,
            candidate.config_path.as_deref(),
            candidate.config_kind.as_deref(),
            candidate.config_files.clone(),
            candidate.identity.clone(),
        );
    }

    // Python test files outside every component and every explicit config root
    // still form a test project; otherwise they would silently disappear from
    // the map. Group them at the nearest `tests` segment.
    let orphan_roots: BTreeSet<String> = enumeration
        .files
        .iter()
        .filter(|file| {
            pytest_test_file(file)
                && !manifests::is_fixture_like_path(file)
                && nearest_component_dir(&drafts, &manifests::parent_dir(file)).is_none()
        })
        .map(|file| orphan_test_root(file))
        .collect();
    for orphan_root in orphan_roots {
        ensure_generated_component(
            &mut drafts,
            workspace_id,
            workspace_name,
            &canonical,
            &orphan_root,
            "pytest",
            "tests",
        );
    }

    // Component-owned or package-declared runners that have no explicit config
    // still need a test scope. Fallback scopes are marked as inferred and are
    // replaced by native resolution when the user opens/refreshes the scope.
    let component_dirs: Vec<String> = drafts.keys().cloned().collect();
    options.report("scopes", Some(62), "测试作用域识别中");
    let mut component_dir_count = 0usize;
    for dir in component_dirs {
        component_dir_count += 1;
        if component_dir_count % 64 == 0 {
            options.check()?;
        }
        let node_runners = drafts
            .get(&dir)
            .map(|draft| draft.facts.node_frameworks.clone())
            .unwrap_or_default();
        for runner in node_runners {
            if has_uncovered_runner_tests(
                &drafts[&dir].scopes,
                &enumeration.files,
                &dir,
                &runner,
                &allowed_override_paths,
            ) {
                let package_json = drafts[&dir]
                    .facts
                    .manifests
                    .iter()
                    .find(|manifest| manifest.ecosystem == "node")
                    .map(|manifest| manifest.path.clone());
                attach_scope(
                    &mut drafts,
                    workspace_id,
                    &dir,
                    &runner,
                    &dir,
                    package_json.as_deref(),
                    Some("package.json"),
                    package_json.clone().into_iter().collect(),
                    "package".into(),
                );
            }
        }

        if has_uncovered_runner_tests(
            &drafts[&dir].scopes,
            &enumeration.files,
            &dir,
            "pytest",
            &allowed_override_paths,
        ) {
            let conftest = find_conftest(&enumeration.files, &dir);
            attach_scope(
                &mut drafts,
                workspace_id,
                &dir,
                "pytest",
                &dir,
                conftest.as_deref(),
                Some(if conftest.is_some() { "conftest" } else { "inferred" }),
                conftest.clone().into_iter().collect(),
                "fallback".into(),
            );
        }

        let java_runner = drafts
            .get(&dir)
            .and_then(|draft| {
                if draft.facts.java_test_runners.contains("junit") {
                    Some("junit")
                } else if draft.facts.java_test_runners.contains("testng") {
                    Some("testng")
                } else {
                    None
                }
            })
            .map(str::to_string);
        if let Some(runner) = java_runner {
            if has_uncovered_runner_tests(
                &drafts[&dir].scopes,
                &enumeration.files,
                &dir,
                &runner,
                &allowed_override_paths,
            ) {
                let manifest = drafts[&dir]
                    .facts
                    .manifests
                    .iter()
                    .find(|manifest| manifest.ecosystem == "java")
                    .map(|manifest| manifest.path.clone());
                attach_scope(
                    &mut drafts,
                    workspace_id,
                    &dir,
                    &runner,
                    &dir,
                    manifest.as_deref(),
                    Some("manifest"),
                    manifest.clone().into_iter().collect(),
                    "manifest".into(),
                );
            }
        }

        let go_tests = has_uncovered_runner_tests(
            &drafts[&dir].scopes,
            &enumeration.files,
            &dir,
            "go-test",
            &allowed_override_paths,
        );
        if go_tests {
            let manifest = drafts[&dir]
                .facts
                .manifests
                .iter()
                .find(|manifest| manifest.ecosystem == "go")
                .map(|manifest| manifest.path.clone());
            attach_scope(
                &mut drafts,
                workspace_id,
                &dir,
                "go-test",
                &dir,
                manifest.as_deref(),
                Some("manifest"),
                manifest.clone().into_iter().collect(),
                "manifest".into(),
            );
        }

        if !drafts[&dir].facts.dotnet_test_runners.is_empty()
            && has_uncovered_runner_tests(
                &drafts[&dir].scopes,
                &enumeration.files,
                &dir,
                "dotnet-test",
                &allowed_override_paths,
            )
        {
            let manifest = drafts[&dir]
                .facts
                .manifests
                .iter()
                .find(|manifest| manifest.ecosystem == "dotnet")
                .map(|manifest| manifest.path.clone());
            attach_scope(
                &mut drafts,
                workspace_id,
                &dir,
                "dotnet-test",
                &dir,
                manifest.as_deref(),
                Some("manifest"),
                manifest.clone().into_iter().collect(),
                "manifest".into(),
            );
        }

        if drafts[&dir].facts.languages.contains("Rust")
            && has_uncovered_runner_tests(
                &drafts[&dir].scopes,
                &enumeration.files,
                &dir,
                "cargo-test",
                &allowed_override_paths,
            )
        {
            let manifest = drafts[&dir]
                .facts
                .manifests
                .iter()
                .find(|manifest| manifest.ecosystem == "rust")
                .map(|manifest| manifest.path.clone());
            attach_scope(
                &mut drafts,
                workspace_id,
                &dir,
                "cargo-test",
                &dir,
                manifest.as_deref(),
                Some("manifest"),
                manifest.clone().into_iter().collect(),
                "manifest".into(),
            );
        }
    }

    // Compute static candidate test paths and file counts. These are discovery
    // hints only; native resolution stores the effective values separately.
    let files_snapshot = enumeration.files.clone();
    for draft in drafts.values_mut() {
        let mut scope_evidence: Vec<(String, String)> = Vec::new();
        for scope in &mut draft.scopes {
            let mut dirs = BTreeSet::new();
            let mut count = 0usize;
            for file in &files_snapshot {
                if manifests::is_fixture_like_path(file) {
                    continue;
                }
                if !path_under(file, &scope.root) {
                    continue;
                }
                if !test_file_matches(&scope.runner, file) {
                    continue;
                }
                count += 1;
                if dirs.len() < MAX_TEST_PATHS {
                    dirs.insert(manifests::parent_dir(file));
                }
            }
            scope.test_file_count = count;
            scope.test_paths = dirs.into_iter().collect();
            let mut data_roots = Vec::new();
            for candidate in [
                "test_data/test_cases",
                "test_data",
                "data",
                "testdata",
                "fixtures",
            ] {
                let data_root = files::join_rel(&scope.root, candidate);
                let has_data = files_snapshot.iter().any(|file| {
                    path_under(file, &data_root)
                        && (file.to_ascii_lowercase().ends_with(".yaml")
                            || file.to_ascii_lowercase().ends_with(".yml")
                            || file.to_ascii_lowercase().ends_with(".json"))
                });
                if has_data {
                    data_roots.push(data_root);
                }
            }
            scope.data_roots = data_roots;
            if let Some(config) = &scope.config_path {
                scope_evidence.push((
                    config.clone(),
                    format!("{} configuration root", scope.runner),
                ));
            }
            if count > 0 {
                scope_evidence.push((
                    scope.root.clone(),
                    format!("{} test files ({count})", scope.runner),
                ));
            }
        }
        for (file, signal) in scope_evidence {
            draft.evidence(&file, signal, 0.15);
        }
    }

    // Language/stack/file statistics and source-import side hints.
    for draft in drafts.values_mut() {
        apply_file_language_stats(draft, &enumeration.files);
        for scope in &draft.scopes {
            if let Some(stack) = runner_stack(&scope.runner) {
                draft.stacks.insert(stack.to_string());
            }
            if matches!(scope.runner.as_str(), "playwright" | "cypress") {
                draft.facts.test_target_sides.insert(Side::Frontend);
            }
        }
        if draft.facts.sides.is_empty() {
            infer_source_sides(draft, &canonical, &enumeration.files);
        }
    }

    // Re-apply component overrides before classification: a user label wins
    // over automatic detection, and does not grant write/run permissions.
    for draft in drafts.values_mut() {
        if draft.override_component.is_some() {
            draft.evidence(
                "autotest.toml",
                format!("component override {}", draft.dir),
                0.4,
            );
        }
    }

    options.report("classifying", Some(78), "组件与作用域分类中");
    options.check()?;
    let mut components: Vec<Component> = Vec::new();
    for (index, draft) in drafts.values().enumerate() {
        if index % 64 == 0 {
            options.check()?;
        }
        components.push(build_component(
            draft,
            workspace_id,
            &canonical,
            workspace_name,
            &overrides,
            &enumeration,
        ));
    }
    options.report("finalizing", Some(92), "整理扫描结果");
    options.check()?;

    // Missing directories are retained with stable IDs and history.
    if let Some(previous) = previous {
        for old in &previous.components {
            if components.iter().any(|component| component.path == old.path) {
                continue;
            }
            let exists = if old.path == "." {
                canonical.is_dir()
            } else {
                canonical.join(&old.path).is_dir()
            };
            if !exists {
                let mut missing = old.clone();
                missing.status = ItemStatus::Missing;
                for scope in &mut missing.test_scopes {
                    scope.status = ItemStatus::Missing;
                }
                components.push(missing);
            }
        }
    }
    components.sort_by(|left, right| left.path.cmp(&right.path).then(left.id.cmp(&right.id)));

    let stats = ScanStats {
        files: enumeration.files.len(),
        dirs: enumeration.dirs,
        truncated: enumeration.truncated,
        scan_duration_ms: started.elapsed().as_millis() as u64,
    };
    if stats.truncated {
        warnings.push(WorkspaceWarning {
            code: "scan_truncated".into(),
            message: "扫描结果被截断，组件/作用域可能不完整；请缩小工作区或提高扫描限制。".into(),
            path: None,
        });
    }

    let root_display = manifests::display_root(&canonical);
    options.report("done", Some(100), "扫描完成");
    Ok(ScanOutcome {
        root: root_display.clone(),
        scan_root: root_display,
        git_root: enumeration
            .git_root
            .as_ref()
            .map(|path| manifests::display_root(path)),
        git_kind: enumeration.git_kind,
        env_root: overrides
            .workspace
            .env_root
            .clone()
            .filter(|value| !value.is_empty())
            .unwrap_or_else(|| ".".into()),
        components,
        warnings,
        stats,
    })
}

fn build_component(
    draft: &Draft,
    workspace_id: &str,
    root: &Path,
    workspace_name: &str,
    overrides: &ProjectOverrides,
    enumeration: &FileEnumeration,
) -> Component {
    let component_id = component_id(workspace_id, &draft.dir);
    let mut scopes = draft.scopes.clone();
    let mut scope_overrides = Vec::new();
    for scope in &mut scopes {
        if let Some(scope_override) = scope_override_for(overrides, scope) {
            apply_scope_override(scope, scope_override, root);
            scope_overrides.push(scope_override.clone());
        }
    }

    let file_paths: Vec<&String> = enumeration
        .files
        .iter()
        .filter(|file| path_under(file, &draft.dir))
        .collect();
    let mut source_files = 0usize;
    let mut test_files = 0usize;
    for file in &file_paths {
        if is_any_test_file(file) {
            test_files += 1;
        } else if is_source_file(file) && !is_test_area(file) {
            source_files += 1;
        }
    }

    let mut sides: BTreeSet<Side> = BTreeSet::new();
    let mut role = if draft.facts.container {
        Role::Container
    } else if draft.facts.test_framework_likely {
        Role::TestFramework
    } else {
        let source_business = !draft.source_sides.is_empty()
            && !test_name_hint(draft)
            && (scopes.is_empty() || source_files > test_files);
        let business = !draft.facts.sides.is_empty()
            || source_business
            || draft.facts.production_entry;
        if business {
            Role::Business
        } else if draft.generated || !scopes.is_empty() {
            let test_heavy = test_files > 0 && test_files >= source_files;
            let hint = test_name_hint(draft);
            let only_test_dependencies = !draft.facts.prod_dependencies.is_empty()
                && draft
                    .facts
                    .prod_dependencies
                    .iter()
                    .all(|dependency| is_test_tool(dependency));
            if draft.generated || test_heavy || hint || only_test_dependencies {
                Role::TestProject
            } else if draft.facts.library_shaped || source_files > 0 {
                Role::Shared
            } else {
                Role::Unknown
            }
        } else if is_infrastructure_path(&draft.dir) {
            Role::Infra
        } else if draft.facts.library_shaped || source_files > 0 {
            Role::Shared
        } else {
            Role::Unknown
        }
    };

    if let Some(forced) = draft.forced_role {
        if role == Role::Unknown || role == Role::Shared || role == Role::TestProject {
            role = forced;
        }
    }

    match role {
        Role::Business => {
            sides.extend(draft.facts.sides.iter().copied());
            sides.extend(draft.source_sides.iter().copied());
        }
        Role::TestProject => {
            sides.extend(draft.facts.test_target_sides.iter().copied());
            sides.extend(draft.facts.sides.iter().copied());
        }
        Role::TestFramework => {
            if sides.is_empty() {
                sides.insert(Side::Shared);
            }
        }
        Role::Shared => {
            sides.insert(Side::Shared);
        }
        Role::Container | Role::Infra => {}
        Role::Unknown => {
            sides.insert(Side::Unknown);
        }
    }
    normalize_sides(&mut sides, &role);

    let mut languages = draft.languages.clone();
    languages.extend(draft.facts.languages.iter().cloned());
    let mut stacks = draft.stacks.clone();
    stacks.extend(draft.facts.stacks.iter().cloned());
    for scope in &scopes {
        if let Some(stack) = runner_stack(&scope.runner) {
            stacks.insert(stack.to_string());
        }
    }

    let mut evidence = draft.evidence.clone();
    if draft.generated {
        evidence.push(Evidence {
            file: draft.dir.clone(),
            signal: "test project inferred from runner configuration/tests".into(),
            weight: 0.35,
        });
    }
    if evidence.is_empty() {
        for manifest in &draft.facts.manifests {
            evidence.push(Evidence {
                file: manifest.path.clone(),
                signal: "package/build manifest".into(),
                weight: 0.25,
            });
        }
    }
    // Deduplicate evidence while keeping the strongest first.
    evidence.sort_by(|left, right| {
        right
            .weight
            .partial_cmp(&left.weight)
            .unwrap_or(std::cmp::Ordering::Equal)
    });
    evidence.truncate(20);

    let mut confidence = if draft.generated { 0.6 } else { 0.42 };
    if !draft.facts.manifests.is_empty() {
        confidence += 0.18;
    }
    confidence += (evidence.len().min(8) as f64) * 0.025;
    if !sides.is_empty() && !sides.contains(&Side::Unknown) {
        confidence += 0.1;
    }
    if !scopes.is_empty() {
        confidence += 0.05;
    }
    if role == Role::Unknown {
        confidence -= 0.1;
    }
    confidence = confidence.clamp(0.3, 0.98);

    let name = component_display_name(draft, root, workspace_name);
    let package_name = draft.facts.package_name.clone();
    let mut component = Component {
        id: component_id,
        name,
        path: draft.dir.clone(),
        role,
        sides: sides.into_iter().collect(),
        languages: languages.into_iter().collect(),
        stacks: stacks.into_iter().collect(),
        manifests: draft.facts.manifests.clone(),
        vcs: vcs_for(draft, root, enumeration),
        test_scopes: scopes,
        confidence: (confidence * 100.0).round() / 100.0,
        evidence,
        status: ItemStatus::Present,
        override_source: false,
        package_name,
        version: draft.facts.version.clone(),
    };

    if let Some(scope_override) = scope_overrides.first() {
        component.evidence.push(Evidence {
            file: "autotest.toml".into(),
            signal: format!("scope override {}", scope_override.path),
            weight: 0.4,
        });
    }

    if let Some(component_override) = &draft.override_component {
        component.override_source = true;
        if let Some(role) = component_override.role {
            component.role = role;
        }
        if let Some(override_sides) = &component_override.sides {
            let mut set: BTreeSet<Side> = override_sides.iter().copied().collect();
            if set.is_empty() {
                set.insert(Side::Unknown);
            }
            component.sides = normalize_side_list(set, component.role);
        }
        component.evidence.push(Evidence {
            file: "autotest.toml".into(),
            signal: "component label override".into(),
            weight: 0.5,
        });
        component.confidence = 0.99;
    }

    component
}

fn scope_override_for<'a>(
    overrides: &'a ProjectOverrides,
    scope: &TestScope,
) -> Option<&'a ScopeOverride> {
    overrides.scopes.iter().find(|scope_override| {
        scope_override.path == scope.root
            && scope_override
                .runner
                .as_deref()
                .map(|runner| runner.eq_ignore_ascii_case(&scope.runner))
                .unwrap_or(true)
    })
}

fn apply_scope_override(scope: &mut TestScope, scope_override: &ScopeOverride, root: &Path) {
    scope.override_source = true;
    if !scope_override.data_roots.is_empty() {
        scope.data_roots = scope_override.data_roots.clone();
    }
    if !scope_override.code_roots.is_empty() {
        scope.code_roots = scope_override.code_roots.clone();
    }
    if !scope_override.external_paths.is_empty() {
        scope.external_paths = scope_override.external_paths.clone();
    }
    if !scope_override.variants.is_empty() {
        scope.variants = scope_override
            .variants
            .iter()
            .map(|variant| ScopeVariant {
                id: variant.id.clone(),
                args: variant.args.clone(),
                env: variant.env.clone(),
            })
            .collect();
    }
    if scope_override.command.is_some() {
        scope.command = scope_override.command.clone();
    }
    if scope_override.allow_code_edits {
        scope.allow_code_edits = true;
    }
    let _ = root;
}

fn component_id(workspace_id: &str, dir: &str) -> String {
    // The same stable derivation as V5State, duplicated here without requiring
    // a state instance during pure static scanning.
    stable_id("cmp", &format!("{workspace_id}\0{dir}"))
}

fn scope_id(component_id: &str, runner: &str, root: &str, identity: &str) -> String {
    stable_id("scope", &format!("{component_id}\0{runner}\0{root}\0{identity}"))
}

fn stable_id(prefix: &str, input: &str) -> String {
    use sha2::{Digest, Sha256};
    let digest = Sha256::digest(input.as_bytes());
    let hex: String = digest
        .iter()
        .take(8)
        .map(|byte| format!("{byte:02x}"))
        .collect();
    format!("{prefix}-{hex}")
}

fn ensure_generated_component(
    drafts: &mut BTreeMap<String, Draft>,
    workspace_id: &str,
    workspace_name: &str,
    root: &Path,
    dir: &str,
    runner: &str,
    _reason: &str,
) -> String {
    if drafts.contains_key(dir) {
        return dir.to_string();
    }
    let mut facts = ManifestFacts::new(dir);
    apply_runner_facts(&mut facts, runner);
    let mut draft = Draft::new(dir, facts);
    draft.generated = true;
    draft.forced_role = Some(Role::TestProject);
    draft.evidence(
        dir,
        format!("{runner} test project inferred from configuration/tests"),
        0.45,
    );
    let _ = (workspace_id, workspace_name, root);
    drafts.insert(dir.to_string(), draft);
    dir.to_string()
}

fn apply_runner_facts(facts: &mut ManifestFacts, runner: &str) {
    match runner {
        "pytest" => {
            facts.languages.insert("Python".into());
            facts.has_pytest = true;
            facts.stacks.insert("pytest".into());
        }
        "playwright" => {
            facts.languages.insert("JavaScript".into());
            facts.node_frameworks.insert("playwright".into());
            facts.test_target_sides.insert(Side::Frontend);
            facts.stacks.insert("Playwright".into());
        }
        "cypress" => {
            facts.languages.insert("JavaScript".into());
            facts.node_frameworks.insert("cypress".into());
            facts.test_target_sides.insert(Side::Frontend);
            facts.stacks.insert("Cypress".into());
        }
        "jest" => {
            facts.languages.insert("JavaScript".into());
            facts.node_frameworks.insert("jest".into());
            facts.stacks.insert("Jest".into());
        }
        "vitest" => {
            facts.languages.insert("JavaScript".into());
            facts.node_frameworks.insert("vitest".into());
            facts.stacks.insert("Vitest".into());
        }
        "junit" | "testng" => {
            facts.languages.insert("Java".into());
            facts.java_test_runners.insert(runner.into());
            facts.stacks.insert(if runner == "junit" {
                "JUnit".into()
            } else {
                "TestNG".into()
            });
        }
        "go-test" => {
            facts.languages.insert("Go".into());
            facts.stacks.insert("Go test".into());
        }
        "dotnet-test" => {
            facts.languages.insert("C#".into());
            facts.dotnet_test_runners.insert("dotnet-test".into());
            facts.stacks.insert(".NET test".into());
        }
        "cargo-test" => {
            facts.languages.insert("Rust".into());
            facts.stacks.insert("Cargo test".into());
        }
        _ => {}
    }
}

fn attach_scope(
    drafts: &mut BTreeMap<String, Draft>,
    workspace_id: &str,
    owner_dir: &str,
    runner: &str,
    scope_root: &str,
    config_path: Option<&str>,
    config_kind: Option<&str>,
    config_files: Vec<String>,
    identity: String,
) {
    let Some(draft) = drafts.get_mut(owner_dir) else {
        return;
    };
    if draft
        .scopes
        .iter()
        .any(|scope| scope.runner == runner && scope.root == scope_root)
    {
        return;
    }
    if draft.generated {
        apply_runner_facts(&mut draft.facts, runner);
    }
    let id_component = component_id(workspace_id, owner_dir);
    let id = scope_id(&id_component, runner, scope_root, &identity);
    let supported = runner == "pytest";
    let unsupported_reason = if supported {
        None
    } else {
        Some("首期只内置 pytest 适配器；该框架已识别，暂不支持配置解析、用例管理和运行。".into())
    };
    let name = if scope_root == "." {
        runner.to_string()
    } else {
        format!("{runner} · {scope_root}")
    };
    let mut config_files = config_files;
    if let Some(config) = config_path {
        if !config_files.iter().any(|file| file == config) {
            config_files.push(config.to_string());
        }
        draft.evidence(config, format!("{runner} configuration root"), 0.2);
    }
    config_files.sort();
    config_files.dedup();
    draft.scopes.push(TestScope {
        id,
        component_id: id_component,
        status: ItemStatus::Present,
        name,
        runner: runner.to_string(),
        root: scope_root.to_string(),
        config_path: config_path.map(str::to_string),
        config_kind: config_kind.map(str::to_string),
        config_files,
        test_paths: Vec::new(),
        test_file_count: 0,
        supported,
        unsupported_reason,
        data_roots: Vec::new(),
        code_roots: Vec::new(),
        external_paths: Vec::new(),
        variants: Vec::new(),
        command: None,
        allow_code_edits: false,
        override_source: false,
    });
}

fn discover_runner_configs(
    root: &Path,
    files: &[String],
    drafts: &BTreeMap<String, Draft>,
    allowed_override_paths: &BTreeSet<String>,
) -> BTreeMap<(String, String), ScopeCandidate> {
    let mut builds: BTreeMap<(String, String), CandidateBuild> = BTreeMap::new();
    for file in files {
        if manifests::is_fixture_like_path(file)
            && !path_allowed_by_overrides(file, allowed_override_paths)
        {
            continue;
        }
        let name = manifests::file_name(file);
        let lower = name.to_ascii_lowercase();
        let dir = manifests::parent_dir(file);
        if lower == "pytest.ini" {
            add_config(&mut builds, "pytest", &dir, file, "ini", 0);
        } else if lower == "pyproject.toml" {
            if file_contains(root, file, "[tool.pytest.ini_options]") {
                add_config(&mut builds, "pytest", &dir, file, "pyproject", 1);
            }
        } else if lower == "tox.ini" {
            if file_has_ini_section(root, file, "pytest") {
                add_config(&mut builds, "pytest", &dir, file, "tox", 2);
            }
        } else if lower == "setup.cfg" {
            if file_contains(root, file, "[tool:pytest]") || file_contains(root, file, "[pytest]") {
                add_config(&mut builds, "pytest", &dir, file, "setup.cfg", 3);
            }
        } else if lower.starts_with("playwright.config.") {
            add_config(&mut builds, "playwright", &dir, file, "playwright", 0);
        } else if lower.starts_with("vitest.config.") || lower.starts_with("vitest.workspace.") {
            add_config(&mut builds, "vitest", &dir, file, "vitest", 0);
        } else if lower.starts_with("jest.config.") {
            add_config(&mut builds, "jest", &dir, file, "jest", 0);
        } else if lower.starts_with("cypress.config.") {
            add_config(&mut builds, "cypress", &dir, file, "cypress", 0);
        }
    }

    // `conftest.py` is a configuration input, not an independent root when a
    // pytest config already exists. Attach it to the deepest matching root.
    for file in files {
        if manifests::file_name(file) != "conftest.py" {
            continue;
        }
        let dir = manifests::parent_dir(file);
        let target = builds
            .keys()
            .filter(|(runner, root)| runner == "pytest" && path_under(&dir, root))
            .max_by_key(|(_, root)| root.len())
            .cloned();
        if let Some(key) = target {
            if let Some(build) = builds.get_mut(&key) {
                build.config_files.insert(file.clone());
            }
        }
    }

    let mut candidates = BTreeMap::new();
    for ((runner, root_dir), build) in builds {
        let mut configs = build.configs;
        configs.sort_by(|left, right| left.0.cmp(&right.0).then(left.1.cmp(&right.1)));
        let (config_path, config_kind) = configs
            .first()
            .map(|(_, path, kind)| (Some(path.clone()), Some(kind.clone())))
            .unwrap_or((None, None));
        let identity = config_path
            .clone()
            .unwrap_or_else(|| format!("{runner}@root"));
        candidates.insert(
            (runner.clone(), root_dir.clone()),
            ScopeCandidate {
                runner,
                root: root_dir,
                config_path,
                config_kind,
                config_files: build.config_files.into_iter().collect(),
                identity,
            },
        );
    }
    let _ = drafts;
    candidates
}

fn add_config(
    builds: &mut BTreeMap<(String, String), CandidateBuild>,
    runner: &str,
    dir: &str,
    file: &str,
    kind: &str,
    priority: u8,
) {
    let build = builds
        .entry((runner.to_string(), dir.to_string()))
        .or_default();
    build
        .configs
        .push((priority, file.to_string(), kind.to_string()));
    build.config_files.insert(file.to_string());
}

fn file_contains(root: &Path, relative: &str, needle: &str) -> bool {
    read_limited(root, relative)
        .map(|text| text.contains(needle))
        .unwrap_or(false)
}

fn file_has_ini_section(root: &Path, relative: &str, section: &str) -> bool {
    let needle = format!("[{section}]");
    read_limited(root, relative)
        .map(|text| {
            text.lines()
                .any(|line| line.trim().eq_ignore_ascii_case(&needle))
        })
        .unwrap_or(false)
}

fn read_limited(root: &Path, relative: &str) -> Option<String> {
    let bytes = fs::read(root.join(relative)).ok()?;
    if bytes.len() > MAX_CONFIG_BYTES {
        return None;
    }
    Some(String::from_utf8_lossy(&bytes).into_owned())
}

fn nearest_component_dir(drafts: &BTreeMap<String, Draft>, target: &str) -> Option<String> {
    drafts
        .keys()
        .filter(|dir| path_under(target, dir))
        .max_by_key(|dir| dir.len())
        .cloned()
}

fn count_runner_tests(
    files: &[String],
    root: &str,
    runner: &str,
    allowed_override_paths: &BTreeSet<String>,
) -> usize {
    files
        .iter()
        .filter(|file| {
            !(manifests::is_fixture_like_path(file)
                && !path_allowed_by_overrides(file, allowed_override_paths))
                && path_under(file, root)
                && test_file_matches(runner, file)
        })
        .count()
}

fn has_uncovered_runner_tests(
    scopes: &[TestScope],
    files: &[String],
    component_dir: &str,
    runner: &str,
    allowed_override_paths: &BTreeSet<String>,
) -> bool {
    files.iter().any(|file| {
        if manifests::is_fixture_like_path(file)
            && !path_allowed_by_overrides(file, allowed_override_paths)
        {
            return false;
        }
        if !path_under(file, component_dir) || !test_file_matches(runner, file) {
            return false;
        }
        !scopes.iter().any(|scope| {
            scope.runner == runner && path_under(file, &scope.root)
        })
    })
}

fn find_conftest(files: &[String], component_dir: &str) -> Option<String> {
    files
        .iter()
        .filter(|file| {
            manifests::file_name(file) == "conftest.py"
                && path_under(file, component_dir)
                && !manifests::is_fixture_like_path(file)
        })
        .min_by_key(|file| file.matches('/').count())
        .cloned()
}

fn apply_file_language_stats(draft: &mut Draft, files: &[String]) {
    for file in files {
        if !path_under(file, &draft.dir) {
            continue;
        }
        if let Some(language) = language_of(file) {
            draft.languages.insert(language.to_string());
        }
    }
    for language in &draft.facts.languages {
        draft.languages.insert(language.clone());
    }
    draft.stacks.extend(draft.facts.stacks.iter().cloned());
}

fn language_of(file: &str) -> Option<&'static str> {
    let lower = file.to_ascii_lowercase();
    if lower.ends_with(".tsx") || lower.ends_with(".ts") || lower.ends_with(".mts") || lower.ends_with(".cts") {
        Some("TypeScript")
    } else if lower.ends_with(".jsx") || lower.ends_with(".js") || lower.ends_with(".mjs") || lower.ends_with(".cjs") {
        Some("JavaScript")
    } else if lower.ends_with(".py") {
        Some("Python")
    } else if lower.ends_with(".java") {
        Some("Java")
    } else if lower.ends_with(".kt") || lower.ends_with(".kts") {
        Some("Kotlin")
    } else if lower.ends_with(".go") {
        Some("Go")
    } else if lower.ends_with(".rs") {
        Some("Rust")
    } else if lower.ends_with(".cs") {
        Some("C#")
    } else if lower.ends_with(".vue") || lower.ends_with(".svelte") {
        Some("JavaScript")
    } else if lower.ends_with(".rb") {
        Some("Ruby")
    } else if lower.ends_with(".php") {
        Some("PHP")
    } else if lower.ends_with(".swift") {
        Some("Swift")
    } else if lower.ends_with(".dart") {
        Some("Dart")
    } else {
        None
    }
}

fn infer_source_sides(draft: &mut Draft, root: &Path, files: &[String]) {
    let mut checked = 0usize;
    let mut found_sides = BTreeSet::new();
    let mut side_evidence: Vec<(String, String)> = Vec::new();
    for file in files {
        if checked >= MAX_SOURCE_HINT_FILES {
            break;
        }
        if !path_under(file, &draft.dir) || is_any_test_file(file) || is_test_area(file) {
            continue;
        }
        if !is_source_file(file) {
            continue;
        }
        let Some(language) = language_of(file) else {
            continue;
        };
        let bytes = match fs::read(root.join(file)) {
            Ok(bytes) => bytes,
            Err(_) => continue,
        };
        checked += 1;
        let limit = bytes.len().min(MAX_SOURCE_HINT_BYTES);
        let text = String::from_utf8_lossy(&bytes[..limit]).to_ascii_lowercase();
        match language {
            "JavaScript" | "TypeScript" => {
                if ["from \"react\"", "from 'react'", "from \"vue\"", "from \"svelte\"", "from \"next"]
                    .iter()
                    .any(|needle| text.contains(needle))
                {
                    found_sides.insert(Side::Frontend);
                    side_evidence.push((file.clone(), "frontend framework import".into()));
                }
                if ["from \"express\"", "from 'express'", "from \"fastify\"", "from \"@nestjs/core\""]
                    .iter()
                    .any(|needle| text.contains(needle))
                {
                    found_sides.insert(Side::Backend);
                    side_evidence.push((file.clone(), "backend framework import".into()));
                }
            }
            "Python" => {
                if ["fastapi", "flask", "django", "starlette", "litestar"]
                    .iter()
                    .any(|needle| text.contains(needle))
                {
                    found_sides.insert(Side::Backend);
                    side_evidence.push((file.clone(), "backend framework import".into()));
                }
                if text.contains("streamlit") || text.contains("gradio") {
                    found_sides.insert(Side::Frontend);
                    side_evidence.push((file.clone(), "frontend framework import".into()));
                }
            }
            "Go" => {
                if ["net/http", "gin-gonic/gin", "labstack/echo", "gofiber/fiber"]
                    .iter()
                    .any(|needle| text.contains(needle))
                {
                    found_sides.insert(Side::Backend);
                    side_evidence.push((file.clone(), "Go server import".into()));
                }
            }
            "Java" | "Kotlin" => {
                if ["springframework", "jakarta.ws.rs", "io.quarkus", "io.micronaut"]
                    .iter()
                    .any(|needle| text.contains(needle))
                {
                    found_sides.insert(Side::Backend);
                    side_evidence.push((file.clone(), "JVM server import".into()));
                }
            }
            "Rust" => {
                if ["actix_web", "axum", "rocket", "tauri"]
                    .iter()
                    .any(|needle| text.contains(needle))
                {
                    if text.contains("tauri") {
                        found_sides.insert(Side::Desktop);
                    } else {
                        found_sides.insert(Side::Backend);
                    }
                    side_evidence.push((file.clone(), "Rust server/desktop import".into()));
                }
            }
            _ => {}
        }
    }
    draft.source_sides.extend(found_sides);
    for (file, signal) in side_evidence.into_iter().take(4) {
        draft.evidence(&file, signal, 0.2);
    }
}

fn normalize_sides(sides: &mut BTreeSet<Side>, role: &Role) {
    if matches!(role, Role::Container | Role::Infra) {
        sides.clear();
        return;
    }
    if sides.contains(&Side::Fullstack) {
        sides.remove(&Side::Frontend);
        sides.remove(&Side::Backend);
    } else if sides.contains(&Side::Frontend) && sides.contains(&Side::Backend) {
        sides.remove(&Side::Frontend);
        sides.remove(&Side::Backend);
        sides.insert(Side::Fullstack);
    }
    if sides.len() > 1 {
        sides.remove(&Side::Unknown);
    }
    if sides.is_empty() {
        sides.insert(Side::Unknown);
    }
}

fn normalize_side_list(mut sides: BTreeSet<Side>, role: Role) -> Vec<Side> {
    normalize_sides(&mut sides, &role);
    sides.into_iter().collect()
}

fn runner_stack(runner: &str) -> Option<&'static str> {
    match runner {
        "pytest" => Some("pytest"),
        "playwright" => Some("Playwright"),
        "cypress" => Some("Cypress"),
        "jest" => Some("Jest"),
        "vitest" => Some("Vitest"),
        "junit" => Some("JUnit"),
        "testng" => Some("TestNG"),
        "go-test" => Some("Go test"),
        "dotnet-test" => Some(".NET test"),
        "cargo-test" => Some("Cargo test"),
        _ => None,
    }
}

fn component_display_name(draft: &Draft, root: &Path, workspace_name: &str) -> String {
    if let Some(name) = draft.facts.package_name.as_ref().filter(|name| !name.trim().is_empty()) {
        return name.clone();
    }
    if draft.dir == "." {
        return root
            .file_name()
            .map(|name| name.to_string_lossy().into_owned())
            .unwrap_or_else(|| workspace_name.to_string());
    }
    draft
        .dir
        .rsplit('/')
        .next()
        .unwrap_or(&draft.dir)
        .to_string()
}

fn vcs_for(draft: &Draft, _root: &Path, enumeration: &FileEnumeration) -> super::model::VcsInfo {
    let root = if draft.dir == "." {
        "."
    } else {
        draft.dir.as_str()
    };
    let mut best: Option<(String, GitKind)> = None;
    for (repo, kind) in &enumeration.git_repos {
        let relative = files::relative_dir(
            // `_root` is the canonical scan root; for submodule discovery the
            // enumeration stores absolute repository paths.
            _root,
            repo,
        );
        let matches = if root == "." {
            relative == "."
        } else {
            relative == "." || path_under(root, &relative)
        };
        if matches {
            if best
                .as_ref()
                .map(|(current, _)| relative.len() > current.len())
                .unwrap_or(true)
            {
                best = Some((relative, *kind));
            }
        }
    }
    match best {
        Some((root, kind)) => super::model::VcsInfo { root, kind },
        None => super::model::VcsInfo::default(),
    }
}

fn test_name_hint(draft: &Draft) -> bool {
    const HINTS: &[&str] = &["test", "tests", "qa", "e2e", "automation", "integration"];
    let name = draft
        .facts
        .package_name
        .as_deref()
        .unwrap_or("")
        .to_ascii_lowercase();
    if HINTS.iter().any(|hint| name.split(['-', '_', '/']).any(|part| part == *hint)) {
        return true;
    }
    draft
        .dir
        .to_ascii_lowercase()
        .split('/')
        .any(|part| HINTS.iter().any(|hint| part == *hint))
}

fn is_test_tool(dependency: &str) -> bool {
    const TOOLS: &[&str] = &[
        "pytest",
        "pytest-asyncio",
        "pytest-cov",
        "pytest-playwright",
        "pytest-mock",
        "playwright",
        "@playwright/test",
        "cypress",
        "jest",
        "@jest/core",
        "vitest",
        "coverage",
        "selenium",
    ];
    TOOLS
        .iter()
        .any(|tool| dependency == *tool || dependency.starts_with(&format!("{tool}-")))
}

fn is_infrastructure_path(path: &str) -> bool {
    const SEGMENTS: &[&str] = &[
        ".github",
        "infra",
        "infrastructure",
        "deploy",
        "deployment",
        "ci",
        "ops",
        "docker",
    ];
    path.split('/')
        .any(|segment| SEGMENTS.iter().any(|hint| segment.eq_ignore_ascii_case(hint)))
}

fn is_test_area(path: &str) -> bool {
    path.split('/').any(|segment| {
        matches!(
            segment.to_ascii_lowercase().as_str(),
            "tests" | "test" | "__tests__" | "spec" | "specs" | "e2e" | "integration"
        )
    })
}

fn is_source_file(path: &str) -> bool {
    let lower = path.to_ascii_lowercase();
    [
        ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte",
        ".java", ".kt", ".kts", ".go", ".rs", ".cs", ".rb", ".php", ".swift", ".dart", ".c",
        ".cc", ".cpp", ".h", ".hpp",
    ]
    .iter()
    .any(|extension| lower.ends_with(extension))
}

fn is_any_test_file(path: &str) -> bool {
    [
        "pytest",
        "playwright",
        "cypress",
        "jest",
        "vitest",
        "junit",
        "testng",
        "go-test",
        "dotnet-test",
        "cargo-test",
    ]
    .iter()
    .any(|runner| test_file_matches(runner, path))
}

fn test_file_matches(runner: &str, path: &str) -> bool {
    match runner {
        "pytest" => pytest_test_file(path),
        "playwright" | "cypress" | "jest" | "vitest" => node_test_file(path),
        "junit" | "testng" => java_test_file(path),
        "go-test" => path.ends_with("_test.go"),
        "dotnet-test" => dotnet_test_file(path),
        "cargo-test" => {
            path.ends_with(".rs")
                && path
                    .split('/')
                    .any(|segment| segment.eq_ignore_ascii_case("tests"))
        }
        _ => false,
    }
}

fn pytest_test_file(path: &str) -> bool {
    let name = manifests::file_name(path);
    path.ends_with(".py") && (name.starts_with("test_") || name.ends_with("_test.py"))
}

fn node_test_file(path: &str) -> bool {
    let lower = path.to_ascii_lowercase();
    let name = manifests::file_name(path);
    let test_extension = [
        ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts",
    ]
    .iter()
    .any(|extension| lower.ends_with(extension));
    test_extension
        && (name.contains(".test.") || name.contains(".spec.") || is_test_area(path))
}

fn java_test_file(path: &str) -> bool {
    let stem = manifests::file_stem(path);
    let lower = stem.to_ascii_lowercase();
    (path.ends_with(".java") || path.ends_with(".kt"))
        && (lower.ends_with("test") || lower.ends_with("tests") || lower.ends_with("it"))
}

fn dotnet_test_file(path: &str) -> bool {
    let stem = manifests::file_stem(path).to_ascii_lowercase();
    path.ends_with(".cs")
        && (stem.ends_with("test")
            || stem.ends_with("tests")
            || is_test_area(path))
}

fn orphan_test_root(file: &str) -> String {
    let dir = manifests::parent_dir(file);
    let segments: Vec<&str> = dir.split('/').collect();
    for (index, segment) in segments.iter().enumerate() {
        if matches!(
            segment.to_ascii_lowercase().as_str(),
            "tests" | "test" | "__tests__" | "e2e"
        ) {
            return if index == 0 {
                segment.to_string()
            } else {
                segments[..=index].join("/")
            };
        }
    }
    dir
}

fn override_paths(overrides: &ProjectOverrides) -> BTreeSet<String> {
    let mut paths = BTreeSet::new();
    for component in &overrides.components {
        paths.insert(component.path.clone());
    }
    for scope in &overrides.scopes {
        paths.insert(scope.path.clone());
    }
    paths
}

fn path_allowed_by_overrides(path: &str, allowed: &BTreeSet<String>) -> bool {
    allowed
        .iter()
        .any(|override_path| override_path != "." && path_under(path, override_path))
}

fn component_override_for<'a>(
    overrides: &'a ProjectOverrides,
    dir: &str,
) -> Option<ComponentOverride> {
    overrides
        .components
        .iter()
        .find(|component| component.path == dir)
        .cloned()
}

fn path_under(path: &str, dir: &str) -> bool {
    if dir == "." {
        return true;
    }
    path == dir || path.starts_with(&format!("{dir}/"))
}

fn normalize_absolute(path: &Path) -> PathBuf {
    let text = path.to_string_lossy();
    if let Some(rest) = text.strip_prefix(r"\\?\") {
        return PathBuf::from(rest);
    }
    path.to_path_buf()
}

#[cfg(test)]
mod tests {
    use super::*;
    use super::super::state::V5State;
    use crate::v5::model::SCANNER_VERSION;
    use std::sync::atomic::{AtomicU64, Ordering};
    use std::time::{SystemTime, UNIX_EPOCH};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_root(label: &str) -> PathBuf {
        let root = std::env::temp_dir().join(format!(
            "autotest-v5-scan-{label}-{}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst),
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map(|duration| duration.as_nanos())
                .unwrap_or(0)
        ));
        fs::create_dir_all(&root).expect("root");
        root
    }

    fn write(root: &Path, relative: &str, text: &str) {
        let path = root.join(relative);
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).expect("parent");
        }
        fs::write(path, text).expect("write");
    }

    fn scan(root: &Path) -> ScanOutcome {
        scan_workspace("ws-test", root, "test", None, &ScanOptions::default()).expect("scan")
    }

    #[test]
    fn monorepo_root_is_a_container_and_packages_are_components() {
        let root = temp_root("mono");
        write(
            &root,
            "package.json",
            r#"{"name":"mono","private":true,"workspaces":["apps/*","packages/*"]}"#,
        );
        write(
            &root,
            "apps/web/package.json",
            r#"{"name":"web","dependencies":{"react":"^19","vite":"^8"},"scripts":{"dev":"vite"}}"#,
        );
        write(
            &root,
            "packages/shared/package.json",
            r#"{"name":"shared","main":"index.js","dependencies":{"zod":"^4"}}"#,
        );
        write(&root, "packages/shared/index.js", "export const x = 1\n");
        write(&root, "apps/web/src/main.tsx", "import React from 'react'\n");
        let outcome = scan(&root);
        assert_eq!(outcome.components.len(), 3);
        let root_component = outcome
            .components
            .iter()
            .find(|component| component.path == ".")
            .expect("root component");
        assert_eq!(root_component.role, Role::Container);
        assert!(root_component.sides.is_empty());
        let web = outcome
            .components
            .iter()
            .find(|component| component.path == "apps/web")
            .expect("web");
        assert_eq!(web.role, Role::Business);
        assert!(web.sides.contains(&Side::Frontend));
        assert!(web.languages.iter().any(|language| language == "TypeScript"));
        let shared = outcome
            .components
            .iter()
            .find(|component| component.path == "packages/shared")
            .expect("shared");
        assert_eq!(shared.role, Role::Shared);
        assert!(shared.sides.contains(&Side::Shared));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn independent_pytest_project_gets_a_scope_and_is_a_test_project() {
        let root = temp_root("qa");
        write(&root, "qa/e2e/pytest.ini", "[pytest]\ntestpaths = tests\n");
        write(&root, "qa/e2e/tests/test_login.py", "def test_login():\n    pass\n");
        write(&root, "qa/e2e/helpers/pages.py", "class LoginPage:\n    pass\n");
        write(
            &root,
            "qa/e2e/test_data/test_cases/users.yaml",
            "login:\n  - user: alice\n",
        );
        let outcome = scan(&root);
        let qa = outcome
            .components
            .iter()
            .find(|component| component.path == "qa/e2e")
            .expect("qa component");
        assert_eq!(qa.role, Role::TestProject);
        assert_eq!(qa.test_scopes.len(), 1);
        assert_eq!(qa.test_scopes[0].runner, "pytest");
        assert_eq!(qa.test_scopes[0].config_path.as_deref(), Some("qa/e2e/pytest.ini"));
        assert!(qa.test_scopes[0].supported);
        assert_eq!(qa.test_scopes[0].test_file_count, 1);
        assert_eq!(qa.test_scopes[0].test_paths, vec!["qa/e2e/tests"]);
        assert_eq!(
            qa.test_scopes[0].data_roots,
            vec!["qa/e2e/test_data/test_cases", "qa/e2e/test_data"]
        );
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn business_component_keeps_embedded_scope_role() {
        let root = temp_root("embedded");
        write(
            &root,
            "pyproject.toml",
            "[project]\nname = \"api\"\ndependencies = [\"fastapi\", \"pytest\"]\n[tool.pytest.ini_options]\ntestpaths = [\"tests\"]\n",
        );
        write(&root, "app/main.py", "from fastapi import FastAPI\n");
        write(&root, "tests/test_api.py", "def test_api():\n    pass\n");
        let outcome = scan(&root);
        let component = &outcome.components[0];
        assert_eq!(component.path, ".");
        assert_eq!(component.role, Role::Business);
        assert!(component.sides.contains(&Side::Backend));
        assert_eq!(component.test_scopes[0].root, ".");
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn node_runner_without_config_gets_a_package_scope_and_no_fake_support() {
        let root = temp_root("nodeqa");
        write(
            &root,
            "e2e/package.json",
            r#"{"name":"e2e","devDependencies":{"@playwright/test":"^1.50"},"scripts":{"test":"playwright test"}}"#,
        );
        write(&root, "e2e/tests/login.spec.ts", "import { test } from '@playwright/test'\n");
        let outcome = scan(&root);
        let component = &outcome.components[0];
        assert_eq!(component.role, Role::TestProject);
        assert_eq!(component.test_scopes.len(), 1);
        assert_eq!(component.test_scopes[0].runner, "playwright");
        assert!(!component.test_scopes[0].supported);
        assert!(component.test_scopes[0].unsupported_reason.is_some());
        assert!(component.sides.contains(&Side::Frontend));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn fixture_manifests_are_not_components_but_user_overrides_can_promote_them() {
        let root = temp_root("fixtures");
        write(
            &root,
            "fixtures/demo/package.json",
            r#"{"name":"demo-fixture","dependencies":{"react":"^19"}}"#,
        );
        write(
            &root,
            "package.json",
            r#"{"name":"root","dependencies":{"express":"^5"}}"#,
        );
        write(&root, "fixtures/demo/index.js", "export default 1\n");
        let outcome = scan(&root);
        assert!(outcome
            .components
            .iter()
            .all(|component| component.path != "fixtures/demo"));
        write(
            &root,
            "autotest.toml",
            "schemaVersion = 1\n[[components]]\npath = \"fixtures/demo\"\nrole = \"business\"\nsides = [\"frontend\"]\n",
        );
        let outcome = scan(&root);
        let promoted = outcome
            .components
            .iter()
            .find(|component| component.path == "fixtures/demo")
            .expect("promoted fixture component");
        assert_eq!(promoted.role, Role::Business);
        assert!(promoted.override_source);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn missing_directories_are_retained_with_stable_ids() {
        let root = temp_root("missing");
        write(&root, "app/package.json", r#"{"name":"app","dependencies":{"react":"^19"}}"#);
        let first = scan(&root);
        let app_id = first
            .components
            .iter()
            .find(|component| component.path == "app")
            .unwrap()
            .id.clone();
        let previous = Workspace {
            schema_version: 1,
            id: "ws-test".into(),
            name: "test".into(),
            root: manifests::display_root(&root),
            scan_root: manifests::display_root(&root),
            git_root: None,
            git_kind: GitKind::None,
            added_at: "a".into(),
            scanned_at: "b".into(),
            scanner_version: SCANNER_VERSION.into(),
            status: ItemStatus::Present,
            stale: false,
            env_root: ".".into(),
            components: first.components,
            warnings: Vec::new(),
            stats: Default::default(),
        };
        fs::remove_dir_all(root.join("app")).unwrap();
        let second = scan_workspace(
            "ws-test",
            &root,
            "test",
            Some(&previous),
            &ScanOptions::default(),
        )
        .expect("rescan");
        let missing = second
            .components
            .iter()
            .find(|component| component.id == app_id)
            .expect("missing component");
        assert_eq!(missing.status, ItemStatus::Missing);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn component_ids_are_stable_across_rescans() {
        let root = temp_root("stable");
        write(&root, "apps/a/package.json", r#"{"name":"a"}"#);
        let first = scan(&root);
        let second = scan(&root);
        assert_eq!(first.components[0].id, second.components[0].id);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn state_component_and_scope_helpers_agree() {
        let _state = V5State::new(temp_root("state"));
        assert_eq!(
            component_id("ws-test", "apps/a"),
            super::super::state::V5State::new_component_id("ws-test", "apps/a")
        );
        assert_eq!(
            scope_id("cmp-1", "pytest", "qa", "pytest.ini"),
            super::super::state::V5State::new_scope_id("cmp-1", "pytest", "qa", "pytest.ini")
        );
    }

    #[test]
    fn scan_reports_coarse_progress_phases() {
        let root = temp_root("progress");
        write(&root, "package.json", r#"{"name":"demo"}"#);
        write(&root, "src/main.py", "print('ok')\n");
        let phases = std::sync::Arc::new(std::sync::Mutex::new(Vec::<String>::new()));
        let phases_for_callback = std::sync::Arc::clone(&phases);
        let options = ScanOptions {
            progress: Some(std::sync::Arc::new(move |phase, _percent, _message| {
                phases_for_callback
                    .lock()
                    .expect("phases")
                    .push(phase.to_string());
            })),
            ..Default::default()
        };
        scan_workspace("ws-test", &root, "test", None, &options).expect("scan");
        let phases = phases.lock().expect("phases");
        for expected in ["preparing", "files", "manifests", "classifying", "done"] {
            assert!(phases.iter().any(|phase| phase == expected), "{expected} missing");
        }
        let _ = fs::remove_dir_all(&root);
    }
}
