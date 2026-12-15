//! V5 workspace model and execution stack.
//!
//! The V5 design replaces the engine-bound project with:
//!
//! ```text
//! Workspace -> Component -> TestScope -> (resolution / run)
//! ```
//!
//! Everything in this module tree is host code. A runner/analyzer is an
//! in-process adapter, not an installable engine package.

pub mod model;
pub mod overrides;
pub mod state;
pub mod templates;
pub mod scaffold;
pub mod files;
pub mod fileops;
pub mod drafts;
pub mod gitops;
pub mod manifests;
pub mod scan;
pub mod service;
pub mod runtime;
pub mod runtime_jobs;
pub mod process;
pub mod filelock;
pub mod resolve;
pub mod adapters;
pub mod run;
pub mod scan_control;
pub mod jobs;
pub mod junit;
pub mod semantic;
pub mod validate;

pub use model::*;
pub use overrides::ProjectOverrides;
pub use state::V5State;
