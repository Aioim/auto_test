//! Host core for the AutoTest desktop client.
//!
//! The crate keeps the generic file/text/git/time services and the V5 workspace
//! runtime. Legacy project descriptors, engine manifests, trust/registry
//! records, the adapter supervisor and the old workspace projection have been
//! removed; the Tauri layer now exposes only V5 commands.

pub mod error;
pub mod fs;
pub mod git;
pub mod home;
pub mod log;
pub mod paths;
pub mod textio;
pub mod time;
pub mod v5;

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
