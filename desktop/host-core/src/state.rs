//! One open project: roots + implicit engine + path policy.
//!
//! Opening a project is where the pieces built so far meet:
//!
//! 1. read the roots from the machine-local configuration (a legacy descriptor
//!    may seed them for projects another tool created);
//! 2. attach the bundled pytest engine as app code;
//! 3. build the [`PathPolicy`] from the declared roots plus the engine's
//!    `authoring` root kinds;
//! 4. limit writes to the roots the engine declares as authorable. The bundled
//!    engine is app code, so there is no separate trust or registry state.
//!
//! The host exposes this state through typed commands; once the legacy `rpc`
//! channel is switched over, the same state answers `fs.*` and `git.status`.

use std::path::{Path, PathBuf};

use std::collections::BTreeMap;

use serde_json::{json, Value};

use super::appdata;
use super::edit::{no_snapshot, EditBackups};
use super::error::HostError;
use super::fs;
use super::git;
use super::manifest::{load_manifest, EngineManifest};
use super::paths::PathPolicy;
use super::project::ProjectFileV2;

/// Builtin engine id; the engine ships next to the application.
pub const BUILTIN_ENGINE_ID: &str = "builtin-pytest";

/// A project that passed root/engine validation.
#[derive(Debug)]
pub struct HostProject {
    pub root: PathBuf,
    pub file: ProjectFileV2,
    pub engine: Option<EngineManifest>,
    pub policy: PathPolicy,
    pub app_data: PathBuf,
    pub backups: EditBackups,
}

impl HostProject {
    /// Open a project directory, deriving roots and the pytest engine when the
    /// machine-local configuration has none yet.
    ///
    /// The app-data configuration is the source of truth for roots; a legacy
    /// descriptor in `.autotest/` is only read as a fallback. The bundled
    /// engine is implicit and never needs to be written into the project.
    /// Nothing in the project directory is required to be writable: a
    /// read-only checkout still opens with its configured roots.
    pub fn open_or_materialize(
        project_root: &Path,
        app_data: &Path,
        builtin_candidates: &[PathBuf],
    ) -> Result<Self, HostError> {
        let root = canonical_project_root(project_root)?;
        let store = super::project_config::ProjectConfigStore::new(app_data);
        let config = store.get(&root);
        let descriptor =
            super::project::load_project_file(&root).map_err(|error| error.to_host_error())?;

        // Roots: the machine-local configuration wins; a descriptor created
        // by another tool fills in when no roots are saved yet. Only when both
        // are empty do we scan the directory for pytest evidence.
        let mut roots = match &config {
            Some(config) if !config.roots.is_empty() => config.roots.clone(),
            _ => descriptor
                .as_ref()
                .map(|file| file.roots.clone())
                .unwrap_or_default(),
        };
        if roots.is_empty() {
            roots = super::autobind::detect_pytest_roots(&root).unwrap_or_default();
        }

        // Save the derived roots app-side so the next open needs no scan. The
        // project directory may be read-only; that must not stop the open.
        let roots_changed = config.as_ref().is_none_or(|config| config.roots != roots);
        if !roots.is_empty() && roots_changed {
            let mut store = super::project_config::ProjectConfigStore::new(app_data);
            store.set(
                &root,
                roots.clone(),
                super::project_config::PythonChoice(None),
                None,
            );
        }

        if roots.is_empty() && config.is_none() && descriptor.is_none() {
            return Self::open_read_only(&root, app_data);
        }
        Self::open(&root, app_data, builtin_candidates)
    }

    /// Open a directory with no roots and no engine, without writing anything.
    ///
    /// This is the read-only fallback for a directory that has neither pytest
    /// evidence nor a saved configuration: no engine and no roots.
    pub fn open_read_only(project_root: &Path, app_data: &Path) -> Result<Self, HostError> {
        let root = project_root.canonicalize().map_err(|error| {
            HostError::new(
                "E_PROJECT_NOT_FOUND",
                format!(
                    "项目路径不存在或不可访问：{}（{error}）",
                    project_root.display()
                ),
            )
        })?;
        let root = super::paths::simplify_path(root);
        if !root.is_dir() {
            return Err(HostError::new(
                "E_PROJECT_INVALID",
                format!("项目路径不是目录：{}", root.display()),
            ));
        }
        let file = ProjectFileV2 {
            path: super::project::project_file_path(&root),
            roots: Vec::new(),
        };
        let policy =
            PathPolicy::build(&root, None, &[], &[]).map_err(|error| error.to_host_error())?;
        Ok(Self {
            root: root.clone(),
            file,
            engine: None,
            policy,
            app_data: app_data.to_path_buf(),
            backups: EditBackups::new(&root),
        })
    }

    /// Open `project_root` with `builtin_candidates` searched for the bundled
    /// engine (environment variable first, then the packaged resource path).
    pub fn open(
        project_root: &Path,
        app_data: &Path,
        builtin_candidates: &[PathBuf],
    ) -> Result<Self, HostError> {
        let root = canonical_project_root(project_root)?;
        let config = super::project_config::ProjectConfigStore::new(app_data).get(&root);
        let descriptor =
            super::project::load_project_file(&root).map_err(|error| error.to_host_error())?;
        if config.is_none() && descriptor.is_none() {
            return Err(HostError::new(
                "E_PROJECT_INVALID",
                format!(
                    "项目没有保存根配置：{}（请先在应用中打开或配置该项目）",
                    root.display()
                ),
            ));
        }

        // The saved configuration is authoritative; the descriptor is only a
        // fallback for projects without app-data state (another machine/tool).
        let roots = config
            .as_ref()
            .filter(|config| !config.roots.is_empty())
            .map(|config| config.roots.clone())
            .or_else(|| descriptor.as_ref().map(|file| file.roots.clone()))
            .unwrap_or_default();
        // The bundled engine is app code: attach it whenever the project has
        // configured roots (or pytest evidence that was derived into roots).
        // Project-level engine ids (old descriptors / configs) are ignored:
        // the application ships exactly one engine and projects do not bind it.
        let engine = if roots.is_empty() {
            None
        } else {
            bundled_engine(builtin_candidates)
        };
        let kinds: Vec<String> = engine
            .as_ref()
            .map(EngineManifest::authoring_kinds)
            .unwrap_or_default();
        let kind_refs: Vec<&str> = kinds.iter().map(String::as_str).collect();

        let file = ProjectFileV2 {
            path: super::project::project_file_path(&root),
            roots,
        };
        let policy = PathPolicy::build(
            &root,
            engine.as_ref().map(EngineManifest::root),
            &file.roots,
            &kind_refs,
        )
        .map_err(|error| error.to_host_error())?;

        let backups = EditBackups::new(&root);
        Ok(Self {
            root,
            file,
            engine,
            policy,
            app_data: app_data.to_path_buf(),
            backups,
        })
    }

    /// True when this project is the one opened at `path`.
    pub fn is_open_for(&self, path: &Path) -> bool {
        let candidate =
            super::paths::simplify_path(path.canonicalize().unwrap_or_else(|_| path.to_path_buf()));
        candidate == self.root
    }

    pub fn describe(&self) -> Value {
        let available: Option<BTreeMap<&str, bool>> = self
            .engine
            .as_ref()
            .map(|manifest| manifest.available().into_iter().collect());
        json!({
            "project": {
                "root": self.root.to_string_lossy(),
                "roots": self.file.roots.iter().map(|root| json!({
                    "id": root.id,
                    "kind": root.kind,
                    "path": root.path,
                })).collect::<Vec<_>>(),
                "file": self.file.describe(),
            },
            "engine": self.engine.as_ref().map(|manifest| json!({
                "id": manifest.id,
                "name": manifest.name,
                "version": manifest.version,
                "kind": manifest.kind,
                "protocol": format!("{}.{}", manifest.protocol.0, manifest.protocol.1),
                "root": manifest.root().to_string_lossy(),
                "profile": manifest.profile(),
                "capabilities": manifest.capabilities(),
                "available": available,
            })),
            "policy": self.policy.describe(),
        })
    }

    // -- files -------------------------------------------------------------

    pub fn fs_stat(&self, root_id: Option<&str>, path: &str) -> Result<Value, HostError> {
        fs::stat(&self.policy, root_id, path)
    }

    pub fn fs_read_text(&self, root_id: Option<&str>, path: &str) -> Result<Value, HostError> {
        fs::read_text(&self.policy, root_id, path)
    }

    pub fn fs_list(
        &self,
        root_id: Option<&str>,
        path: &str,
        recursive: bool,
        globs: &[String],
        limit: usize,
    ) -> Result<Value, HostError> {
        fs::list(&self.policy, root_id, path, recursive, globs, limit)
    }

    pub fn fs_write_text(
        &self,
        root_id: Option<&str>,
        path: &str,
        text: &str,
        expected_version: Option<&str>,
        clear_read_only: bool,
    ) -> Result<Value, HostError> {
        self.require_engine_for_write()?;
        // Snapshot before writing so `edit.undo` can restore the previous
        // content; a failed snapshot must never fail the write itself.
        if let Ok(resolved) = self.policy.resolve_write(root_id, path) {
            let relative = self
                .policy
                .project_relative(&resolved.root_id, &resolved.relative);
            let _ = self.backups.snapshot(&relative, &resolved.path);
        }
        fs::write_text(
            &self.policy,
            root_id,
            path,
            text,
            expected_version,
            clear_read_only,
        )
    }

    /// `edit.undo`: restore the newest snapshot of one file.
    pub fn undo(&self, root_id: Option<&str>, path: &str) -> Result<Value, HostError> {
        self.require_engine_for_write()?;
        let resolved = self
            .policy
            .resolve_write(root_id, path)
            .map_err(|error| error.to_host_error())?;
        let relative = self
            .policy
            .project_relative(&resolved.root_id, &resolved.relative);
        self.backups
            .undo(&relative)
            .ok_or_else(|| no_snapshot(&relative))
    }

    fn require_engine_for_write(&self) -> Result<(), HostError> {
        if self.engine.is_some() {
            return Ok(());
        }
        Err(HostError::new(
            "E_ENGINE_NOT_FOUND",
            "当前项目没有可用的 pytest 引擎，只能只读查看",
        ))
    }

    // -- git ---------------------------------------------------------------

    pub fn git_status(&self) -> Value {
        git::status(&self.root)
    }

    /// `git.diff`: resolve a project path, then diff its repo-relative form.
    pub fn git_diff(&self, root_id: Option<&str>, path: &str) -> Result<Value, HostError> {
        let resolved = self
            .policy
            .resolve(root_id, path)
            .map_err(|error| error.to_host_error())?;
        let status = git::status(&self.root);
        let relative = if status
            .get("available")
            .and_then(Value::as_bool)
            .unwrap_or(false)
        {
            status
                .get("root")
                .and_then(Value::as_str)
                .and_then(|root| resolved.path.strip_prefix(Path::new(root)).ok())
                .map(|relative| {
                    relative
                        .components()
                        .map(|component| component.as_os_str().to_string_lossy())
                        .collect::<Vec<_>>()
                        .join("/")
                })
        } else {
            None
        };
        Ok(git::diff(&self.root, relative.as_deref()))
    }
}

fn canonical_project_root(project_root: &Path) -> Result<PathBuf, HostError> {
    let root = project_root.canonicalize().map_err(|error| {
        HostError::new(
            "E_PROJECT_NOT_FOUND",
            format!(
                "项目路径不存在或不可访问：{}（{error}）",
                project_root.display()
            ),
        )
    })?;
    let root = super::paths::simplify_path(root);
    if !root.is_dir() {
        return Err(HostError::new(
            "E_PROJECT_INVALID",
            format!("项目路径不是目录：{}", root.display()),
        ));
    }
    Ok(root)
}

/// The bundled pytest engine, or `None` when the app resource is unavailable.
fn bundled_engine(builtin_candidates: &[PathBuf]) -> Option<EngineManifest> {
    let root = appdata::builtin_engine_root(builtin_candidates)?;
    let manifest = load_manifest(&root).ok()?;
    (manifest.id == BUILTIN_ENGINE_ID).then_some(manifest)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::project::{write_project_file, ProjectRoot as Root};

    fn temp_dir(label: &str) -> PathBuf {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let path = std::env::temp_dir().join(format!(
            "autotest-host-state-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&path).expect("create temp dir");
        path
    }

    fn builtin_engine() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("..")
            .join("..")
            .join("engines")
            .join("builtin-pytest")
    }

    struct Fixture {
        root: PathBuf,
        app_data: PathBuf,
    }

    impl Drop for Fixture {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.root);
            let _ = std::fs::remove_dir_all(&self.app_data);
        }
    }

    fn fixture(label: &str) -> Fixture {
        let base = temp_dir(label);
        let root = base.join("project");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(root.join("tests")).expect("tests");
        std::fs::create_dir_all(root.join("test_data")).expect("data");
        write_project_file(
            &root,
            &[
                Root {
                    id: "tests".into(),
                    kind: "testCase".into(),
                    path: "tests".into(),
                },
                Root {
                    id: "test_data".into(),
                    kind: "testData".into(),
                    path: "test_data".into(),
                },
            ],
            None,
        )
        .expect("write project file");
        Fixture { root, app_data }
    }

    #[test]
    fn opens_from_project_config_without_generating_a_descriptor() {
        let base = temp_dir("materialize");
        let root = base.join("project");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(root.join("tests")).expect("tests");
        std::fs::create_dir_all(root.join("test_data")).expect("data");
        let roots = vec![
            Root {
                id: "tests".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            },
            Root {
                id: "test_data".into(),
                kind: "testData".into(),
                path: "test_data".into(),
            },
        ];
        crate::project_config::ProjectConfigStore::new(&app_data).set(
            &root,
            roots,
            crate::project_config::PythonChoice(None),
            None,
        );
        assert!(!crate::project::project_file_path(&root).is_file());
        let host = HostProject::open_or_materialize(&root, &app_data, &[builtin_engine()])
            .expect("materialize");
        assert!(
            !crate::project::project_file_path(&root).is_file(),
            "bundled-engine projects use app-data config only"
        );
        assert_eq!(
            host.engine.as_ref().map(|manifest| manifest.id.as_str()),
            Some("builtin-pytest")
        );
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn without_descriptor_or_config_opens_read_only() {
        let base = temp_dir("no-config");
        let root = base.join("project");
        std::fs::create_dir_all(&root).expect("project");
        let host =
            HostProject::open_or_materialize(&root, &base.join("appdata"), &[builtin_engine()])
                .expect("read-only open");
        assert!(host.engine.is_none());
        assert!(host.file.roots.is_empty());
        assert!(
            !crate::project::project_file_path(&root).is_file(),
            "a directory without pytest evidence opens without writing a descriptor"
        );
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn read_only_open_writes_nothing_and_has_no_engine() {
        let base = temp_dir("read-only");
        let root = base.join("project");
        std::fs::create_dir_all(&root).expect("project");
        let host = HostProject::open_read_only(&root, &base.join("appdata")).expect("open");
        assert!(host.engine.is_none());
        assert!(host.file.roots.is_empty());
        assert!(!crate::project::project_file_path(&root).is_file());
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn without_an_engine_reads_work_but_writes_report_no_engine() {
        let base = temp_dir("no-engine-write");
        let root = base.join("project");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(root.join("tests")).expect("tests");
        std::fs::write(
            root.join("tests").join("test_a.py"),
            "def test_a():\n    pass\n",
        )
        .expect("case");
        let root = root.canonicalize().expect("canonical project");
        let roots = vec![Root {
            id: "cases".into(),
            kind: "testCase".into(),
            path: "tests".into(),
        }];
        let file = ProjectFileV2 {
            path: crate::project::project_file_path(&root),
            roots: roots.clone(),
        };
        let policy = PathPolicy::build(&root, None, &roots, &[]).expect("read-only policy");
        let host = HostProject {
            root: root.clone(),
            file,
            engine: None,
            policy,
            app_data,
            backups: EditBackups::new(&root),
        };

        let read = host
            .fs_read_text(Some("cases"), "test_a.py")
            .expect("read works without an engine");
        assert_eq!(read["text"], "def test_a():\n    pass\n");

        let write = host
            .fs_write_text(Some("cases"), "test_a.py", "x = 1\n", None, false)
            .expect_err("write needs an engine");
        assert_eq!(write.code, "E_ENGINE_NOT_FOUND");
        let undo = host
            .undo(Some("cases"), "test_a.py")
            .expect_err("undo needs an engine");
        assert_eq!(undo.code, "E_ENGINE_NOT_FOUND");
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn detects_pytest_roots_without_writing_a_descriptor() {
        let base = temp_dir("autobind");
        let root = base.join("project");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(root.join("tests")).expect("tests");
        std::fs::write(
            root.join("tests").join("test_users.py"),
            "def test_x():\n    pass\n",
        )
        .expect("test file");
        let host = HostProject::open_or_materialize(&root, &app_data, &[builtin_engine()])
            .expect("auto bind");
        assert!(!crate::project::project_file_path(&root).is_file());
        assert_eq!(
            host.engine.as_ref().map(|manifest| manifest.id.as_str()),
            Some("builtin-pytest")
        );
        assert!(host
            .file
            .roots
            .iter()
            .any(|root| root.kind == "testCase" && root.path == "tests"));
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn a_saved_pytest_project_uses_the_implicit_bundled_engine() {
        // The「添加项目」form saves roots only; the engine is not part of the
        // project. Reopening must use the bundled engine and keep the
        // descriptor free of an engine binding.
        let base = temp_dir("autobind-saved");
        let root = base.join("project");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(root.join("tests")).expect("tests");
        std::fs::write(
            root.join("tests").join("test_users.py"),
            "def test_x():\n    pass\n",
        )
        .expect("test file");
        let roots = vec![Root {
            id: "cases".into(),
            kind: "testCase".into(),
            path: "tests".into(),
        }];
        crate::project_config::ProjectConfigStore::new(&app_data).set(
            &root,
            roots.clone(),
            crate::project_config::PythonChoice(None),
            None,
        );
        write_project_file(&root, &roots, None).expect("descriptor");

        let host = HostProject::open_or_materialize(&root, &app_data, &[builtin_engine()])
            .expect("reopen");
        assert_eq!(
            host.engine.as_ref().map(|manifest| manifest.id.as_str()),
            Some(BUILTIN_ENGINE_ID)
        );
        assert_eq!(
            host.file
                .roots
                .iter()
                .map(|root| root.id.as_str())
                .collect::<Vec<_>>(),
            vec!["cases"]
        );
        let config = crate::project_config::ProjectConfigStore::new(&app_data)
            .get(&root)
            .expect("saved configuration");
        assert_eq!(config.roots.len(), 1);
        let text = std::fs::read_to_string(crate::project::project_file_path(&root))
            .expect("descriptor text");
        assert!(!text.contains("builtin-pytest"), "{text}");
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn opens_from_saved_config_without_a_descriptor_or_engine_field() {
        let base = temp_dir("config-only");
        let root = base.join("project");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(root.join("tests")).expect("tests");
        let roots = vec![Root {
            id: "tests".into(),
            kind: "testCase".into(),
            path: "tests".into(),
        }];
        crate::project_config::ProjectConfigStore::new(&app_data).set(
            &root,
            roots,
            crate::project_config::PythonChoice(None),
            None,
        );
        assert!(!crate::project::project_file_path(&root).is_file());

        // A read-only checkout may have no descriptor at all: app-data config
        // is enough to open with the implicit bundled engine.
        let host = HostProject::open(&root, &app_data, &[builtin_engine()])
            .expect("open from config only");
        assert_eq!(
            host.engine.as_ref().map(|manifest| manifest.id.as_str()),
            Some(BUILTIN_ENGINE_ID)
        );
        assert_eq!(host.file.roots.len(), 1);
        assert!(!crate::project::project_file_path(&root).is_file());
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn saved_roots_attach_the_implicit_engine_without_an_engine_field() {
        let base = temp_dir("no-autobind");
        let root = base.join("project");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(&root).expect("project");
        std::fs::write(root.join("notes.txt"), "hello").expect("file");
        let roots = vec![Root {
            id: "code".into(),
            kind: "code".into(),
            path: ".".into(),
        }];
        crate::project_config::ProjectConfigStore::new(&app_data).set(
            &root,
            roots.clone(),
            crate::project_config::PythonChoice(None),
            None,
        );
        write_project_file(&root, &roots, None).expect("descriptor");

        let host =
            HostProject::open_or_materialize(&root, &app_data, &[builtin_engine()]).expect("open");
        assert_eq!(
            host.engine.as_ref().map(|manifest| manifest.id.as_str()),
            Some(BUILTIN_ENGINE_ID),
            "configured roots are enough to use the bundled engine"
        );
        let config = crate::project_config::ProjectConfigStore::new(&app_data)
            .get(&root)
            .expect("saved configuration");
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn opens_a_project_with_the_bundled_engine() {
        let fixture = fixture("open");
        let project = HostProject::open(&fixture.root, &fixture.app_data, &[builtin_engine()])
            .expect("open project");
        assert_eq!(project.file.roots.len(), 2);
        assert_eq!(
            project.engine.as_ref().map(|engine| engine.id.as_str()),
            Some(BUILTIN_ENGINE_ID)
        );
        assert!(project.policy.writable("tests"));

        let description = project.describe();
        assert!(description["project"].get("engineId").is_none());
        assert_eq!(description["engine"]["id"], BUILTIN_ENGINE_ID);
        assert_eq!(description["engine"]["profile"], "full");
        assert!(description.get("trust").is_none());
        assert!(description["engine"].get("trusted").is_none());
        assert_eq!(
            description["policy"]["roots"].as_array().map(Vec::len),
            Some(3) // two project roots + engine
        );
    }

    #[test]
    fn the_bundled_engine_allows_authoring_writes() {
        let fixture = fixture("trust");
        std::fs::write(
            fixture.root.join("tests").join("a.py"),
            "def test_a():\n    pass\n",
        )
        .expect("write case");

        let project = HostProject::open(&fixture.root, &fixture.app_data, &[builtin_engine()])
            .expect("open project");
        let read = project
            .fs_read_text(Some("tests"), "a.py")
            .expect("read works");
        assert_eq!(read["text"], "def test_a():\n    pass\n");
        assert_eq!(read["rootId"], "tests");

        let written = project
            .fs_write_text(Some("tests"), "a.py", "x = 1\n", None, false)
            .expect("bundled engine write");
        assert_eq!(written["version"], crate::textio::text_version("x = 1\n"));
    }

    #[test]
    fn stat_list_and_git_use_the_policy_and_root() {
        crate::isolate_git_discovery();
        let fixture = fixture("fs");
        std::fs::write(fixture.root.join("tests").join("a.py"), "a\n").expect("file");
        let project =
            HostProject::open(&fixture.root, &fixture.app_data, &[builtin_engine()]).expect("open");

        let stat = project.fs_stat(Some("tests"), "a.py").expect("stat");
        assert_eq!(stat["exists"], true);
        assert_eq!(stat["rootId"], "tests");

        let listing = project
            .fs_list(Some("tests"), ".", false, &[], 100)
            .expect("list");
        assert_eq!(listing["entries"].as_array().map(Vec::len), Some(1));

        let git = project.git_status();
        assert_eq!(git["available"], false, "temp project is not a repository");
    }

    #[test]
    fn a_missing_descriptor_is_rejected() {
        let directory = temp_dir("missing");
        let error = HostProject::open(&directory, &directory.join("appdata"), &[])
            .expect_err("missing descriptor");
        assert_eq!(error.code, "E_PROJECT_INVALID");
        let _ = std::fs::remove_dir_all(&directory);
    }

    #[test]
    fn a_legacy_descriptor_engine_id_does_not_choose_the_engine() {
        let base = temp_dir("ghost");
        let root = base.join("project");
        let app_data = base.join("appdata");
        std::fs::create_dir_all(root.join("tests")).expect("tests");
        write_project_file(
            &root,
            &[Root {
                id: "tests".into(),
                kind: "testCase".into(),
                path: "tests".into(),
            }],
            Some("ghost-engine"),
        )
        .expect("legacy descriptor");
        let host = HostProject::open(&root, &app_data, &[builtin_engine()]).expect("open");
        assert_eq!(
            host.engine.as_ref().map(|manifest| manifest.id.as_str()),
            Some(BUILTIN_ENGINE_ID),
            "the legacy engine field is metadata, not a binding"
        );
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn is_open_for_compares_canonical_roots() {
        let fixture = fixture("same");
        let project =
            HostProject::open(&fixture.root, &fixture.app_data, &[builtin_engine()]).expect("open");
        assert!(project.is_open_for(&fixture.root));
        assert!(!project.is_open_for(&fixture.root.join("tests")));
    }
}
