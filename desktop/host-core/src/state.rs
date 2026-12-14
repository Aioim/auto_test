//! One open project: descriptor + engine + trust + path policy.
//!
//! Opening a project is where the pieces built so far meet:
//!
//! 1. read `.autotest/autotest.project.yaml` (roots come from the user's
//!    configuration, never from an engine's directory conventions);
//! 2. resolve the bound engine (bundled package or a registered one) and load
//!    its manifest;
//! 3. build the [`PathPolicy`] from the declared roots plus the engine's
//!    `authoring` root kinds;
//! 4. check the trust record — writes stay blocked until the engine is trusted.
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
use super::project::{load_project_file, ProjectFileV2};
use super::registry::Registry;
use super::trust::{EngineTrust, TrustScope, TrustState};

/// Builtin engine id; it lives next to the application, not in the registry.
pub const BUILTIN_ENGINE_ID: &str = "builtin-pytest";

/// A project that passed descriptor + engine validation.
#[derive(Debug)]
pub struct HostProject {
    pub root: PathBuf,
    pub file: ProjectFileV2,
    pub engine: Option<EngineManifest>,
    pub policy: PathPolicy,
    pub trust: TrustState,
    pub app_data: PathBuf,
    pub backups: EditBackups,
}

impl HostProject {
    /// Open an existing descriptor, or materialize one from `projects.json`
    /// when the descriptor was removed but the machine-local config remains.
    ///
    /// A pytest project without a bound engine (for example right after the
    /// 「添加项目」form saved its roots) is bound to the bundled engine first:
    /// saving roots must not turn a runnable project read-only.
    pub fn open_or_materialize(
        project_root: &Path,
        app_data: &Path,
        builtin_candidates: &[PathBuf],
    ) -> Result<Self, HostError> {
        Self::auto_bind_builtin(project_root, app_data, builtin_candidates);
        if super::project::project_file_path(project_root).is_file() {
            return Self::open(project_root, app_data, builtin_candidates);
        }
        let store = super::project_config::ProjectConfigStore::new(app_data);
        let Some(config) = store.get(project_root) else {
            let detected = super::autobind::detect_pytest_roots(project_root);
            let engine_id = match &detected {
                Some(_) => {
                    let Some(engine_root) = super::appdata::builtin_engine_root(builtin_candidates)
                    else {
                        return Self::open_read_only(project_root, app_data);
                    };
                    let manifest = match super::manifest::load_manifest(&engine_root) {
                        Ok(manifest) => manifest,
                        Err(_) => {
                            return Self::open_read_only(project_root, app_data);
                        }
                    };
                    Some(manifest.id)
                }
                None => None,
            };
            let roots = detected.unwrap_or_default();
            super::project_config::ProjectConfigStore::new(app_data).set(
                project_root,
                engine_id.clone(),
                roots.clone(),
                super::project_config::PythonChoice(None),
                None,
            );
            if super::project::write_project_file(project_root, &roots, engine_id.as_deref())
                .is_err()
            {
                return Self::open_read_only(project_root, app_data);
            }
            return Self::open(project_root, app_data, builtin_candidates);
        };
        if super::project::write_project_file(
            project_root,
            &config.roots,
            config.engine_id.as_deref(),
        )
        .is_err()
        {
            return Self::open_read_only(project_root, app_data);
        }
        Self::open(project_root, app_data, builtin_candidates)
    }

    /// Bind the bundled pytest engine when the directory looks like a pytest
    /// project and neither the saved configuration nor the descriptor names an
    /// engine.
    ///
    /// Mirrors the sidecar's `_auto_configure_builtin`: the 「添加项目」form
    /// saves roots without an engine id (the product has no engine picker), so
    /// the next open has to pick the bundled engine back up. Nothing is
    /// written for directories without pytest evidence, and a read-only project
    /// directory keeps its previous configuration.
    fn auto_bind_builtin(project_root: &Path, app_data: &Path, builtin_candidates: &[PathBuf]) {
        let config = super::project_config::ProjectConfigStore::new(app_data).get(project_root);
        if config
            .as_ref()
            .is_some_and(|config| config.engine_id.is_some())
        {
            return;
        }
        let descriptor = match super::project::load_project_file(project_root) {
            Ok(descriptor) => descriptor,
            // Let `open` report the malformed / v1 descriptor itself.
            Err(_) => return,
        };
        if config.is_none()
            && descriptor
                .as_ref()
                .is_some_and(|file| file.engine_id.is_some())
        {
            return;
        }
        let Some(detected) = super::autobind::detect_pytest_roots(project_root) else {
            return;
        };
        let Some(engine_root) = super::appdata::builtin_engine_root(builtin_candidates) else {
            return;
        };
        let Ok(manifest) = super::manifest::load_manifest(&engine_root) else {
            return;
        };
        if manifest.id != BUILTIN_ENGINE_ID {
            return;
        }
        // The user's configured roots win; only a project with no roots yet
        // gets the roots derived from the pytest scan.
        let roots = config
            .as_ref()
            .map(|config| config.roots.clone())
            .or_else(|| descriptor.map(|file| file.roots))
            .unwrap_or_default();
        let roots = if roots.is_empty() { detected } else { roots };
        let mut store = super::project_config::ProjectConfigStore::new(app_data);
        store.set(
            project_root,
            Some(manifest.id.clone()),
            roots.clone(),
            super::project_config::PythonChoice(None),
            None,
        );
        if super::project::write_project_file(project_root, &roots, Some(&manifest.id)).is_err() {
            // Read-only project directory: restore the previous configuration
            // so the saved state and the descriptor do not drift apart.
            match config {
                Some(previous) => {
                    store.set(
                        project_root,
                        previous.engine_id,
                        previous.roots,
                        super::project_config::PythonChoice(None),
                        None,
                    );
                }
                None => {
                    store.remove(project_root);
                }
            }
        }
    }

    /// Open a directory without a descriptor, without writing anything.
    ///
    /// This is the read-only fallback for unwritable directories (or when the
    /// bundled engine cannot be resolved): no engine, no roots, untrusted.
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
            engine_id: None,
            roots: Vec::new(),
        };
        let policy =
            PathPolicy::build(&root, None, &[], &[]).map_err(|error| error.to_host_error())?;
        Ok(Self {
            root: root.clone(),
            file,
            engine: None,
            policy,
            trust: TrustState::untrusted(TrustScope::Installed),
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

        let file = load_project_file(&root)
            .map_err(|error| error.to_host_error())?
            .ok_or_else(|| {
                HostError::new(
                    "E_PROJECT_INVALID",
                    format!(
                        "项目文件不存在：{}（请先在应用中打开该项目）",
                        super::project::project_file_path(&root).display()
                    ),
                )
            })?;

        let engine = resolve_engine(file.engine_id.as_deref(), app_data, builtin_candidates)?;
        let kinds: Vec<String> = engine
            .as_ref()
            .map(EngineManifest::authoring_kinds)
            .unwrap_or_default();
        let kind_refs: Vec<&str> = kinds.iter().map(String::as_str).collect();
        let policy = PathPolicy::build(
            &root,
            engine.as_ref().map(EngineManifest::root),
            &file.roots,
            &kind_refs,
        )
        .map_err(|error| error.to_host_error())?;

        let trust = match &engine {
            Some(manifest) => EngineTrust::new(app_data).check(manifest, TrustScope::Installed),
            None => TrustState::untrusted(TrustScope::Installed),
        };

        let backups = EditBackups::new(&root);
        Ok(Self {
            root,
            file,
            engine,
            policy,
            trust,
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
                "engineId": self.file.engine_id,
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
                "trusted": self.trust.ok,
                "profile": manifest.profile(self.trust.ok),
                "capabilities": manifest.capabilities(),
                "available": available,
            })),
            "trust": self.trust.as_value(),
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
        if !self.trust.ok {
            return Err(untrusted_error(&self.trust));
        }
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
        if !self.trust.ok {
            return Err(untrusted_error(&self.trust));
        }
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

/// Resolve the engine bound in the project descriptor.
fn resolve_engine(
    engine_id: Option<&str>,
    app_data: &Path,
    builtin_candidates: &[PathBuf],
) -> Result<Option<EngineManifest>, HostError> {
    let Some(engine_id) = engine_id else {
        return Ok(None);
    };
    if engine_id == BUILTIN_ENGINE_ID {
        let Some(root) = appdata::builtin_engine_root(builtin_candidates) else {
            return Err(HostError::new(
                "E_ENGINE_NOT_FOUND",
                "找不到随包内置引擎（engine/autotest.engine.yaml）",
            ));
        };
        let manifest = load_manifest(&root).map_err(|error| error.to_host_error())?;
        if manifest.id != engine_id {
            return Err(HostError::new(
                "E_ENGINE_NOT_FOUND",
                format!(
                    "内置引擎清单 id（{}）与项目绑定 id（{engine_id}）不一致",
                    manifest.id
                ),
            ));
        }
        return Ok(Some(manifest));
    }
    Registry::new(app_data).load_engine(engine_id).map(Some)
}

fn untrusted_error(trust: &TrustState) -> HostError {
    let mut data = serde_json::Map::new();
    data.insert("code".into(), json!("E_UNTRUSTED"));
    data.insert("stage".into(), json!("trust"));
    data.insert("message".into(), json!("引擎未受信任，不能写入"));
    data.insert("reasons".into(), json!(trust.reasons));
    let mut error = HostError::new("E_UNTRUSTED", "引擎未受信任，不能写入");
    error.data = Some(Value::Object(data));
    error
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::project::{write_project_file, ProjectRoot as Root};
    use crate::trust::EngineTrust;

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
            .join("engine")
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

    fn fixture(label: &str, engine_id: Option<&str>) -> Fixture {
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
            engine_id,
        )
        .expect("write project file");
        Fixture { root, app_data }
    }

    #[test]
    fn materializes_a_missing_descriptor_from_project_config() {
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
            Some("builtin-pytest".into()),
            roots,
            crate::project_config::PythonChoice(None),
            None,
        );
        assert!(!crate::project::project_file_path(&root).is_file());
        let host = HostProject::open_or_materialize(&root, &app_data, &[builtin_engine()])
            .expect("materialize");
        assert!(crate::project::project_file_path(&root).is_file());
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
        assert!(crate::project::project_file_path(&root).is_file());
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
    fn auto_binds_a_pytest_project_without_descriptor() {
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
        assert!(crate::project::project_file_path(&root).is_file());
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
    fn auto_binds_a_pytest_project_after_roots_were_saved_without_an_engine() {
        // The「添加项目」form saves roots without an engine id (the product has
        // no engine picker), so saving the configuration writes a descriptor
        // with no engine. Reopening must bind the bundled engine instead of
        // leaving the project read-only.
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
            None,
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
        assert_eq!(host.file.engine_id.as_deref(), Some(BUILTIN_ENGINE_ID));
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
        assert_eq!(config.engine_id.as_deref(), Some(BUILTIN_ENGINE_ID));
        assert_eq!(config.roots.len(), 1);
        let text = std::fs::read_to_string(crate::project::project_file_path(&root))
            .expect("descriptor text");
        assert!(
            text.contains(r#"engine: { id: "builtin-pytest" }"#),
            "{text}"
        );
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn saved_roots_do_not_bind_a_directory_without_pytest_evidence() {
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
            None,
            roots.clone(),
            crate::project_config::PythonChoice(None),
            None,
        );
        write_project_file(&root, &roots, None).expect("descriptor");

        let host =
            HostProject::open_or_materialize(&root, &app_data, &[builtin_engine()]).expect("open");
        assert!(host.engine.is_none());
        assert_eq!(host.file.engine_id, None);
        let config = crate::project_config::ProjectConfigStore::new(&app_data)
            .get(&root)
            .expect("saved configuration");
        assert_eq!(config.engine_id, None);
        let _ = std::fs::remove_dir_all(&base);
    }

    fn repo_engine_manifest() -> EngineManifest {
        let root = crate::paths::simplify_path(
            builtin_engine()
                .canonicalize()
                .unwrap_or_else(|_| builtin_engine()),
        );
        load_manifest(&root).expect("builtin manifest")
    }

    #[test]
    fn opens_a_project_with_the_bundled_engine() {
        let fixture = fixture("open", Some(BUILTIN_ENGINE_ID));
        let project = HostProject::open(&fixture.root, &fixture.app_data, &[builtin_engine()])
            .expect("open project");
        assert_eq!(project.file.roots.len(), 2);
        assert_eq!(
            project.engine.as_ref().map(|engine| engine.id.as_str()),
            Some(BUILTIN_ENGINE_ID)
        );
        // No trust record yet.
        assert!(!project.trust.ok);
        assert!(project.policy.writable("tests"));

        let description = project.describe();
        assert_eq!(description["project"]["engineId"], BUILTIN_ENGINE_ID);
        assert_eq!(description["engine"]["profile"], "readonly");
        assert_eq!(description["trust"]["state"], "untrusted");
        assert_eq!(
            description["policy"]["roots"].as_array().map(Vec::len),
            Some(3) // two project roots + engine
        );
    }

    #[test]
    fn reads_work_but_writes_wait_for_trust() {
        let fixture = fixture("trust", Some(BUILTIN_ENGINE_ID));
        std::fs::write(
            fixture.root.join("tests").join("a.py"),
            "def test_a():\n    pass\n",
        )
        .expect("write case");

        let project = HostProject::open(&fixture.root, &fixture.app_data, &[builtin_engine()])
            .expect("open project");
        let read = project
            .fs_read_text(Some("tests"), "a.py")
            .expect("read works while untrusted");
        assert_eq!(read["text"], "def test_a():\n    pass\n");
        assert_eq!(read["rootId"], "tests");

        let error = project
            .fs_write_text(Some("tests"), "a.py", "x = 1\n", None, false)
            .expect_err("untrusted writes are blocked");
        assert_eq!(error.code, "E_UNTRUSTED");

        // Trust the engine, then reopen: the same write now succeeds.
        let manifest = repo_engine_manifest();
        EngineTrust::new(&fixture.app_data)
            .trust(&manifest, TrustScope::Installed, "test")
            .expect("trust");
        let trusted = HostProject::open(&fixture.root, &fixture.app_data, &[builtin_engine()])
            .expect("reopen");
        assert!(trusted.trust.ok);
        let written = trusted
            .fs_write_text(Some("tests"), "a.py", "x = 1\n", None, false)
            .expect("trusted write");
        assert_eq!(written["version"], crate::textio::text_version("x = 1\n"));
    }

    #[test]
    fn stat_list_and_git_use_the_policy_and_root() {
        crate::isolate_git_discovery();
        let fixture = fixture("fs", Some(BUILTIN_ENGINE_ID));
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
    fn an_unknown_engine_is_not_found() {
        let fixture = fixture("ghost", Some("ghost-engine"));
        let error =
            HostProject::open(&fixture.root, &fixture.app_data, &[]).expect_err("unknown engine");
        assert_eq!(error.code, "E_ENGINE_NOT_FOUND");
    }

    #[test]
    fn is_open_for_compares_canonical_roots() {
        let fixture = fixture("same", Some(BUILTIN_ENGINE_ID));
        let project =
            HostProject::open(&fixture.root, &fixture.app_data, &[builtin_engine()]).expect("open");
        assert!(project.is_open_for(&fixture.root));
        assert!(!project.is_open_for(&fixture.root.join("tests")));
    }
}
