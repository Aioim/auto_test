//! Tauri application command ACL.
//!
//! `commands.txt` is the single source of truth for registered application
//! commands. The same file drives both the generated `generate_handler!`
//! invocation and the build-time ACL check against the capability files, so
//! Rust handlers, Tauri's app manifest and webview permissions cannot drift
//! apart silently.

use std::collections::BTreeSet;
use std::env;
use std::fs;
use std::path::PathBuf;

fn main() {
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let entries = read_command_entries(&manifest_dir);
    let names: Vec<String> = entries.iter().map(|entry| command_name(entry).to_string()).collect();
    validate_capabilities(&manifest_dir, &names);
    write_invoke_handler(&manifest_dir, &entries);
    let static_names: &'static [&'static str] = Box::leak(
        names
            .iter()
            .map(|name| Box::leak(name.clone().into_boxed_str()) as &'static str)
            .collect::<Vec<_>>()
            .into_boxed_slice(),
    );

    println!("cargo:rerun-if-changed=commands.txt");
    println!("cargo:rerun-if-changed=capabilities");

    tauri_build::try_build(
        tauri_build::Attributes::new().app_manifest(
            tauri_build::AppManifest::new().commands(static_names),
        ),
    )
    .expect("failed to run tauri-build");
}

fn read_command_entries(manifest_dir: &PathBuf) -> Vec<String> {
    let path = manifest_dir.join("commands.txt");
    let text = fs::read_to_string(&path)
        .unwrap_or_else(|error| panic!("unable to read {}: {error}", path.display()));
    let mut entries = Vec::new();
    let mut seen = BTreeSet::new();
    for (line_number, raw) in text.lines().enumerate() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if !line
            .chars()
            .all(|character| character.is_ascii_alphanumeric() || character == '_' || character == ':')
            || line.contains(":::")
            || line.starts_with(':')
            || line.ends_with(':')
        {
            panic!(
                "{}:{} is not a valid Rust command path: {line}",
                path.display(),
                line_number + 1
            );
        }
        let name = command_name(line);
        if !seen.insert(name.to_string()) {
            panic!("duplicate Tauri command `{name}` in {}", path.display());
        }
        entries.push(line.to_string());
    }
    if entries.is_empty() {
        panic!("{} does not declare any Tauri commands", path.display());
    }
    entries
}

fn command_name(path: &str) -> &str {
    path.rsplit("::").next().unwrap_or(path)
}

fn command_permission(name: &str) -> String {
    format!("allow-{}", name.replace('_', "-").to_ascii_lowercase())
}

fn validate_capabilities(manifest_dir: &PathBuf, names: &[String]) {
    let expected: BTreeSet<String> = names.iter().map(|name| command_permission(name)).collect();
    let capabilities_dir = manifest_dir.join("capabilities");
    let mut granted = BTreeSet::new();
    let mut files = 0usize;
    for entry in fs::read_dir(&capabilities_dir)
        .unwrap_or_else(|error| panic!("unable to read {}: {error}", capabilities_dir.display()))
    {
        let entry = entry.expect("unable to read capability entry");
        let path = entry.path();
        if path.extension().and_then(|value| value.to_str()) != Some("json") {
            continue;
        }
        files += 1;
        println!("cargo:rerun-if-changed={}", path.display());
        let capability: serde_json::Value = serde_json::from_str(
            &fs::read_to_string(&path)
                .unwrap_or_else(|error| panic!("unable to read {}: {error}", path.display())),
        )
        .unwrap_or_else(|error| panic!("{} is not valid JSON: {error}", path.display()));
        let applies_to_main = capability
            .get("windows")
            .and_then(serde_json::Value::as_array)
            .map(|windows| windows.iter().any(|window| window.as_str() == Some("main")))
            .unwrap_or(true);
        if !applies_to_main {
            continue;
        }
        let permissions = capability
            .get("permissions")
            .and_then(serde_json::Value::as_array)
            .unwrap_or_else(|| panic!("{} has no permissions array", path.display()));
        for permission in permissions {
            let identifier = permission
                .as_str()
                .or_else(|| permission.get("identifier").and_then(serde_json::Value::as_str));
            let Some(identifier) = identifier else {
                continue;
            };
            // Application command permissions are unqualified `allow-*`
            // identifiers. Plugin permissions contain a `:` and are outside
            // this manifest's scope.
            if identifier.starts_with("allow-") {
                granted.insert(identifier.to_string());
            }
        }
    }
    if files == 0 {
        panic!("{} contains no capability files", capabilities_dir.display());
    }
    let missing: Vec<&String> = expected.difference(&granted).collect();
    let stale: Vec<&String> = granted.difference(&expected).collect();
    if !missing.is_empty() || !stale.is_empty() {
        panic!(
            "Tauri capability permissions do not match commands.txt; missing={missing:?}, stale={stale:?}"
        );
    }
}

fn write_invoke_handler(manifest_dir: &PathBuf, entries: &[String]) {
    let out_dir = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR is not set"));
    let handlers = entries
        .iter()
        .map(|entry| format!("                {entry},"))
        .collect::<Vec<_>>()
        .join("\n");
    let source = format!(
        "macro_rules! autotest_invoke_handler {{\n    () => {{\n        tauri::generate_handler![\n{handlers}\n        ]\n    }};\n}}\n"
    );
    let path = out_dir.join("invoke_handler.rs");
    fs::write(&path, source)
        .unwrap_or_else(|error| panic!("unable to write {}: {error}", path.display()));
    println!("cargo:rerun-if-changed={}", manifest_dir.join("commands.txt").display());
}
