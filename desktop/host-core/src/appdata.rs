//! Application-data directory and bundled-engine lookup.
//!
//! Project configuration, drafts and ledgers live in one user directory; the
//! Rust host must resolve **the same** directory as the Python reference
//! implementation, otherwise a config written by one host would be invisible to
//! the other. The rules mirror `sidecar/autotest_core/state.py` and `context.py`:
//!
//! 1. `AUTOTEST_APP_DATA` (explicit override);
//! 2. `AUTOTEST_STATE_DIR` (the state-file directory);
//! 3. Windows `%APPDATA%/autotest-core`, macOS `~/Library/Application Support/...`,
//!    Linux `$XDG_CONFIG_HOME/autotest-core`.
//!
//! The bundled engine is resolved from the environment variable the Tauri host
//! sets, an app-provided resource path, then the development checkout (never the
//! current working directory — a project-supplied `engine/` must not be mistaken
//! for the bundled one).

use std::path::{Path, PathBuf};

use super::manifest::MANIFEST_FILE;
use super::paths::simplify_path;

/// Directory name shared with the Python sidecar.
pub const APP_DIR_NAME: &str = "autotest-core";
pub const BUILTIN_ENV: &str = "AUTOTEST_BUILTIN_ENGINE";

/// Expand a leading `~` / `~/` to the user's home directory.
pub fn expand_user(path: &str) -> PathBuf {
    let trimmed = path.trim();
    if trimmed == "~" {
        return home_dir().unwrap_or_else(|| PathBuf::from("~"));
    }
    if let Some(rest) = trimmed
        .strip_prefix("~/")
        .or_else(|| trimmed.strip_prefix("~\\"))
    {
        return home_dir()
            .map(|home| home.join(rest))
            .unwrap_or_else(|| PathBuf::from(trimmed));
    }
    PathBuf::from(trimmed)
}

fn home_dir() -> Option<PathBuf> {
    std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(PathBuf::from)
}

/// Resolve the application-data directory (project config / drafts / ledger).
pub fn default_app_data() -> PathBuf {
    if let Ok(raw) = std::env::var("AUTOTEST_APP_DATA") {
        if !raw.trim().is_empty() {
            return expand_user(&raw);
        }
    }
    if let Ok(raw) = std::env::var("AUTOTEST_STATE_DIR") {
        if !raw.trim().is_empty() {
            return expand_user(&raw);
        }
    }

    #[cfg(windows)]
    {
        let base = std::env::var_os("APPDATA")
            .map(PathBuf::from)
            .or_else(|| home_dir().map(|home| home.join("AppData").join("Roaming")))
            .unwrap_or_else(|| PathBuf::from("."));
        base.join(APP_DIR_NAME)
    }
    #[cfg(target_os = "macos")]
    {
        home_dir()
            .map(|home| home.join("Library").join("Application Support"))
            .unwrap_or_else(|| PathBuf::from("."))
            .join(APP_DIR_NAME)
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        let base = std::env::var_os("XDG_CONFIG_HOME")
            .map(PathBuf::from)
            .or_else(|| home_dir().map(|home| home.join(".config")))
            .unwrap_or_else(|| PathBuf::from("."));
        base.join(APP_DIR_NAME)
    }
}

/// Locate the bundled engine package.
///
/// `extra` lets a packaged host add the Tauri resource directory
/// (`resources/engines/builtin-pytest`). Candidates are tried in order and the
/// first one containing `autotest.engine.yaml` wins.
pub fn builtin_engine_root(extra: &[PathBuf]) -> Option<PathBuf> {
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Ok(raw) = std::env::var(BUILTIN_ENV) {
        if !raw.trim().is_empty() {
            candidates.push(expand_user(&raw));
        }
    }
    candidates.extend(extra.iter().cloned());
    #[cfg(debug_assertions)]
    {
        // Development checkout: desktop/src-tauri/../../engines/builtin-pytest.
        candidates.push(
            Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("..")
                .join("..")
                .join("engines")
                .join("builtin-pytest"),
        );
    }

    for candidate in candidates {
        if candidate.join(MANIFEST_FILE).is_file() {
            return Some(simplify_path(candidate.canonicalize().unwrap_or(candidate)));
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn expands_home_prefixes() {
        let home = home_dir().expect("home directory");
        assert_eq!(expand_user("~/demo"), home.join("demo"));
        assert_eq!(expand_user("~"), home);
        assert_eq!(expand_user("C:/x"), PathBuf::from("C:/x"));
        assert_eq!(expand_user("  ./x  "), PathBuf::from("./x"));
    }

    #[test]
    fn the_development_checkout_contains_the_bundled_engine() {
        let root = builtin_engine_root(&[]);
        let Some(root) = root else {
            eprintln!("skip: development engine checkout missing");
            return;
        };
        assert!(root.join(MANIFEST_FILE).is_file());
        assert!(!root.to_string_lossy().starts_with("\\\\?\\"));
    }

    #[test]
    fn an_explicit_candidate_wins_over_the_checkout() {
        let directory = std::env::temp_dir().join(format!(
            "autotest-host-appdata-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|duration| duration.as_nanos())
                .unwrap_or(0)
        ));
        std::fs::create_dir_all(&directory).expect("temp dir");
        std::fs::write(
            directory.join(MANIFEST_FILE),
            "schemaVersion: 2\nid: \"custom\"\nkind: \"installed\"\nprotocol: \"2.1\"\n\
             language: { id: \"python\" }\nruntime: { kind: \"python\" }\n",
        )
        .expect("manifest");
        let root = builtin_engine_root(&[directory.clone()]).expect("candidate wins");
        assert_eq!(
            root,
            simplify_path(directory.canonicalize().unwrap_or(directory))
        );
        let _ = std::fs::remove_dir_all(&root);
    }
}
