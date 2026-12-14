//! Logging facade for the host core.
//!
//! The core must not depend on the Tauri layer, so it never writes to the app's
//! log file directly: the app installs a sink at startup, and without one (unit
//! tests, CLI probes) lines go to stderr.

use std::sync::OnceLock;

pub type Sink = dyn Fn(&str, &str, &str) + Send + Sync;

static SINK: OnceLock<Box<Sink>> = OnceLock::new();

/// Install the process-wide log sink (first call wins).
pub fn set_sink(sink: Box<Sink>) {
    let _ = SINK.set(sink);
}

pub fn log(level: &str, target: &str, message: &str) {
    match SINK.get() {
        Some(sink) => sink(level, target, message),
        None => eprintln!("{level} {target} {message}"),
    }
}
