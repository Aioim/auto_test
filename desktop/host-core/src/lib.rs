//! Host core for the AutoTest desktop client.
//!
//! Everything here is plain Rust: the text/path/file/git services, project
//! descriptor and engine manifest parsing, trust records, the adapter process,
//! the watcher/plan and the workspace projection. It has **no Tauri
//! dependency**, so it can be tested (and later reused) without linking a GUI
//! runtime; the Tauri layer owns commands, app handles and window events.
//!
//! See `docs/host-architecture-v3.md` for the migration and contracts.

pub mod adapter;
pub mod appdata;
pub mod autobind;
pub mod command_line;
pub mod draft;
pub mod edit;
pub mod error;
pub mod frame;
pub mod fs;
pub mod git;
pub mod ledger;
pub mod log;
pub mod manifest;
pub mod paths;
pub mod plan;
pub mod preflight;
pub mod project;
pub mod project_config;
pub mod pytest_config;
pub mod python;
pub mod python_detect;
pub mod registry;
pub mod run;
pub mod scan;
pub mod session_state;
pub mod state;
pub mod supervisor;
pub mod textio;
pub mod time;
pub mod trust;
pub mod watch;
pub mod workspace;

#[cfg(test)]
mod parity;

pub use error::HostError;

/// Stop git from discovering a repository above the test temp directory.
///
/// Tests may run with `TEMP` pointed inside a checkout (sandboxed CI, or a
/// security product that blocks writes to the system temp), so a "not a
/// repository" fixture must not accidentally walk up into the host repo.
#[cfg(test)]
pub(crate) fn isolate_git_discovery() {
    use std::sync::Once;
    static ONCE: Once = Once::new();
    ONCE.call_once(|| {
        std::env::set_var("GIT_CEILING_DIRECTORIES", std::env::temp_dir());
    });
}
