//! Static manifest reading for component discovery.
//!
//! This is deliberately a *hint* layer for the component map, not a runner
//! configuration resolver. It reads bounded manifest files, never imports
//! project modules and never evaluates JavaScript or shell configuration.

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::Path;

use serde_json::Value as Json;

use super::model::{
    Evidence, ManifestInfo, Side, WorkspaceWarning,
};
use super::files::relative_to_posix;

const MAX_MANIFEST_BYTES: usize = 1_500_000;
const MAX_EVIDENCE: usize = 18;

const NOISE_SEGMENTS: &[&str] = &[
    "fixtures",
    "__fixtures__",
    "examples",
    "example",
    "vendor",
];

#[derive(Debug, Clone, Default)]
pub struct ManifestFacts {
    pub dir: String,
    pub manifests: Vec<ManifestInfo>,
    pub package_name: Option<String>,
    pub version: Option<String>,
    pub description: String,
    /// All declared dependencies, normalized for lookup.
    pub dependencies: BTreeSet<String>,
    /// Production/runtime dependencies (as opposed to dev/test tools).
    pub prod_dependencies: BTreeSet<String>,
    pub dev_dependencies: BTreeSet<String>,
    /// Sides suggested by implementation/application dependencies.
    pub sides: BTreeSet<Side>,
    /// Sides of the system under test, inferred from test tooling.
    pub test_target_sides: BTreeSet<Side>,
    pub languages: BTreeSet<String>,
    pub stacks: BTreeSet<String>,
    pub evidence: Vec<Evidence>,
    pub container: bool,
    pub production_entry: bool,
    pub library_shaped: bool,
    pub test_framework_likely: bool,
    pub node_frameworks: BTreeSet<String>,
    pub java_test_runners: BTreeSet<String>,
    pub dotnet_test_runners: BTreeSet<String>,
    pub has_pytest: bool,
    pub ecosystems: BTreeSet<String>,
}

impl ManifestFacts {
    pub(crate) fn new(dir: &str) -> Self {
        Self {
            dir: dir.to_string(),
            ..Default::default()
        }
    }

    fn evidence(&mut self, file: &str, signal: impl Into<String>, weight: f64) {
        if self.evidence.len() >= MAX_EVIDENCE {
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

    fn add_manifest(&mut self, path: &str, ecosystem: &str, name: Option<&str>) {
        self.ecosystems.insert(ecosystem.to_string());
        if self
            .manifests
            .iter()
            .any(|manifest| manifest.path == path)
        {
            return;
        }
        self.manifests.push(ManifestInfo {
            path: path.to_string(),
            ecosystem: ecosystem.to_string(),
            name: name.map(str::to_string),
        });
    }
}

pub fn is_fixture_like_path(path: &str) -> bool {
    path.split('/')
        .any(|segment| NOISE_SEGMENTS.iter().any(|noise| noise.eq_ignore_ascii_case(segment)))
}

pub fn collect_manifests(
    root: &Path,
    files: &[String],
    warnings: &mut Vec<WorkspaceWarning>,
) -> BTreeMap<String, ManifestFacts> {
    let mut facts: BTreeMap<String, ManifestFacts> = BTreeMap::new();
    for relative in files {
        let name = file_name(relative);
        let dir = parent_dir(relative);
        let lower = name.to_ascii_lowercase();
        if lower == "package.json" {
            let entry = facts.entry(dir.clone()).or_insert_with(|| ManifestFacts::new(&dir));
            parse_package_json(root, relative, entry, warnings);
        } else if lower == "pyproject.toml" {
            let entry = facts.entry(dir.clone()).or_insert_with(|| ManifestFacts::new(&dir));
            parse_pyproject(root, relative, entry, warnings);
        } else if lower == "setup.cfg" {
            let entry = facts.entry(dir.clone()).or_insert_with(|| ManifestFacts::new(&dir));
            parse_setup_cfg(root, relative, entry, warnings);
        } else if lower == "setup.py" {
            let entry = facts.entry(dir.clone()).or_insert_with(|| ManifestFacts::new(&dir));
            parse_setup_py(root, relative, entry, warnings);
        } else if lower.starts_with("requirements") && lower.ends_with(".txt") {
            let entry = facts.entry(dir.clone()).or_insert_with(|| ManifestFacts::new(&dir));
            parse_requirements(root, relative, entry, warnings);
        } else if lower == "pom.xml" {
            let entry = facts.entry(dir.clone()).or_insert_with(|| ManifestFacts::new(&dir));
            parse_pom(root, relative, entry, warnings);
        } else if lower == "build.gradle" || lower == "build.gradle.kts" {
            let entry = facts.entry(dir.clone()).or_insert_with(|| ManifestFacts::new(&dir));
            parse_gradle(root, relative, entry, warnings);
        } else if lower == "settings.gradle" || lower == "settings.gradle.kts" {
            let entry = facts.entry(dir.clone()).or_insert_with(|| ManifestFacts::new(&dir));
            entry.container = true;
            entry.languages.insert("Java".into());
            entry.add_manifest(relative, "java", None);
            entry.evidence(relative, "Gradle settings (subprojects)", 0.5);
        } else if lower == "go.mod" {
            let entry = facts.entry(dir.clone()).or_insert_with(|| ManifestFacts::new(&dir));
            parse_go_mod(root, relative, entry, warnings);
        } else if lower == "go.work" {
            let entry = facts.entry(dir.clone()).or_insert_with(|| ManifestFacts::new(&dir));
            entry.container = true;
            entry.languages.insert("Go".into());
            entry.add_manifest(relative, "go", None);
            entry.evidence(relative, "go.work workspace", 0.5);
        } else if lower == "cargo.toml" {
            let entry = facts.entry(dir.clone()).or_insert_with(|| ManifestFacts::new(&dir));
            parse_cargo(root, relative, entry, warnings);
        } else if lower.ends_with(".csproj") {
            let entry = facts.entry(dir.clone()).or_insert_with(|| ManifestFacts::new(&dir));
            parse_csproj(root, relative, entry, warnings);
        } else if lower.ends_with(".sln") {
            let entry = facts.entry(dir.clone()).or_insert_with(|| ManifestFacts::new(&dir));
            entry.container = true;
            entry.languages.insert("C#".into());
            entry.add_manifest(relative, "dotnet", None);
            entry.evidence(relative, ".NET solution", 0.5);
        } else if lower == "pnpm-workspace.yaml" {
            let entry = facts.entry(dir.clone()).or_insert_with(|| ManifestFacts::new(&dir));
            entry.container = true;
            entry.languages.insert("JavaScript".into());
            entry.add_manifest(relative, "node", None);
            entry.evidence(relative, "pnpm workspace", 0.55);
        } else if lower == "nx.json" || lower == "turbo.json" || lower == "lerna.json" {
            let entry = facts.entry(dir.clone()).or_insert_with(|| ManifestFacts::new(&dir));
            entry.container = true;
            entry.add_manifest(relative, "node", None);
            entry.evidence(relative, format!("{name} workspace aggregation"), 0.45);
        }
    }
    facts
}

fn read_text(root: &Path, relative: &str) -> Result<String, String> {
    let path = root.join(relative);
    let metadata = fs::metadata(&path).map_err(|error| error.to_string())?;
    if metadata.len() as usize > MAX_MANIFEST_BYTES {
        return Err(format!("文件超过 {MAX_MANIFEST_BYTES} 字节"));
    }
    let bytes = fs::read(&path).map_err(|error| error.to_string())?;
    Ok(String::from_utf8_lossy(&bytes).into_owned())
}

fn parse_package_json(
    root: &Path,
    relative: &str,
    facts: &mut ManifestFacts,
    warnings: &mut Vec<WorkspaceWarning>,
) {
    facts.languages.insert("JavaScript".into());
    facts.stacks.insert("Node.js".into());
    let text = match read_text(root, relative) {
        Ok(text) => text,
        Err(error) => {
            warnings.push(WorkspaceWarning {
                code: "manifest_read".into(),
                message: format!("无法读取 {relative}：{error}"),
                path: Some(relative.to_string()),
            });
            facts.add_manifest(relative, "node", None);
            return;
        }
    };
    let value: Json = match serde_json::from_str(&text) {
        Ok(value) => value,
        Err(error) => {
            warnings.push(WorkspaceWarning {
                code: "manifest_parse".into(),
                message: format!("{relative} 不是有效 JSON：{error}"),
                path: Some(relative.to_string()),
            });
            facts.add_manifest(relative, "node", None);
            return;
        }
    };
    let name = value.get("name").and_then(Json::as_str).map(str::to_string);
    facts.add_manifest(relative, "node", name.as_deref());
    if let Some(name) = &name {
        if facts.package_name.is_none() {
            facts.package_name = Some(name.clone());
        }
    }
    if let Some(version) = value.get("version").and_then(Json::as_str) {
        facts.version = Some(version.to_string());
    }
    if let Some(description) = value.get("description").and_then(Json::as_str) {
        facts.description = description.to_string();
    }
    if value.get("workspaces").is_some() {
        facts.container = true;
        facts.evidence(relative, "package.json workspaces", 0.55);
    }
    if value.get("exports").is_some() || value.get("main").is_some() || value.get("module").is_some() {
        facts.library_shaped = true;
    }
    if value.get("bin").is_some() {
        facts.production_entry = true;
    }
    if let Some(scripts) = value.get("scripts").and_then(Json::as_object) {
        for (name, _) in scripts {
            if matches!(name.as_str(), "start" | "serve" | "dev" | "preview" | "build") {
                facts.production_entry = true;
            }
        }
        facts.evidence(relative, "package.json scripts", 0.15);
    }
    let production = value
        .get("dependencies")
        .and_then(Json::as_object)
        .cloned()
        .unwrap_or_default();
    let dev = value
        .get("devDependencies")
        .and_then(Json::as_object)
        .cloned()
        .unwrap_or_default();
    for (name, _) in &production {
        add_dependency(facts, name, true, relative, "node");
    }
    for (name, _) in &dev {
        add_dependency(facts, name, false, relative, "node");
    }
    if let Some(peers) = value.get("peerDependencies").and_then(Json::as_object) {
        for (name, _) in peers {
            add_dependency(facts, name, true, relative, "node");
        }
    }
    if facts
        .dependencies
        .iter()
        .any(|dep| dep == "typescript")
        || root.join(&facts.dir).join("tsconfig.json").is_file()
    {
        facts.languages.insert("TypeScript".into());
    }

    let package_name = facts.package_name.clone().unwrap_or_default();
    let description = facts.description.to_ascii_lowercase();
    if matches!(
        package_name.as_str(),
        "@playwright/test" | "playwright" | "vitest" | "jest" | "cypress" | "@jest/core"
    ) || description.contains("test framework")
        || description.contains("testing library")
        || package_name.starts_with("@testing-library/")
        || package_name.starts_with("jest-")
        || package_name.starts_with("vitest-")
    {
        facts.test_framework_likely = true;
    }
    let runners: Vec<String> = facts.node_frameworks.iter().cloned().collect();
    for runner in runners {
        if runner == "playwright" || runner == "cypress" {
            facts.test_target_sides.insert(Side::Frontend);
        }
        facts.evidence(
            relative,
            format!("test dependency {runner}"),
            0.25,
        );
    }
    if let Some(description) = value.get("description").and_then(Json::as_str) {
        if description.to_ascii_lowercase().contains("pytest plugin") {
            facts.has_pytest = true;
        }
    }
}

fn parse_pyproject(
    root: &Path,
    relative: &str,
    facts: &mut ManifestFacts,
    warnings: &mut Vec<WorkspaceWarning>,
) {
    facts.languages.insert("Python".into());
    let text = match read_text(root, relative) {
        Ok(text) => text,
        Err(error) => {
            warnings.push(WorkspaceWarning {
                code: "manifest_read".into(),
                message: format!("无法读取 {relative}：{error}"),
                path: Some(relative.to_string()),
            });
            facts.add_manifest(relative, "python", None);
            return;
        }
    };
    let document: toml::Value = match text.parse::<toml::Value>() {
        Ok(document) => document,
        Err(error) => {
            warnings.push(WorkspaceWarning {
                code: "manifest_parse".into(),
                message: format!("{relative} 不是有效 TOML：{error}"),
                path: Some(relative.to_string()),
            });
            facts.add_manifest(relative, "python", None);
            return;
        }
    };
    let project = document.get("project");
    let poetry = document.get("tool").and_then(|tool| tool.get("poetry"));
    let name = project
        .and_then(|project| project.get("name"))
        .and_then(toml::Value::as_str)
        .or_else(|| {
            poetry
                .and_then(|poetry| poetry.get("name"))
                .and_then(toml::Value::as_str)
        })
        .map(str::to_string);
    facts.add_manifest(relative, "python", name.as_deref());
    if facts.package_name.is_none() {
        facts.package_name = name.clone();
    }
    if let Some(version) = project
        .and_then(|project| project.get("version"))
        .and_then(toml::Value::as_str)
        .or_else(|| {
            poetry
                .and_then(|poetry| poetry.get("version"))
                .and_then(toml::Value::as_str)
        })
    {
        facts.version = Some(version.to_string());
    }
    if let Some(description) = project
        .and_then(|project| project.get("description"))
        .and_then(toml::Value::as_str)
        .or_else(|| {
            poetry
                .and_then(|poetry| poetry.get("description"))
                .and_then(toml::Value::as_str)
        })
    {
        facts.description = description.to_string();
    }
    if project.is_some() || poetry.is_some() {
        facts.library_shaped = true;
    }

    if let Some(deps) = project
        .and_then(|project| project.get("dependencies"))
        .and_then(toml::Value::as_array)
    {
        for dep in deps.iter().filter_map(toml::Value::as_str) {
            add_dependency(facts, dep, true, relative, "python");
        }
    }
    if let Some(optional) = project
        .and_then(|project| project.get("optional-dependencies"))
        .and_then(toml::Value::as_table)
    {
        for (group, deps) in optional {
            let dev = group != "runtime";
            for dep in deps.as_array().into_iter().flatten().filter_map(toml::Value::as_str) {
                add_dependency(facts, dep, !dev, relative, "python");
            }
        }
    }
    if let Some(groups) = document
        .get("dependency-groups")
        .and_then(toml::Value::as_table)
    {
        for deps in groups.values() {
            for dep in deps.as_array().into_iter().flatten().filter_map(toml::Value::as_str) {
                add_dependency(facts, dep, false, relative, "python");
            }
        }
    }
    if let Some(poetry) = poetry {
        if let Some(deps) = poetry.get("dependencies").and_then(toml::Value::as_table) {
            for dep in deps.keys().filter(|dep| dep.as_str() != "python") {
                add_dependency(facts, dep, true, relative, "python");
            }
        }
        if let Some(deps) = poetry
            .get("dev-dependencies")
            .and_then(toml::Value::as_table)
        {
            for dep in deps.keys() {
                add_dependency(facts, dep, false, relative, "python");
            }
        }
        if let Some(groups) = poetry.get("group").and_then(toml::Value::as_table) {
            for group in groups.values() {
                if let Some(deps) = group.get("dependencies").and_then(toml::Value::as_table) {
                    for dep in deps.keys() {
                        add_dependency(facts, dep, false, relative, "python");
                    }
                }
            }
        }
        if poetry.get("scripts").and_then(toml::Value::as_table).is_some() {
            facts.production_entry = true;
        }
    }
    if project
        .and_then(|project| project.get("scripts"))
        .and_then(toml::Value::as_table)
        .is_some()
        || project
            .and_then(|project| project.get("gui-scripts"))
            .and_then(toml::Value::as_table)
            .is_some()
    {
        facts.production_entry = true;
    }
    if document
        .get("tool")
        .and_then(|tool| tool.get("pytest"))
        .and_then(|pytest| pytest.get("ini_options"))
        .is_some()
    {
        facts.has_pytest = true;
        facts.evidence(relative, "[tool.pytest.ini_options]", 0.3);
    }
    for table in ["uv", "pdm"] {
        if document
            .get("tool")
            .and_then(|tool| tool.get(table))
            .and_then(|tool| tool.get("workspace"))
            .is_some()
        {
            facts.container = true;
            facts.evidence(relative, format!("[tool.{table}.workspace]"), 0.5);
        }
    }
    if project
        .and_then(|project| project.get("entry-points"))
        .and_then(|entry| entry.get("pytest11"))
        .is_some()
    {
        facts.test_framework_likely = true;
        facts.has_pytest = true;
        facts.stacks.insert("pytest".into());
        facts.evidence(relative, "pytest11 plugin entry point", 0.5);
    }
    if let Some(deps) = project
        .and_then(|project| project.get("dependencies"))
        .and_then(toml::Value::as_array)
    {
        for dep in deps.iter().filter_map(toml::Value::as_str) {
            if dep.to_ascii_lowercase().contains("playwright") {
                facts.test_target_sides.insert(Side::Frontend);
            }
        }
    }
}

fn parse_setup_cfg(
    root: &Path,
    relative: &str,
    facts: &mut ManifestFacts,
    warnings: &mut Vec<WorkspaceWarning>,
) {
    facts.languages.insert("Python".into());
    let text = match read_text(root, relative) {
        Ok(text) => text,
        Err(error) => {
            warnings.push(WorkspaceWarning {
                code: "manifest_read".into(),
                message: format!("无法读取 {relative}：{error}"),
                path: Some(relative.to_string()),
            });
            facts.add_manifest(relative, "python", None);
            return;
        }
    };
    let has_pytest = text.lines().any(|line| {
        let line = line.trim();
        line.eq_ignore_ascii_case("[tool:pytest]") || line.eq_ignore_ascii_case("[pytest]")
    });
    facts.has_pytest |= has_pytest;
    if has_pytest {
        facts.evidence(relative, "[tool:pytest]", 0.25);
    }
    facts.library_shaped = true;
    if let Some(name) = section_value(&text, "[metadata]", "name") {
        facts.package_name = Some(name);
    }
    if section_value(&text, "[metadata]", "version").is_some() {
        facts.version = section_value(&text, "[metadata]", "version");
    }
    for line in section_lines(&text, "[options]") {
        if let Some((key, value)) = line.split_once('=') {
            if key.trim() == "install_requires" {
                for dep in value.split(',') {
                    add_dependency(facts, dep.trim(), true, relative, "python");
                }
            }
        }
    }
    if text.contains("[options.entry_points]") {
        facts.production_entry = true;
    }
    if text.contains("pytest11") {
        facts.test_framework_likely = true;
        facts.has_pytest = true;
    }
    let manifest_name = facts.package_name.clone();
    facts.add_manifest(relative, "python", manifest_name.as_deref());
}

fn parse_setup_py(
    root: &Path,
    relative: &str,
    facts: &mut ManifestFacts,
    warnings: &mut Vec<WorkspaceWarning>,
) {
    facts.languages.insert("Python".into());
    facts.library_shaped = true;
    let text = match read_text(root, relative) {
        Ok(text) => text,
        Err(error) => {
            warnings.push(WorkspaceWarning {
                code: "manifest_read".into(),
                message: format!("无法读取 {relative}：{error}"),
                path: Some(relative.to_string()),
            });
            facts.add_manifest(relative, "python", None);
            return;
        }
    };
    let lower = text.to_ascii_lowercase();
    for runner in ["pytest", "playwright", "selenium"] {
        if lower.contains(runner) {
            add_dependency(facts, runner, false, relative, "python");
        }
    }
    if let Some(name) = extract_quoted_assignment(&text, "name") {
        facts.package_name = Some(name);
    }
    if let Some(version) = extract_quoted_assignment(&text, "version") {
        facts.version = Some(version);
    }
    let manifest_name = facts.package_name.clone();
    facts.add_manifest(relative, "python", manifest_name.as_deref());
}

fn parse_requirements(
    root: &Path,
    relative: &str,
    facts: &mut ManifestFacts,
    warnings: &mut Vec<WorkspaceWarning>,
) {
    facts.languages.insert("Python".into());
    let text = match read_text(root, relative) {
        Ok(text) => text,
        Err(error) => {
            warnings.push(WorkspaceWarning {
                code: "manifest_read".into(),
                message: format!("无法读取 {relative}：{error}"),
                path: Some(relative.to_string()),
            });
            facts.add_manifest(relative, "python", None);
            return;
        }
    };
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') || line.starts_with('-') {
            continue;
        }
        add_dependency(facts, line, true, relative, "python");
    }
    let manifest_name = facts.package_name.clone();
    facts.add_manifest(relative, "python", manifest_name.as_deref());
}

fn parse_pom(
    root: &Path,
    relative: &str,
    facts: &mut ManifestFacts,
    warnings: &mut Vec<WorkspaceWarning>,
) {
    facts.languages.insert("Java".into());
    facts.stacks.insert("Maven".into());
    let text = match read_text(root, relative) {
        Ok(text) => text,
        Err(error) => {
            warnings.push(WorkspaceWarning {
                code: "manifest_read".into(),
                message: format!("无法读取 {relative}：{error}"),
                path: Some(relative.to_string()),
            });
            facts.add_manifest(relative, "java", None);
            return;
        }
    };
    let name = first_tag(&text, "artifactId").filter(|name| !name.is_empty());
    facts.package_name = facts.package_name.take().or(name.clone());
    if let Some(version) = first_tag(&text, "version") {
        facts.version = Some(version);
    }
    if text.contains("<modules>") {
        facts.container = true;
        facts.evidence(relative, "Maven modules", 0.5);
    }
    facts.library_shaped = true;
    facts.trace_language(&text);
    let lower = text.to_ascii_lowercase();
    if lower.contains("spring-boot") || lower.contains("<packaging>war") || lower.contains("quarkus") {
        facts.sides.insert(Side::Backend);
        facts.production_entry = true;
        facts.evidence(relative, "server/application dependency", 0.35);
    }
    if lower.contains("junit") {
        facts.java_test_runners.insert("junit".into());
    }
    if lower.contains("testng") {
        facts.java_test_runners.insert("testng".into());
    }
    if lower.contains("selenium") || lower.contains("playwright") {
        facts.test_target_sides.insert(Side::Frontend);
    }
    if lower.contains("rest-assured") || lower.contains("mockmvc") {
        facts.test_target_sides.insert(Side::Backend);
    }
    if lower.contains("<artifactid>junit") || lower.contains("<artifactid>testng") {
        facts.test_framework_likely = true;
    }
    let manifest_name = facts.package_name.clone();
    facts.add_manifest(relative, "java", manifest_name.as_deref());
}

fn parse_gradle(
    root: &Path,
    relative: &str,
    facts: &mut ManifestFacts,
    warnings: &mut Vec<WorkspaceWarning>,
) {
    facts.languages.insert("Java".into());
    facts.stacks.insert("Gradle".into());
    let text = match read_text(root, relative) {
        Ok(text) => text,
        Err(error) => {
            warnings.push(WorkspaceWarning {
                code: "manifest_read".into(),
                message: format!("无法读取 {relative}：{error}"),
                path: Some(relative.to_string()),
            });
            facts.add_manifest(relative, "java", None);
            return;
        }
    };
    facts.library_shaped = true;
    facts.trace_language(&text);
    if text.contains("include(") || text.contains("subprojects") {
        facts.container = true;
        facts.evidence(relative, "Gradle subprojects", 0.45);
    }
    let lower = text.to_ascii_lowercase();
    if lower.contains("spring.boot") || lower.contains("org.springframework.boot") {
        facts.sides.insert(Side::Backend);
        facts.production_entry = true;
        facts.evidence(relative, "Spring Boot dependency", 0.35);
    }
    if lower.contains("junit") {
        facts.java_test_runners.insert("junit".into());
    }
    if lower.contains("testng") {
        facts.java_test_runners.insert("testng".into());
    }
    if lower.contains("playwright") || lower.contains("selenium") {
        facts.test_target_sides.insert(Side::Frontend);
    }
    if lower.contains("application") {
        facts.production_entry = true;
    }
    let manifest_name = facts.package_name.clone();
    facts.add_manifest(relative, "java", manifest_name.as_deref());
}

fn parse_go_mod(
    root: &Path,
    relative: &str,
    facts: &mut ManifestFacts,
    warnings: &mut Vec<WorkspaceWarning>,
) {
    facts.languages.insert("Go".into());
    let text = match read_text(root, relative) {
        Ok(text) => text,
        Err(error) => {
            warnings.push(WorkspaceWarning {
                code: "manifest_read".into(),
                message: format!("无法读取 {relative}：{error}"),
                path: Some(relative.to_string()),
            });
            facts.add_manifest(relative, "go", None);
            return;
        }
    };
    for line in text.lines() {
        let line = line.trim();
        if let Some(module) = line.strip_prefix("module ") {
            facts.package_name = Some(module.trim().to_string());
            break;
        }
    }
    facts.library_shaped = true;
    let manifest_name = facts.package_name.clone();
    facts.add_manifest(relative, "go", manifest_name.as_deref());
    facts.evidence(relative, "go.mod module", 0.25);
    if text.to_ascii_lowercase().contains("go test") {
        // go.mod itself does not declare test tooling; this is only a hint.
    }
}

fn parse_cargo(
    root: &Path,
    relative: &str,
    facts: &mut ManifestFacts,
    warnings: &mut Vec<WorkspaceWarning>,
) {
    facts.languages.insert("Rust".into());
    facts.stacks.insert("Cargo".into());
    let text = match read_text(root, relative) {
        Ok(text) => text,
        Err(error) => {
            warnings.push(WorkspaceWarning {
                code: "manifest_read".into(),
                message: format!("无法读取 {relative}：{error}"),
                path: Some(relative.to_string()),
            });
            facts.add_manifest(relative, "rust", None);
            return;
        }
    };
    let document: toml::Value = match text.parse::<toml::Value>() {
        Ok(document) => document,
        Err(error) => {
            warnings.push(WorkspaceWarning {
                code: "manifest_parse".into(),
                message: format!("{relative} 不是有效 TOML：{error}"),
                path: Some(relative.to_string()),
            });
            facts.add_manifest(relative, "rust", None);
            return;
        }
    };
    if let Some(package) = document.get("package") {
        facts.package_name = package
            .get("name")
            .and_then(toml::Value::as_str)
            .map(str::to_string);
        facts.version = package
            .get("version")
            .and_then(toml::Value::as_str)
            .map(str::to_string);
        facts.library_shaped = true;
    }
    if document.get("workspace").is_some() {
        facts.container = true;
        facts.evidence(relative, "Cargo workspace", 0.5);
    }
    if document.get("lib").is_some() {
        facts.library_shaped = true;
    }
    if document.get("bin").is_some() {
        facts.production_entry = true;
    }
    for (dep, is_dev) in cargo_dependencies(&document) {
        add_dependency(facts, &dep, !is_dev, relative, "rust");
    }
    let manifest_name = facts.package_name.clone();
    facts.add_manifest(relative, "rust", manifest_name.as_deref());
}

fn parse_csproj(
    root: &Path,
    relative: &str,
    facts: &mut ManifestFacts,
    warnings: &mut Vec<WorkspaceWarning>,
) {
    facts.languages.insert("C#".into());
    facts.stacks.insert(".NET".into());
    let text = match read_text(root, relative) {
        Ok(text) => text,
        Err(error) => {
            warnings.push(WorkspaceWarning {
                code: "manifest_read".into(),
                message: format!("无法读取 {relative}：{error}"),
                path: Some(relative.to_string()),
            });
            facts.add_manifest(relative, "dotnet", None);
            return;
        }
    };
    const TEST_FRAMEWORKS: &[&str] = &["xunit", "nunit", "mstest", "microsoft.net.test.sdk"];
    for framework in TEST_FRAMEWORKS {
        if text.to_ascii_lowercase().contains(framework) {
            facts.dotnet_test_runners.insert("dotnet-test".into());
            facts.evidence(relative, format!("{framework} reference"), 0.25);
        }
    }
    if text.to_ascii_lowercase().contains("microsoft.aspnetcore")
        || text.contains("Microsoft.NET.Sdk.Web")
    {
        facts.sides.insert(Side::Backend);
        facts.production_entry = true;
        facts.evidence(relative, "ASP.NET Core dependency", 0.35);
    }
    if text.contains("OutputType>Exe") || text.contains("OutputType>WinExe") {
        facts.production_entry = true;
    }
    facts.library_shaped = true;
    facts.package_name = Some(file_stem(relative));
    let manifest_name = facts.package_name.clone();
    facts.add_manifest(relative, "dotnet", manifest_name.as_deref());
}

fn cargo_dependencies(document: &toml::Value) -> Vec<(String, bool)> {
    let mut found = Vec::new();
    for key in ["dependencies", "dev-dependencies", "build-dependencies"] {
        if let Some(table) = document.get(key).and_then(toml::Value::as_table) {
            for dep in table.keys() {
                found.push((dep.clone(), key != "dependencies"));
            }
        }
    }
    found
}

fn add_dependency(
    facts: &mut ManifestFacts,
    raw: &str,
    production: bool,
    file: &str,
    ecosystem: &str,
) {
    let dep = normalize_dep(raw);
    if dep.is_empty() || dep == "python" {
        return;
    }
    facts.dependencies.insert(dep.clone());
    if production {
        facts.prod_dependencies.insert(dep.clone());
    } else {
        facts.dev_dependencies.insert(dep.clone());
    }
    if ecosystem == "node" {
        facts.languages.insert("JavaScript".into());
    }
    if ecosystem == "python" {
        facts.languages.insert("Python".into());
    }

    // Implementation-side evidence.
    let frontend = [
        "react",
        "react-dom",
        "vue",
        "nuxt",
        "next",
        "svelte",
        "@angular/core",
        "astro",
        "solid-js",
        "preact",
        "vite",
        "@remix-run/react",
        "streamlit",
        "gradio",
        "yew",
        "leptos",
        "dioxus",
    ];
    let backend = [
        "express",
        "fastify",
        "koa",
        "@nestjs/core",
        "@hapi/hapi",
        "fastapi",
        "django",
        "flask",
        "starlette",
        "litestar",
        "sanic",
        "tornado",
        "aiohttp",
        "actix-web",
        "axum",
        "rocket",
        "warp",
        "poem",
        "tide",
    ];
    let desktop = ["electron", "@tauri-apps/api", "tauri"];
    let mobile = ["react-native", "expo", "flutter"];
    if frontend.contains(&dep.as_str()) {
        facts.sides.insert(Side::Frontend);
        facts.evidence(file, format!("frontend dependency {dep}"), 0.3);
    }
    if backend.contains(&dep.as_str()) {
        facts.sides.insert(Side::Backend);
        facts.evidence(file, format!("backend dependency {dep}"), 0.3);
    }
    if desktop.contains(&dep.as_str()) {
        facts.sides.insert(Side::Desktop);
        facts.evidence(file, format!("desktop dependency {dep}"), 0.35);
    }
    if mobile.contains(&dep.as_str()) {
        facts.sides.insert(Side::Mobile);
        facts.evidence(file, format!("mobile dependency {dep}"), 0.35);
    }
    if dep == "typescript" {
        facts.languages.insert("TypeScript".into());
    }
    if dep == "playwright" || dep == "@playwright/test" || dep == "cypress" || dep == "selenium" {
        facts.test_target_sides.insert(Side::Frontend);
    }
    if dep == "httpx" || dep == "requests" || dep == "pytest-postgresql" || dep == "rest-assured" {
        facts.test_target_sides.insert(Side::Backend);
    }
    if dep == "playwright" || dep == "@playwright/test" {
        if ecosystem == "node" {
            facts.node_frameworks.insert("playwright".into());
        }
        facts.stacks.insert("Playwright".into());
    } else if dep == "cypress" {
        if ecosystem == "node" {
            facts.node_frameworks.insert("cypress".into());
        }
        facts.stacks.insert("Cypress".into());
    } else if dep == "jest" || dep == "@jest/core" || dep == "jest-environment-jsdom" {
        if ecosystem == "node" {
            facts.node_frameworks.insert("jest".into());
        }
        facts.stacks.insert("Jest".into());
    } else if dep == "vitest" {
        if ecosystem == "node" {
            facts.node_frameworks.insert("vitest".into());
        }
        facts.stacks.insert("Vitest".into());
    }
    if (dep.starts_with("pytest") || dep == "py") && ecosystem == "python" {
        facts.has_pytest = true;
        facts.stacks.insert("pytest".into());
    }
    match dep.as_str() {
        "react" => {
            facts.stacks.insert("React".into());
        }
        "next" | "nuxt" => {
            facts.stacks.insert("Next.js".into());
        }
        "vue" => {
            facts.stacks.insert("Vue".into());
        }
        "svelte" => {
            facts.stacks.insert("Svelte".into());
        }
        "@angular/core" => {
            facts.stacks.insert("Angular".into());
        }
        "vite" => {
            facts.stacks.insert("Vite".into());
        }
        "electron" => {
            facts.stacks.insert("Electron".into());
        }
        "tauri" | "@tauri-apps/api" => {
            facts.stacks.insert("Tauri".into());
        }
        "react-native" => {
            facts.stacks.insert("React Native".into());
        }
        "expo" => {
            facts.stacks.insert("Expo".into());
        }
        "fastapi" => {
            facts.stacks.insert("FastAPI".into());
        }
        "django" => {
            facts.stacks.insert("Django".into());
        }
        "flask" => {
            facts.stacks.insert("Flask".into());
        }
        "express" => {
            facts.stacks.insert("Express".into());
        }
        "@nestjs/core" => {
            facts.stacks.insert("NestJS".into());
        }
        "spring-boot" => {
            facts.stacks.insert("Spring Boot".into());
        }
        _ => {}
    }
}

pub fn normalize_dep(raw: &str) -> String {
    let raw = raw.trim();
    if raw.is_empty() {
        return String::new();
    }
    if let Some(scoped) = raw.strip_prefix('@') {
        let name = scoped.split('@').next().unwrap_or(scoped);
        return format!(
            "@{}",
            name.trim()
                .to_ascii_lowercase()
                .replace(['_', '.'], "-")
        );
    }
    let before_extra = raw.split('[').next().unwrap_or(raw);
    let name = before_extra
        .split(['=', '<', '>', '!', '~', ';', ' ', '\t', '@'])
        .next()
        .unwrap_or(before_extra)
        .trim();
    // Scoped npm names start with `@`; keep that prefix, but not an `@version`
    // suffix. Node manifests normally use bare names, so this is only a guard
    // for lockfile-like input.
    let name = if let Some(rest) = raw.strip_prefix('@') {
        rest.split('@').next().unwrap_or(rest)
    } else {
        name
    };
    name.trim()
        .trim_start_matches('@')
        .to_ascii_lowercase()
        .replace(['_', '.'], "-")
}

fn first_tag(text: &str, tag: &str) -> Option<String> {
    let open = format!("<{tag}>");
    let close = format!("</{tag}>");
    let start = text.find(&open)? + open.len();
    let end = text[start..].find(&close)? + start;
    let value = text[start..end].trim();
    (!value.is_empty()).then(|| value.to_string())
}

fn extract_quoted_assignment(text: &str, key: &str) -> Option<String> {
    for line in text.lines() {
        let line = line.trim();
        if let Some(rest) = line.strip_prefix(key) {
            let rest = rest.trim_start_matches(|character: char| {
                character.is_whitespace() || character == '=' || character == ':'
            });
            let quote = rest.chars().next().filter(|c| *c == '\'' || *c == '"')?;
            let body = &rest[quote.len_utf8()..];
            let end = body.find(quote)?;
            return Some(body[..end].to_string());
        }
    }
    None
}

fn section_value(text: &str, section: &str, key: &str) -> Option<String> {
    for line in section_lines(text, section) {
        if let Some((name, value)) = line.split_once('=') {
            if name.trim().eq_ignore_ascii_case(key) {
                return Some(value.trim().to_string());
            }
        }
    }
    None
}

fn section_lines<'a>(text: &'a str, section: &str) -> Vec<&'a str> {
    let mut found = Vec::new();
    let mut active = false;
    for line in text.lines() {
        let trimmed = line.trim();
        if trimmed.starts_with('[') && trimmed.ends_with(']') {
            active = trimmed.eq_ignore_ascii_case(section);
            continue;
        }
        if active && !trimmed.is_empty() && !trimmed.starts_with('#') {
            found.push(trimmed);
        }
    }
    found
}

impl ManifestFacts {
    /// Add languages hinted by source text without attempting to execute or
    /// fully parse the build file.
    fn trace_language(&mut self, text: &str) {
        if text.contains("kotlin(") || text.contains(".kt") {
            self.languages.insert("Kotlin".into());
        } else {
            self.languages.insert("Java".into());
        }
    }
}

pub fn file_name(path: &str) -> String {
    path.rsplit('/').next().unwrap_or(path).to_string()
}

pub fn parent_dir(path: &str) -> String {
    match path.rsplit_once('/') {
        Some((parent, _)) => parent.to_string(),
        None => ".".into(),
    }
}

pub fn file_stem(path: &str) -> String {
    let name = file_name(path);
    match name.rsplit_once('.') {
        Some((stem, _)) => stem.to_string(),
        None => name,
    }
}

/// Normalise an absolute root path for display/storage, using forward slashes
/// on every platform.
pub fn display_root(root: &Path) -> String {
    let text = root.to_string_lossy();
    let stripped = text.strip_prefix(r"\\?\").unwrap_or(&text);
    stripped.replace('\\', "/")
}

pub fn relative_file_path(root: &Path, path: &Path) -> String {
    let root = root.canonicalize().unwrap_or_else(|_| root.to_path_buf());
    let path = path.canonicalize().unwrap_or_else(|_| path.to_path_buf());
    match path.strip_prefix(&root) {
        Ok(relative) => relative_to_posix(relative),
        Err(_) => display_root(&path),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_root(label: &str) -> std::path::PathBuf {
        let root = std::env::temp_dir().join(format!(
            "autotest-v5-manifests-{label}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|duration| duration.as_nanos())
                .unwrap_or(0)
        ));
        fs::create_dir_all(&root).expect("root");
        root
    }

    #[test]
    fn recognizes_node_frontend_and_test_tooling() {
        let root = temp_root("node");
        fs::create_dir_all(root.join("apps/web")).unwrap();
        fs::write(
            root.join("apps/web/package.json"),
            r#"{"name":"web","dependencies":{"react":"^19","vite":"^8"},"devDependencies":{"vitest":"^4"},"scripts":{"build":"vite build"}}"#,
        )
        .unwrap();
        let mut warnings = Vec::new();
        let facts = collect_manifests(&root, &["apps/web/package.json".into()], &mut warnings);
        let facts = facts.get("apps/web").expect("facts");
        assert!(facts.sides.contains(&Side::Frontend));
        assert!(facts.stacks.contains("React"));
        assert!(facts.stacks.contains("Vitest"));
        assert!(facts.node_frameworks.contains("vitest"));
        assert!(facts.production_entry);
        assert!(warnings.is_empty());
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn recognizes_python_test_project_evidence() {
        let root = temp_root("python");
        fs::create_dir_all(root.join("qa")).unwrap();
        fs::write(
            root.join("qa/pyproject.toml"),
            r#"
[project]
name = "qa"
dependencies = ["pytest", "playwright"]

[tool.pytest.ini_options]
testpaths = ["tests"]
"#,
        )
        .unwrap();
        let mut warnings = Vec::new();
        let facts = collect_manifests(&root, &["qa/pyproject.toml".into()], &mut warnings);
        let facts = facts.get("qa").expect("facts");
        assert!(facts.has_pytest);
        assert!(facts.stacks.contains("Playwright"));
        assert!(facts.test_target_sides.contains(&Side::Frontend));
        assert_eq!(facts.package_name.as_deref(), Some("qa"));
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn workspace_markers_create_containers() {
        let root = temp_root("workspace");
        fs::write(root.join("pnpm-workspace.yaml"), "packages: ['apps/*']\n").unwrap();
        fs::write(
            root.join("package.json"),
            r#"{"name":"mono","private":true,"workspaces":["apps/*"]}"#,
        )
        .unwrap();
        let mut warnings = Vec::new();
        let facts = collect_manifests(
            &root,
            &["package.json".into(), "pnpm-workspace.yaml".into()],
            &mut warnings,
        );
        assert!(facts["."].container);
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn dependency_names_are_normalized() {
        assert_eq!(normalize_dep("FastAPI[all]>=0.100"), "fastapi");
        assert_eq!(normalize_dep("pytest_asyncio"), "pytest-asyncio");
        assert_eq!(normalize_dep("@playwright/test@^1.50"), "@playwright/test");
        assert_eq!(normalize_dep("@angular/core"), "@angular/core");
    }
}
