//! Polling file watcher.
//!
//! The host fingerprints watched roots with `(mtime_ns, size)` and diffs the
//! result each interval. Bursts of writes are coalesced into one batch after a
//! short debounce, so a save causes one re-analysis, not one per byte.
//!
//! The watcher owns no semantics: it reports `created` / `changed` / `deleted`
//! paths and leaves the decision (full rebuild, file-level rebuild, irrelevant)
//! to [`super::plan`]. Mirrors the sidecar's `services/watch.py`, including the
//! `.autotest` / `.git` / `__pycache__` exclusions.

use std::collections::{BTreeMap, HashMap};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Condvar, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use super::fs::glob_matches;

pub const DEFAULT_INTERVAL_MS: u64 = 800;
pub const DEFAULT_DEBOUNCE_MS: u64 = 350;
pub const DEFAULT_MAX_PENDING: usize = 5000;
pub const DEFAULT_MAX_ENTRIES: usize = 20000;

/// Directories never worth walking.
pub const DEFAULT_EXCLUDE_DIRS: [&str; 10] = [
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    ".git",
    "node_modules",
    ".browser_cache",
    ".tmp",
    ".autotest",
];

/// One watched root, filtered by extension or file name.
#[derive(Debug, Clone)]
pub struct WatchSpec {
    pub name: String,
    pub root: PathBuf,
    pub extensions: Vec<String>,
    pub include_names: Vec<String>,
    pub exact_files: Vec<String>,
    pub include_prefixes: Vec<String>,
    /// Walk only these subdirectories instead of the whole root.
    pub subdirs: Vec<String>,
    pub exclude_dirs: Vec<String>,
    pub max_entries: usize,
}

impl WatchSpec {
    pub fn new(name: impl Into<String>, root: impl Into<PathBuf>) -> Self {
        Self {
            name: name.into(),
            root: root.into(),
            extensions: Vec::new(),
            include_names: Vec::new(),
            exact_files: Vec::new(),
            include_prefixes: Vec::new(),
            subdirs: Vec::new(),
            exclude_dirs: DEFAULT_EXCLUDE_DIRS
                .iter()
                .map(|name| (*name).to_string())
                .collect(),
            max_entries: DEFAULT_MAX_ENTRIES,
        }
    }

    pub fn describe(&self) -> Value {
        json!({
            "name": self.name,
            "root": self.root.to_string_lossy(),
            "extensions": self.extensions,
            "includeNames": self.include_names,
            "exactFiles": self.exact_files,
            "includePrefixes": self.include_prefixes,
            "subdirs": self.subdirs,
        })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ChangeKind {
    Created,
    Changed,
    Deleted,
}

impl ChangeKind {
    pub fn as_str(self) -> &'static str {
        match self {
            ChangeKind::Created => "created",
            ChangeKind::Changed => "changed",
            ChangeKind::Deleted => "deleted",
        }
    }
}

/// One detected file change (project-relative POSIX path).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FileChange {
    pub root: String,
    pub path: String,
    pub kind: ChangeKind,
    pub mtime_ns: Option<i64>,
    pub size: Option<u64>,
}

#[derive(Default)]
struct State {
    seen: HashMap<(String, String), (i64, u64)>,
    pending: BTreeMap<(String, String), FileChange>,
    deadline: Option<Instant>,
    truncated: bool,
    seq: u64,
    last_event_at: Option<u64>,
    stopped: bool,
}

type Batch = Arc<dyn Fn(&[FileChange], bool) + Send + Sync>;

/// One background polling thread (plus synchronous `poll_once`/`drain` for
/// tests and for the initial baseline).
pub struct PollingWatcher {
    specs: Arc<Vec<WatchSpec>>,
    interval: Duration,
    debounce: Duration,
    max_pending: usize,
    on_batch: Batch,
    state: Arc<Mutex<State>>,
    wake: Condvar,
    thread: Mutex<Option<JoinHandle<()>>>,
}

impl PollingWatcher {
    pub fn new(
        specs: Vec<WatchSpec>,
        interval: Duration,
        debounce: Duration,
        on_batch: Batch,
    ) -> Self {
        Self {
            specs: Arc::new(specs),
            interval: interval.max(Duration::from_millis(20)),
            debounce,
            max_pending: DEFAULT_MAX_PENDING,
            on_batch,
            state: Arc::new(Mutex::new(State::default())),
            wake: Condvar::new(),
            thread: Mutex::new(None),
        }
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, State> {
        self.state
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// Snapshot the current tree without queueing "created" events: the initial
    /// analysis already covers everything that exists.
    pub fn prime(&self) {
        let mut seen = HashMap::new();
        for spec in self.specs.iter() {
            let (found, _truncated) = scan_spec(spec);
            for (relative, fingerprint) in found {
                seen.insert((spec.name.clone(), relative), fingerprint);
            }
        }
        let mut state = self.lock();
        state.seen = seen;
        state.pending.clear();
        state.truncated = false;
        state.deadline = None;
    }

    pub fn start(self: &Arc<Self>) {
        let mut guard = self
            .thread
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some(handle) = guard.as_ref() {
            if !handle.is_finished() {
                return;
            }
        }
        self.lock().stopped = false;
        let this = Arc::clone(self);
        let handle = std::thread::Builder::new()
            .name("host-watch".into())
            .spawn(move || this.run_loop())
            .ok();
        *guard = handle;
    }

    pub fn stop(&self) {
        self.lock().stopped = true;
        self.wake.notify_all();
        let handle = self
            .thread
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .take();
        if let Some(handle) = handle {
            let _ = handle.join();
        }
    }

    pub fn is_watching(&self) -> bool {
        self.thread
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .as_ref()
            .map(|handle| !handle.is_finished())
            .unwrap_or(false)
    }

    pub fn status(&self) -> Value {
        let state = self.lock();
        json!({
            "watching": self.is_watching(),
            "intervalMs": self.interval.as_millis() as u64,
            "debounceMs": self.debounce.as_millis() as u64,
            "seq": state.seq,
            "pending": state.pending.len(),
            "truncated": state.truncated,
            "lastEventAt": state.last_event_at,
            "roots": self.specs.iter().map(WatchSpec::describe).collect::<Vec<_>>(),
        })
    }

    /// Scan every spec, diff against the previous scan, and queue changes.
    pub fn poll_once(&self) -> Vec<FileChange> {
        let mut current: HashMap<(String, String), (i64, u64)> = HashMap::new();
        let mut scan_truncated = false;
        for spec in self.specs.iter() {
            let (found, truncated) = scan_spec(spec);
            scan_truncated |= truncated;
            for (relative, fingerprint) in found {
                current.insert((spec.name.clone(), relative), fingerprint);
            }
        }

        let mut changes: Vec<FileChange> = Vec::new();
        let mut state = self.lock();
        for (key, fingerprint) in &current {
            match state.seen.get(key) {
                None => changes.push(FileChange {
                    root: key.0.clone(),
                    path: key.1.clone(),
                    kind: ChangeKind::Created,
                    mtime_ns: Some(fingerprint.0),
                    size: Some(fingerprint.1),
                }),
                Some(previous) if previous != fingerprint => changes.push(FileChange {
                    root: key.0.clone(),
                    path: key.1.clone(),
                    kind: ChangeKind::Changed,
                    mtime_ns: Some(fingerprint.0),
                    size: Some(fingerprint.1),
                }),
                Some(_) => {}
            }
        }
        for key in state.seen.keys() {
            if !current.contains_key(key) {
                changes.push(FileChange {
                    root: key.0.clone(),
                    path: key.1.clone(),
                    kind: ChangeKind::Deleted,
                    mtime_ns: None,
                    size: None,
                });
            }
        }
        state.seen = current;

        if scan_truncated {
            state.truncated = true;
        }
        for change in &changes {
            let key = (change.root.clone(), change.path.clone());
            if !state.pending.contains_key(&key) && state.pending.len() >= self.max_pending {
                state.truncated = true;
                continue;
            }
            state.pending.insert(key, change.clone());
        }
        if !changes.is_empty() || scan_truncated {
            state.deadline = Some(Instant::now() + self.debounce);
        }
        changes
    }

    /// Return the coalesced batch and reset the debounce window.
    pub fn drain(&self) -> (Vec<FileChange>, bool) {
        let mut state = self.lock();
        if state.pending.is_empty() && !state.truncated {
            return (Vec::new(), false);
        }
        let changes: Vec<FileChange> = state.pending.values().cloned().collect();
        state.pending.clear();
        let truncated = state.truncated;
        state.truncated = false;
        state.deadline = None;
        state.seq += 1;
        state.last_event_at = Some(
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|duration| duration.as_millis() as u64)
                .unwrap_or(0),
        );
        (changes, truncated)
    }

    fn run_loop(self: Arc<Self>) {
        let mut next_poll = Instant::now();
        loop {
            if self.lock().stopped {
                break;
            }
            let now = Instant::now();
            if now >= next_poll {
                let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                    self.poll_once();
                }));
                next_poll = Instant::now() + self.interval;
            }

            let state = self.lock();
            if state.stopped {
                break;
            }
            if let Some(deadline) = state.deadline {
                if Instant::now() >= deadline {
                    drop(state);
                    let (changes, truncated) = self.drain();
                    if !changes.is_empty() || truncated {
                        let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                            (self.on_batch)(&changes, truncated);
                        }));
                    }
                    next_poll = next_poll.max(Instant::now() + self.interval);
                    continue;
                }
            }
            let wake_at = match state.deadline {
                Some(deadline) => deadline.min(next_poll),
                None => next_poll,
            };
            let wait = wake_at.saturating_duration_since(Instant::now());
            if !wait.is_zero() {
                // Wait until the poll/debounce deadline or a stop notification.
                // Checking `stopped` under the same mutex makes the wakeup
                // sticky: a stop that happens before the wait cannot be lost.
                let _ = self
                    .wake
                    .wait_timeout(state, wait)
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
            }
        }
    }
}

impl Drop for PollingWatcher {
    fn drop(&mut self) {
        self.lock().stopped = true;
        self.wake.notify_all();
        if let Some(handle) = self
            .thread
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .take()
        {
            let _ = handle.join();
        }
    }
}

fn scan_spec(spec: &WatchSpec) -> (HashMap<String, (i64, u64)>, bool) {
    let mut files = HashMap::new();
    let mut truncated = false;

    for relative in &spec.exact_files {
        if let Ok(metadata) = std::fs::metadata(spec.root.join(relative)) {
            if metadata.is_file() {
                files.insert(relative.clone(), fingerprint(&metadata));
                if files.len() > spec.max_entries {
                    truncated = true;
                }
            }
        }
    }
    for prefix in &spec.include_prefixes {
        if walk(spec, &spec.root.join(prefix), &mut files) {
            truncated = true;
        }
    }
    for subdir in &spec.subdirs {
        if walk(spec, &spec.root.join(subdir), &mut files) {
            truncated = true;
        }
    }

    let walk_root = (!spec.extensions.is_empty()
        || !spec.include_names.is_empty()
        || spec.exact_files.is_empty())
        && spec.include_prefixes.is_empty()
        && spec.subdirs.is_empty();
    if walk_root && !truncated {
        truncated = walk(spec, &spec.root, &mut files);
    }
    (files, truncated)
}

fn fingerprint(metadata: &std::fs::Metadata) -> (i64, u64) {
    let mtime_ns = metadata
        .modified()
        .ok()
        .and_then(|time| time.duration_since(std::time::UNIX_EPOCH).ok())
        .map(|duration| duration.as_nanos() as i64)
        .unwrap_or(0);
    (mtime_ns, metadata.len())
}

/// Walk `base` recursively; returns true when `max_entries` was exceeded.
fn walk(spec: &WatchSpec, base: &Path, files: &mut HashMap<String, (i64, u64)>) -> bool {
    if !base.exists() {
        return false;
    }
    if base.is_file() {
        if let Ok(relative) = base.strip_prefix(&spec.root) {
            let relative = to_posix(relative);
            if matches(
                spec,
                &relative,
                base.file_name()
                    .and_then(|name| name.to_str())
                    .unwrap_or(""),
            ) {
                if let Ok(metadata) = std::fs::metadata(base) {
                    files.insert(relative, fingerprint(&metadata));
                }
            }
        }
        return false;
    }

    let mut stack = vec![base.to_path_buf()];
    while let Some(directory) = stack.pop() {
        let Ok(reader) = std::fs::read_dir(&directory) else {
            continue;
        };
        for item in reader.filter_map(Result::ok) {
            let path = item.path();
            let name = item.file_name().to_string_lossy().to_string();
            let Ok(file_type) = item.file_type() else {
                continue;
            };
            if file_type.is_dir() {
                if spec.exclude_dirs.iter().any(|excluded| excluded == &name)
                    || name.starts_with("~$")
                {
                    continue;
                }
                stack.push(path);
                continue;
            }
            let Ok(relative) = path.strip_prefix(&spec.root) else {
                continue;
            };
            let relative = to_posix(relative);
            if !matches(spec, &relative, &name) {
                continue;
            }
            let Ok(metadata) = std::fs::metadata(&path) else {
                continue;
            };
            if !metadata.is_file() {
                continue;
            }
            files.insert(relative, fingerprint(&metadata));
            if files.len() > spec.max_entries {
                return true;
            }
        }
    }
    false
}

fn matches(spec: &WatchSpec, relative: &str, name: &str) -> bool {
    if !spec.include_names.is_empty() {
        return spec
            .include_names
            .iter()
            .any(|pattern| glob_matches(pattern, name));
    }
    if spec.extensions.is_empty() {
        return true;
    }
    let lowered = relative.to_lowercase();
    spec.extensions
        .iter()
        .any(|extension| lowered.ends_with(&extension.to_lowercase()))
}

fn to_posix(path: &Path) -> String {
    path.components()
        .map(|component| component.as_os_str().to_string_lossy())
        .collect::<Vec<_>>()
        .join("/")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(label: &str) -> PathBuf {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let path = std::env::temp_dir().join(format!(
            "autotest-host-watch-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&path).expect("temp dir");
        path
    }

    fn spec(root: &Path) -> WatchSpec {
        let mut spec = WatchSpec::new("root", root);
        spec.extensions = vec![".py".to_string()];
        spec
    }

    fn watcher(root: &Path) -> PollingWatcher {
        PollingWatcher::new(
            vec![spec(root)],
            Duration::from_millis(50),
            Duration::from_millis(10),
            Arc::new(|_changes: &[FileChange], _truncated: bool| {}),
        )
    }

    #[test]
    fn detects_create_change_delete_after_prime() {
        let root = temp_dir("detect");
        let watched = watcher(&root);
        watched.prime();

        std::fs::write(root.join("a.py"), "a = 1\n").expect("create");
        let changes = watched.poll_once();
        assert_eq!(changes.len(), 1);
        assert_eq!(changes[0].path, "a.py");
        assert_eq!(changes[0].kind, ChangeKind::Created);

        std::thread::sleep(Duration::from_millis(20));
        std::fs::write(root.join("a.py"), "a = 2\n").expect("modify");
        let changes = watched.poll_once();
        assert_eq!(changes.len(), 1);
        assert_eq!(changes[0].kind, ChangeKind::Changed);

        std::fs::remove_file(root.join("a.py")).expect("delete");
        let changes = watched.poll_once();
        assert_eq!(changes.len(), 1);
        assert_eq!(changes[0].kind, ChangeKind::Deleted);
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn filters_extensions_and_excluded_directories() {
        let root = temp_dir("filter");
        std::fs::create_dir_all(root.join(".git")).expect("git dir");
        std::fs::create_dir_all(root.join("__pycache__")).expect("cache dir");
        std::fs::write(root.join("notes.txt"), "x").expect("txt");
        std::fs::write(root.join(".git").join("config.py"), "x").expect("git file");
        std::fs::write(root.join("__pycache__").join("m.py"), "x").expect("cache file");
        std::fs::write(root.join("real.py"), "x").expect("py");

        let watched = watcher(&root);
        watched.prime();
        let (found, truncated) = scan_spec(&spec(&root));
        assert!(!truncated);
        assert_eq!(
            found.keys().cloned().collect::<Vec<_>>(),
            vec!["real.py".to_string()]
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn drain_coalesces_and_resets() {
        let root = temp_dir("drain");
        let watched = watcher(&root);
        watched.prime();
        std::fs::write(root.join("a.py"), "a\n").expect("write");
        watched.poll_once();
        let (changes, truncated) = watched.drain();
        assert_eq!(changes.len(), 1);
        assert!(!truncated);
        let (again, _) = watched.drain();
        assert!(again.is_empty());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_truncated_scan_marks_the_batch() {
        let root = temp_dir("truncate");
        let mut spec = spec(&root);
        spec.max_entries = 1;
        let watched = PollingWatcher::new(
            vec![spec],
            Duration::from_millis(50),
            Duration::from_millis(10),
            Arc::new(|_changes: &[FileChange], _truncated: bool| {}),
        );
        std::fs::write(root.join("a.py"), "a\n").expect("a");
        std::fs::write(root.join("b.py"), "b\n").expect("b");
        watched.poll_once();
        let (changes, truncated) = watched.drain();
        assert!(truncated);
        // The scan records the entry that crossed the cap, then stops.
        assert_eq!(changes.len(), 2);
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn the_background_thread_reports_a_batch() {
        let root = temp_dir("thread");
        let seen = Arc::new(Mutex::new(Vec::<String>::new()));
        let sink = Arc::clone(&seen);
        let watched = Arc::new(PollingWatcher::new(
            vec![spec(&root)],
            Duration::from_millis(40),
            Duration::from_millis(20),
            Arc::new(move |changes: &[FileChange], _truncated: bool| {
                let mut seen = sink.lock().expect("seen");
                for change in changes {
                    seen.push(change.path.clone());
                }
            }),
        ));
        watched.prime();
        watched.start();
        assert!(watched.is_watching());
        std::fs::write(root.join("live.py"), "x\n").expect("write");
        let deadline = Instant::now() + Duration::from_secs(3);
        while Instant::now() < deadline && seen.lock().expect("seen").is_empty() {
            std::thread::sleep(Duration::from_millis(20));
        }
        watched.stop();
        assert!(!watched.is_watching());
        assert_eq!(
            seen.lock().expect("seen").as_slice(),
            ["live.py".to_string()]
        );
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn stop_wakes_a_watcher_blocked_on_a_long_interval() {
        let root = temp_dir("stop-wake");
        let watched = Arc::new(PollingWatcher::new(
            vec![spec(&root)],
            Duration::from_secs(30),
            Duration::from_millis(20),
            Arc::new(|_changes: &[FileChange], _truncated: bool| {}),
        ));
        watched.prime();
        watched.start();
        // Let the loop finish its initial scan and enter the condvar wait.
        std::thread::sleep(Duration::from_millis(50));
        let at = Instant::now();
        watched.stop();
        assert!(
            at.elapsed() < Duration::from_secs(1),
            "stop waited for the polling interval"
        );
        assert!(!watched.is_watching());
        let _ = std::fs::remove_dir_all(&root);
    }
}
