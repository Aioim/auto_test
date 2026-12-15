//! Runtime discovery and probing for V5 components.
//!
//! Resolution order is explicit machine choice -> project venv discovered from
//! the scope root upward to `envRoot` -> global runtime. A broken project venv
//! or an invalid explicit choice fails closed; there is no engine venv,
//! `VIRTUAL_ENV` or `AUTOTEST_PYTHON` fallback.

use std::collections::BTreeMap;
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};

use crate::error::HostError;
use crate::time::now_iso8601;
use super::adapters;
use super::model::Workspace;
use super::process;
use super::scan_control::{self, ScanControl};
use super::state::V5State;

const SCHEMA_VERSION: u32 = 1;
const PROBE_TIMEOUT: Duration = Duration::from_secs(6);
const VENV_TIMEOUT: Duration = Duration::from_secs(180);
const PIP_TIMEOUT: Duration = Duration::from_secs(420);
const MIN_PYTHON: (u32, u32) = (3, 11);
const MIN_PYTEST: (u32, u32) = (7, 0);
const REQUIREMENT: &str = "Python >= 3.11, pytest >= 7.0";
pub const BOOTSTRAP_ERROR: &str = "E_V5_RUNTIME_BOOTSTRAP";

const PROBE: &str = r#"
import json, sys
try:
    import pytest
    pytest_version = pytest.__version__
except Exception:
    pytest_version = None
print(json.dumps({
    "python": ".".join(str(part) for part in sys.version_info[:3]),
    "pytest": pytest_version,
    "executable": sys.executable,
}))
"#;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RuntimeChoice {
    pub path: String,
    pub source: String,
    pub selected_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RuntimeFile {
    pub schema_version: u32,
    #[serde(default)]
    pub choices: BTreeMap<String, RuntimeChoice>,
    #[serde(default)]
    pub last: BTreeMap<String, RuntimeCandidate>,
}

impl Default for RuntimeFile {
    fn default() -> Self {
        Self {
            schema_version: SCHEMA_VERSION,
            choices: BTreeMap::new(),
            last: BTreeMap::new(),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum RuntimeState {
    Ready,
    Missing,
    ExplicitInvalid,
    ProjectIncompatible,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RuntimeCandidate {
    pub path: String,
    pub source: String,
    pub kind: String,
    pub python_version: Option<String>,
    pub pytest_version: Option<String>,
    pub usable: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reason: Option<String>,
    pub checked_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RuntimeReport {
    pub schema_version: u32,
    pub workspace_id: String,
    pub component_id: String,
    pub language: String,
    pub config_root: String,
    pub env_root: String,
    pub state: RuntimeState,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub selected: Option<RuntimeCandidate>,
    #[serde(default)]
    pub candidates: Vec<RuntimeCandidate>,
    pub requirement: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub message: Option<String>,
    pub checked_at: String,
}

impl RuntimeReport {
    pub fn is_ready(&self) -> bool {
        self.state == RuntimeState::Ready && self.selected.is_some()
    }
}

pub fn runtime_key(component_id: &str, language: &str) -> String {
    format!("{component_id}:{language}")
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RuntimeBootstrapOptions {
    /// Optional package index URL (`http://` or `https://`).
    #[serde(default)]
    pub index_url: Option<String>,
    /// Optional directory containing offline wheels; takes precedence over
    /// `index_url` and disables the package index.
    #[serde(default)]
    pub offline_wheels: Option<String>,
    /// Pass `--upgrade` to pip.
    #[serde(default)]
    pub upgrade: bool,
}

#[derive(Debug, Clone)]
pub struct BootstrapUpdate {
    pub phase: String,
    pub percent: Option<u8>,
    pub message: String,
    pub log: Option<String>,
}

pub type BootstrapProgress<'a> = &'a (dyn Fn(BootstrapUpdate) + Send + Sync);

pub fn load_runtime_file(state: &V5State, workspace_id: &str) -> Result<RuntimeFile, HostError> {
    let path = state.runtime_path(workspace_id);
    if !path.exists() {
        return Ok(RuntimeFile::default());
    }
    let file: RuntimeFile = state.read_json(&path)?;
    if file.schema_version != SCHEMA_VERSION {
        return Err(HostError::new(
            "E_V5_STATE",
            format!(
                "runtime.json 的 schemaVersion 是 {}，当前只支持 {}。",
                file.schema_version, SCHEMA_VERSION
            ),
        ));
    }
    Ok(file)
}

pub fn save_runtime_file(
    state: &V5State,
    workspace_id: &str,
    file: &RuntimeFile,
) -> Result<(), HostError> {
    state.write_json(&state.runtime_path(workspace_id), file)
}

/// Resolve and probe Python for a component/scope root.
pub fn detect_python(
    state: &V5State,
    workspace: &Workspace,
    component_id: &str,
    config_root: &str,
) -> Result<RuntimeReport, HostError> {
    let supervisor = adapters::ensure_pytest(state)?.supervisor_script;
    let workspace_root = PathBuf::from(&workspace.root);
    let env_root = if workspace.env_root.trim().is_empty() || workspace.env_root == "." {
        workspace_root.clone()
    } else {
        workspace_root.join(&workspace.env_root)
    };
    let config_abs = if config_root == "." || config_root.trim().is_empty() {
        workspace_root.clone()
    } else {
        workspace_root.join(config_root)
    };
    let checked_at = now_iso8601();

    let file = load_runtime_file(state, &workspace.id)?;
    let explicit = file
        .choices
        .get(&runtime_key(component_id, "python"))
        .map(|choice| choice.path.clone());

    if let Some(explicit_path) = explicit {
        let candidate = probe_candidate(
            Path::new(&explicit_path),
            "explicit",
            "explicit",
            &checked_at,
            &supervisor,
        );
        let usable = candidate.usable;
        let report = RuntimeReport {
            schema_version: SCHEMA_VERSION,
            workspace_id: workspace.id.clone(),
            component_id: component_id.to_string(),
            language: "python".into(),
            config_root: config_root.to_string(),
            env_root: display_path(&env_root),
            state: if usable {
                RuntimeState::Ready
            } else {
                RuntimeState::ExplicitInvalid
            },
            selected: usable.then(|| candidate.clone()),
            message: (!usable).then(|| {
                "显式选择的 Python 不满足要求。V5 不会退回项目 venv 或全局 Python；请修复或显式选择其他解释器。".to_string()
            }),
            candidates: vec![candidate],
            requirement: REQUIREMENT.into(),
            checked_at,
        };
        return Ok(report);
    }

    if let Some(project) = find_project_runtime(&config_abs, &env_root) {
        let candidate = probe_candidate(
            &project.path,
            &project.source,
            "project",
            &checked_at,
            &supervisor,
        );
        let usable = candidate.usable;
        let message = (!usable).then(|| {
            format!(
                "发现项目运行时 {}{}，但不满足 {REQUIREMENT}。已失败关闭；不会退回全局 Python。请安装/修复依赖或显式选择解释器。",
                project.source,
                if project.path.exists() { "" } else { "（找不到解释器）" }
            )
        });
        return Ok(RuntimeReport {
            schema_version: SCHEMA_VERSION,
            workspace_id: workspace.id.clone(),
            component_id: component_id.to_string(),
            language: "python".into(),
            config_root: config_root.to_string(),
            env_root: display_path(&env_root),
            state: if usable {
                RuntimeState::Ready
            } else {
                RuntimeState::ProjectIncompatible
            },
            selected: usable.then(|| candidate.clone()),
            message,
            candidates: vec![candidate],
            requirement: REQUIREMENT.into(),
            checked_at,
        });
    }

    let mut candidates = Vec::new();
    let mut selected = None;
    for (path, source) in global_python_candidates() {
        let candidate = probe_candidate(&path, &source, "global", &checked_at, &supervisor);
        if candidate.usable && selected.is_none() {
            selected = Some(candidate.clone());
        }
        candidates.push(candidate);
    }
    let state_value = if selected.is_some() {
        RuntimeState::Ready
    } else {
        RuntimeState::Missing
    };
    Ok(RuntimeReport {
        schema_version: SCHEMA_VERSION,
        workspace_id: workspace.id.clone(),
        component_id: component_id.to_string(),
        language: "python".into(),
        config_root: config_root.to_string(),
        env_root: display_path(&env_root),
        state: state_value,
        selected,
        message: (state_value == RuntimeState::Missing).then(|| {
            format!(
                "没有发现项目 venv，且 PATH 中没有满足 {REQUIREMENT} 的 Python。请安装依赖或显式选择解释器。"
            )
        }),
        candidates,
        requirement: REQUIREMENT.into(),
        checked_at,
    })
}

/// Store or clear the explicit Python choice. The chosen interpreter is
/// probed before the choice is written; an unusable path is rejected.
pub fn select_python(
    state: &V5State,
    workspace: &Workspace,
    component_id: &str,
    path: Option<&str>,
    config_root: &str,
) -> Result<RuntimeReport, HostError> {
    if !workspace
        .components
        .iter()
        .any(|component| component.id == component_id)
    {
        return Err(HostError::new(
            "E_V5_WORKSPACE_NOT_FOUND",
            format!("组件 {component_id} 不在当前工作区模型中。"),
        ));
    }
    let _lock = state.lock(&format!("runtime-{component_id}"), Duration::from_secs(15))?;
    let supervisor = adapters::ensure_pytest(state)?.supervisor_script;
    let mut file = load_runtime_file(state, &workspace.id)?;
    let key = runtime_key(component_id, "python");
    if let Some(path) = path {
        let candidate = probe_candidate(
            Path::new(path),
            "explicit",
            "explicit",
            &now_iso8601(),
            &supervisor,
        );
        if !candidate.usable {
            return Err(HostError::new(
                "E_V5_RUNTIME",
                format!(
                    "所选解释器不可用：{}。{}",
                    candidate
                        .reason
                        .unwrap_or_else(|| "无法探测".to_string()),
                    candidate
                        .python_version
                        .map(|version| format!("Python {version}"))
                        .unwrap_or_default()
                ),
            )
            .with_detail(format!("{REQUIREMENT}")));
        }
        file.choices.insert(
            key.clone(),
            RuntimeChoice {
                path: candidate.path.clone(),
                source: "explicit".into(),
                selected_at: now_iso8601(),
            },
        );
        file.last.insert(key, candidate);
    } else {
        file.choices.remove(&key);
        file.last.remove(&key);
    }
    save_runtime_file(state, &workspace.id, &file)?;
    drop(_lock);
    detect_python(state, workspace, component_id, config_root)
}

fn bootstrap_error(message: impl Into<String>) -> HostError {
    HostError::new(BOOTSTRAP_ERROR, message)
}

fn emit_progress(
    progress: Option<BootstrapProgress<'_>>,
    phase: &str,
    percent: Option<u8>,
    message: &str,
    log: Option<String>,
) {
    if let Some(callback) = progress {
        callback(BootstrapUpdate {
            phase: phase.to_string(),
            percent,
            message: message.to_string(),
            log,
        });
    }
}

fn validate_index_url(raw: &str) -> Result<String, HostError> {
    let value = raw.trim();
    if value.is_empty() {
        return Err(bootstrap_error("indexUrl 不能为空。"));
    }
    if value
        .chars()
        .any(|character| character.is_control() || character.is_whitespace())
    {
        return Err(bootstrap_error(
            "indexUrl 不能包含空白或控制字符。",
        ));
    }
    let lower = value.to_ascii_lowercase();
    if !lower.starts_with("http://") && !lower.starts_with("https://") {
        return Err(bootstrap_error(
            "indexUrl 必须是 http:// 或 https:// 地址。",
        ));
    }
    Ok(value.to_string())
}

/// Replace credentials in any `scheme://user:pass@host` URL found in `text`.
fn redact_credentials(text: &str) -> String {
    let mut result = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(scheme_index) = rest.find("://") {
        let split = scheme_index + 3;
        result.push_str(&rest[..split]);
        rest = &rest[split..];
        let authority_end = rest
            .find(['/', ' ', '\n', '\r', '\t', '"', '\''])
            .unwrap_or(rest.len());
        let authority = &rest[..authority_end];
        if let Some(at) = authority.rfind('@') {
            result.push_str("***@");
            result.push_str(&authority[at + 1..]);
        } else {
            result.push_str(authority);
        }
        rest = &rest[authority_end..];
    }
    result.push_str(rest);
    result
}

fn tail_text(text: &str, limit: usize) -> String {
    let trimmed = text.trim();
    if trimmed.len() <= limit {
        return trimmed.to_string();
    }
    let mut start = trimmed.len() - limit;
    while start < trimmed.len() && !trimmed.is_char_boundary(start) {
        start += 1;
    }
    format!("…{}", &trimmed[start..])
}

struct BootstrapPython {
    path: PathBuf,
    version: String,
}

fn select_bootstrap_python(supervisor: &Path) -> Result<BootstrapPython, HostError> {
    let mut best: Option<((u32, u32), PathBuf, String)> = None;
    let mut failures: Vec<String> = Vec::new();
    for (path, _source) in global_python_candidates() {
        match probe_python(&path, supervisor) {
            Ok(probe) => {
                let version = parse_version(&probe.python_version);
                if version_at_least(&probe.python_version, MIN_PYTHON) {
                    let version = version.unwrap_or((0, 0));
                    if best
                        .as_ref()
                        .map(|(current, _, _)| version > *current)
                        .unwrap_or(true)
                    {
                        best = Some((version, path, probe.python_version));
                    }
                } else {
                    failures.push(format!(
                        "{}（Python {}）",
                        display_path(&path),
                        probe.python_version
                    ));
                }
            }
            Err(error) => failures.push(format!("{}（{error}）", display_path(&path))),
        }
    }
    if let Some((_, path, version)) = best {
        return Ok(BootstrapPython { path, version });
    }
    let detail = if failures.is_empty() {
        "PATH 中没有找到 python 或 python3".to_string()
    } else {
        failures.join("；")
    };
    Err(bootstrap_error(format!(
        "未找到满足 Python >= 3.11 的系统解释器（{detail}）。请安装 Python 3.11+ 并确保其在 PATH 中。"
    ))
    .with_detail(detail))
}

#[allow(clippy::too_many_arguments)]
fn run_supervised_step(
    program: &Path,
    args: &[String],
    timeout: Duration,
    supervisor: &Path,
    control: Option<&ScanControl>,
    progress: Option<BootstrapProgress<'_>>,
    phase: &str,
    percent: Option<u8>,
    message: &str,
    label: &str,
) -> Result<process::ProcessOutput, HostError> {
    if let Some(control) = control {
        control.check()?;
    }
    let mut command = process::supervisor_command(program, supervisor);
    command.arg("--").arg(program);
    for arg in args {
        command.arg(arg);
    }
    for name in [
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "VIRTUAL_ENV",
        "AUTOTEST_PYTHON",
        "AUTOTEST_STATE_DIR",
    ] {
        command.env_remove(name);
    }
    command
        .env("PYTHONIOENCODING", "utf-8")
        .env("PIP_DISABLE_PIP_VERSION_CHECK", "1")
        .env("PIP_NO_INPUT", "1");
    let rendered_args = args
        .iter()
        .map(|arg| redact_credentials(arg))
        .collect::<Vec<_>>()
        .join(" ");
    emit_progress(
        progress,
        phase,
        percent,
        message,
        Some(format!(
            "执行：{} {}",
            display_path(program),
            rendered_args
        )),
    );
    let deadline = control.and_then(|value| value.deadline());
    let effective_timeout = match deadline {
        Some(deadline) => {
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                return Err(HostError::new(
                    scan_control::TIMEOUT,
                    "运行时初始化超过时间上限，已停止。",
                ));
            }
            timeout.min(remaining)
        }
        None => timeout,
    };
    let output = match control {
        Some(control) => {
            let probe = || {
                control.is_cancelled()
                    || control
                        .deadline()
                        .map(|deadline| Instant::now() >= deadline)
                        .unwrap_or(false)
            };
            process::run_with_timeout_and_cancel(&mut command, effective_timeout, Some(&probe))
        }
        None => process::run_with_timeout_and_cancel(&mut command, effective_timeout, None),
    }
    .map_err(|error| bootstrap_error(format!("无法执行{label}：{error}")))?;
    if output.cancelled {
        let cancelled = control.map(|value| value.is_cancelled()).unwrap_or(false);
        return Err(if cancelled {
            HostError::new(scan_control::CANCELLED, "运行时初始化已取消。")
        } else {
            HostError::new(
                scan_control::TIMEOUT,
                "运行时初始化超过时间上限，已停止。",
            )
        });
    }
    let code_text = output
        .code
        .map(|code| code.to_string())
        .unwrap_or_else(|| "无".to_string());
    emit_progress(
        progress,
        phase,
        percent,
        message,
        Some(format!("{label}结束，退出码：{code_text}")),
    );
    if output.timed_out {
        return Err(bootstrap_error(format!("{label}超时。")));
    }
    if !output.success {
        let detail = tail_text(&redact_credentials(&output.stderr), 2000);
        let message = if detail.is_empty() {
            format!("{label}失败（退出码 {code_text}）。")
        } else {
            format!("{label}失败（退出码 {code_text}）：{detail}")
        };
        return Err(bootstrap_error(message).with_detail(detail));
    }
    Ok(output)
}

fn pip_is_available(
    venv_python: &Path,
    supervisor: &Path,
    control: Option<&ScanControl>,
) -> bool {
    if let Some(control) = control {
        if control.check().is_err() {
            return false;
        }
    }
    let mut command = process::supervisor_command(venv_python, supervisor);
    command
        .arg("--")
        .arg(venv_python)
        .arg("-m")
        .arg("pip")
        .arg("--version");
    for name in [
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "VIRTUAL_ENV",
        "AUTOTEST_PYTHON",
        "AUTOTEST_STATE_DIR",
    ] {
        command.env_remove(name);
    }
    command.env("PYTHONIOENCODING", "utf-8");
    let timeout = control
        .and_then(|value| value.deadline())
        .map(|deadline| {
            let remaining = deadline.saturating_duration_since(Instant::now());
            Duration::from_secs(30).min(remaining)
        })
        .unwrap_or(Duration::from_secs(30));
    if timeout.is_zero() {
        return false;
    }
    let result = match control {
        Some(control) => {
            let probe = || {
                control.is_cancelled()
                    || control
                        .deadline()
                        .map(|deadline| Instant::now() >= deadline)
                        .unwrap_or(false)
            };
            process::run_with_timeout_and_cancel(&mut command, timeout, Some(&probe))
        }
        None => process::run_with_timeout_and_cancel(&mut command, timeout, None),
    };
    match result {
        Ok(output) => output.success && !output.cancelled && !output.timed_out,
        Err(_) => false,
    }
}

/// Create or repair a project virtual environment at `<envRoot>/.venv`, install
/// `pytest>=7` plus the project's `requirements.txt` (when present), then
/// re-detect and return the runtime report.
///
/// The host never goes through a shell; every child is supervised with a fixed
/// argument vector. Logs only record redacted commands and exit codes.
pub fn bootstrap_python(
    state: &V5State,
    workspace: &Workspace,
    component_id: &str,
    config_root: &str,
    options: &RuntimeBootstrapOptions,
    control: Option<&ScanControl>,
    progress: Option<BootstrapProgress<'_>>,
) -> Result<RuntimeReport, HostError> {
    if !workspace
        .components
        .iter()
        .any(|component| component.id == component_id)
    {
        return Err(HostError::new(
            "E_V5_WORKSPACE_NOT_FOUND",
            format!("组件 {component_id} 不在当前工作区模型中。"),
        ));
    }
    if let Some(control) = control {
        control.check()?;
    }
    emit_progress(
        progress,
        "preparing",
        Some(5),
        "准备初始化 Python 运行环境",
        Some("开始初始化 Python 运行环境".into()),
    );

    let supervisor = adapters::ensure_pytest(state)?.supervisor_script;
    let workspace_root = PathBuf::from(&workspace.root);
    let env_root = if workspace.env_root.trim().is_empty() || workspace.env_root == "." {
        workspace_root.clone()
    } else {
        workspace_root.join(&workspace.env_root)
    };
    let config_abs = if config_root == "." || config_root.trim().is_empty() {
        workspace_root.clone()
    } else {
        workspace_root.join(config_root)
    };
    if !workspace_root.is_dir() {
        return Err(bootstrap_error(format!(
            "工作区目录不存在：{}",
            workspace_root.display()
        )));
    }
    if !config_abs.is_dir() {
        return Err(bootstrap_error(format!(
            "配置根目录不存在：{}",
            config_abs.display()
        )));
    }

    let _lock = state.lock(&format!("runtime-{component_id}"), Duration::from_secs(15))?;
    let key = runtime_key(component_id, "python");
    let file = load_runtime_file(state, &workspace.id)?;
    if let Some(choice) = file.choices.get(&key) {
        let candidate = probe_candidate(
            Path::new(&choice.path),
            "explicit",
            "explicit",
            &now_iso8601(),
            &supervisor,
        );
        if candidate.usable {
            emit_progress(
                progress,
                "probe",
                Some(95),
                "显式解释器已可用，无需初始化环境",
                Some(format!("显式解释器可用，跳过环境初始化：{}", choice.path)),
            );
            let report = detect_python(state, workspace, component_id, config_root)?;
            emit_progress(
                progress,
                "done",
                Some(100),
                "运行时已就绪",
                Some("运行时已就绪（显式解释器）".into()),
            );
            return Ok(report);
        }
        return Err(bootstrap_error(format!(
            "当前组件存在无效的显式解释器选择：{}。请先「恢复项目发现」或重新选择解释器，再初始化环境。",
            choice.path
        )));
    }

    let index_url = options
        .index_url
        .as_deref()
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(validate_index_url)
        .transpose()?;
    let offline_wheels = options
        .offline_wheels
        .as_deref()
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(|raw| -> Result<PathBuf, HostError> {
            let path = PathBuf::from(raw);
            if !path.exists() {
                return Err(bootstrap_error(format!("离线 wheel 目录不存在：{raw}")));
            }
            if !path.is_dir() {
                return Err(bootstrap_error(format!("离线 wheel 路径不是目录：{raw}")));
            }
            Ok(path.canonicalize().unwrap_or(path))
        })
        .transpose()?;

    let base = select_bootstrap_python(&supervisor)?;
    emit_progress(
        progress,
        "select-python",
        Some(12),
        "已选择基础解释器",
        Some(format!(
            "选择基础解释器：Python {} @ {}",
            base.version,
            display_path(&base.path)
        )),
    );
    if let Some(control) = control {
        control.check()?;
    }

    let venv_dir = env_root.join(".venv");
    let existing_python = venv_python(&venv_dir);
    let venv_ready = existing_python
        .as_ref()
        .map(|path| path.is_file())
        .unwrap_or(false)
        && venv_dir.join("pyvenv.cfg").is_file();
    if venv_ready {
        emit_progress(
            progress,
            "create-venv",
            Some(28),
            "复用现有虚拟环境",
            Some(format!(
                "复用现有虚拟环境：{}",
                display_path(&venv_dir)
            )),
        );
    } else {
        if venv_dir.exists() && !venv_dir.is_dir() {
            return Err(bootstrap_error(format!(
                "虚拟环境路径已存在且不是目录：{}",
                venv_dir.display()
            )));
        }
        fs::create_dir_all(&env_root).map_err(|error| {
            bootstrap_error(format!(
                "无法创建 envRoot 目录 {}：{error}",
                env_root.display()
            ))
        })?;
        let args = vec![
            "-m".to_string(),
            "venv".to_string(),
            "--without-pip".to_string(),
            display_path(&venv_dir),
        ];
        run_supervised_step(
            &base.path,
            &args,
            VENV_TIMEOUT,
            &supervisor,
            control,
            progress,
            "create-venv",
            Some(20),
            "正在创建虚拟环境",
            "创建虚拟环境",
        )?;
        emit_progress(
            progress,
            "create-venv",
            Some(26),
            "虚拟环境已创建",
            Some(format!(
                "虚拟环境创建完成：{}",
                display_path(&venv_dir)
            )),
        );
    }
    if let Some(control) = control {
        control.check()?;
    }
    let venv_python_path = venv_python(&venv_dir)
        .filter(|path| path.is_file())
        .ok_or_else(|| {
            bootstrap_error(format!(
                "虚拟环境缺少解释器：{}",
                display_path(&venv_dir)
            ))
        })?;

    if !pip_is_available(&venv_python_path, &supervisor, control) {
        let ensurepip_args = vec![
            "-m".to_string(),
            "ensurepip".to_string(),
            "--upgrade".to_string(),
            "--default-pip".to_string(),
        ];
        match run_supervised_step(
            &venv_python_path,
            &ensurepip_args,
            PIP_TIMEOUT,
            &supervisor,
            control,
            progress,
            "create-venv",
            Some(30),
            "正在安装 pip",
            "pip 引导",
        ) {
            Ok(_) => {}
            Err(error) => {
                if pip_is_available(&venv_python_path, &supervisor, control) {
                    emit_progress(
                        progress,
                        "create-venv",
                        Some(32),
                        "pip 已可用",
                        Some(format!(
                            "pip 引导命令返回非零，但 pip 已可用：{}",
                            error.message
                        )),
                    );
                } else {
                    return Err(bootstrap_error(format!(
                        "无法在虚拟环境中安装 pip：{}",
                        error.message
                    ))
                    .with_detail(format!(
                        "{}；请确认基础 Python 自带 ensurepip（部分 Linux 发行版需要安装 python3-venv）。",
                        display_path(&venv_dir)
                    )));
                }
            }
        }
    } else {
        emit_progress(
            progress,
            "create-venv",
            Some(32),
            "pip 已可用",
            Some("虚拟环境已包含 pip".into()),
        );
    }
    if let Some(control) = control {
        control.check()?;
    }

    let requirements = {
        let primary = config_abs.join("requirements.txt");
        if primary.is_file() {
            Some(primary)
        } else {
            let fallback = workspace_root.join("requirements.txt");
            if fallback.is_file() && !same_path(&fallback, &primary) {
                Some(fallback)
            } else {
                None
            }
        }
    };

    let mut pip_args: Vec<String> = vec![
        "-m".into(),
        "pip".into(),
        "install".into(),
        "--disable-pip-version-check".into(),
        "--no-input".into(),
    ];
    if options.upgrade {
        pip_args.push("--upgrade".into());
    }
    if let Some(wheels) = &offline_wheels {
        pip_args.push("--no-index".into());
        pip_args.push("--find-links".into());
        pip_args.push(display_path(wheels));
    } else if let Some(url) = &index_url {
        pip_args.push("--index-url".into());
        pip_args.push(url.clone());
    }
    if let Some(path) = &requirements {
        pip_args.push("-r".into());
        pip_args.push(display_path(path));
    }
    pip_args.push("pytest>=7".into());

    emit_progress(
        progress,
        "install",
        Some(42),
        "正在安装 pytest 与项目依赖",
        Some(format!(
            "依赖来源：{}；requirements：{}",
            if offline_wheels.is_some() {
                "离线 wheel 目录"
            } else if index_url.is_some() {
                "指定 indexUrl"
            } else {
                "默认 pip 配置"
            },
            requirements
                .as_ref()
                .map(|path| display_path(path))
                .unwrap_or_else(|| "无".to_string())
        )),
    );
    run_supervised_step(
        &venv_python_path,
        &pip_args,
        PIP_TIMEOUT,
        &supervisor,
        control,
        progress,
        "install",
        Some(42),
        "正在安装 pytest 与项目依赖",
        "依赖安装",
    )?;
    emit_progress(
        progress,
        "install",
        Some(84),
        "依赖安装完成",
        Some("依赖安装完成".into()),
    );
    if let Some(control) = control {
        control.check()?;
    }

    emit_progress(
        progress,
        "probe",
        Some(90),
        "正在重新探测运行时",
        Some("重新探测运行时".into()),
    );
    let report = detect_python(state, workspace, component_id, config_root)?;
    if let Some(selected) = &report.selected {
        let mut file = load_runtime_file(state, &workspace.id)?;
        file.last.insert(key, selected.clone());
        save_runtime_file(state, &workspace.id, &file)?;
    }
    if !report.is_ready() {
        let reason = report
            .message
            .clone()
            .unwrap_or_else(|| "未知原因".to_string());
        return Err(bootstrap_error(format!(
            "环境初始化完成，但运行时仍不可用：{reason}"
        ))
        .with_detail(display_path(&venv_dir)));
    }
    emit_progress(
        progress,
        "done",
        Some(100),
        "运行时已就绪",
        Some(format!(
            "运行时已就绪：{}",
            report
                .selected
                .as_ref()
                .map(|candidate| candidate.path.clone())
                .unwrap_or_default()
        )),
    );
    Ok(report)
}

struct ProjectRuntime {
    path: PathBuf,
    source: String,
}

fn find_project_runtime(config_root: &Path, env_root: &Path) -> Option<ProjectRuntime> {
    let config_root = config_root.canonicalize().unwrap_or_else(|_| config_root.to_path_buf());
    let env_root = env_root.canonicalize().unwrap_or_else(|_| env_root.to_path_buf());
    let inside = config_root.starts_with(&env_root);
    let mut current = Some(config_root.as_path());
    while let Some(directory) = current {
        for name in [".venv", "venv", "env"] {
            let venv = directory.join(name);
            if !venv.is_dir() {
                continue;
            }
            let executable = venv_python(&venv);
            let has_cfg = venv.join("pyvenv.cfg").is_file();
            let executable_present = executable
                .as_ref()
                .map(|path| path.is_file())
                .unwrap_or(false);
            if executable_present || has_cfg {
                return Some(ProjectRuntime {
                    path: executable.unwrap_or_else(|| venv.join("python")),
                    source: format!("项目 {name}"),
                });
            }
        }
        if same_path(directory, &env_root) {
            break;
        }
        if !inside {
            // An external config root only searches its own project runtime,
            // never an unrelated ancestor above envRoot.
            break;
        }
        current = directory.parent();
    }
    None
}

fn venv_python(venv: &Path) -> Option<PathBuf> {
    #[cfg(windows)]
    {
        let candidate = venv.join("Scripts").join("python.exe");
        candidate.is_file().then_some(candidate)
    }
    #[cfg(not(windows))]
    {
        let candidate = venv.join("bin").join("python");
        candidate.is_file().then_some(candidate)
    }
}

fn global_python_candidates() -> Vec<(PathBuf, String)> {
    let names: &[&str] = if cfg!(windows) {
        &["python", "python3"]
    } else {
        &["python3", "python"]
    };
    let mut found: Vec<(PathBuf, String)> = Vec::new();
    for name in names {
        if let Some(path) = which(name) {
            if !found.iter().any(|(existing, _)| same_path(existing, &path)) {
                found.push((path, "全局 PATH".to_string()));
            }
        }
    }
    found
}

fn which(name: &str) -> Option<PathBuf> {
    let path = env::var_os("PATH")?;
    for directory in env::split_paths(&path) {
        let candidate = directory.join(name);
        if candidate.is_file() {
            return Some(candidate);
        }
        #[cfg(windows)]
        {
            let candidate = directory.join(format!("{name}.exe"));
            if candidate.is_file() {
                return Some(candidate);
            }
        }
    }
    None
}

fn probe_candidate(
    path: &Path,
    source: &str,
    kind: &str,
    checked_at: &str,
    supervisor: &Path,
) -> RuntimeCandidate {
    let mut candidate = RuntimeCandidate {
        path: display_path(path),
        source: source.to_string(),
        kind: kind.to_string(),
        python_version: None,
        pytest_version: None,
        usable: false,
        reason: None,
        checked_at: checked_at.to_string(),
    };
    if !path.is_file() {
        candidate.reason = Some("解释器不存在".into());
        return candidate;
    }
    match probe_python(path, supervisor) {
        Ok(probe) => {
            candidate.python_version = Some(probe.python_version.clone());
            candidate.pytest_version = probe.pytest_version.clone();
            let python_ok = version_at_least(&probe.python_version, MIN_PYTHON);
            let pytest_ok = probe
                .pytest_version
                .as_deref()
                .map(|version| version_at_least(version, MIN_PYTEST))
                .unwrap_or(false);
            if !python_ok {
                candidate.reason = Some(format!("Python 低于 {}", version_text(MIN_PYTHON)));
            } else if probe.pytest_version.is_none() {
                candidate.reason = Some("未安装 pytest".into());
            } else if !pytest_ok {
                candidate.reason = Some(format!("pytest 低于 {}", version_text(MIN_PYTEST)));
            } else {
                candidate.usable = true;
            }
        }
        Err(error) => {
            candidate.reason = Some(error);
        }
    }
    candidate
}

struct Probe {
    python_version: String,
    pytest_version: Option<String>,
}

fn probe_python(path: &Path, supervisor: &Path) -> Result<Probe, String> {
    let probe_dir = std::env::temp_dir().join("autotest-v5-probe");
    let _ = fs::create_dir_all(&probe_dir);
    let mut command = process::supervisor_command(path, supervisor);
    command
        .arg("--")
        .arg(path)
        .arg("-I")
        .arg("-B")
        .arg("-c")
        .arg(PROBE)
        .current_dir(&probe_dir);
    for name in [
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "VIRTUAL_ENV",
        "AUTOTEST_PYTHON",
        "AUTOTEST_STATE_DIR",
    ] {
        command.env_remove(name);
    }
    let output = process::run_with_timeout(&mut command, PROBE_TIMEOUT)?;
    if output.timed_out {
        return Err("解释器探测超时".into());
    }
    if output.stdout_truncated || output.stderr_truncated {
        return Err("解释器探测输出超过上限".into());
    }
    if !output.success {
        return Err(format!(
            "解释器探测失败{}",
            if output.stderr.trim().is_empty() {
                String::new()
            } else {
                format!("：{}", output.stderr.trim())
            }
        ));
    }
    let value: serde_json::Value = serde_json::from_str(output.stdout.trim())
        .map_err(|error| format!("解释器探测输出无法解析：{error}"))?;
    let python_version = value
        .get("python")
        .and_then(serde_json::Value::as_str)
        .ok_or_else(|| "解释器探测缺少 Python 版本".to_string())?
        .to_string();
    let pytest_version = value
        .get("pytest")
        .and_then(serde_json::Value::as_str)
        .map(str::to_string);
    Ok(Probe {
        python_version,
        pytest_version,
    })
}

fn version_at_least(version: &str, minimum: (u32, u32)) -> bool {
    parse_version(version)
        .map(|(major, minor)| (major, minor) >= minimum)
        .unwrap_or(false)
}

fn parse_version(version: &str) -> Option<(u32, u32)> {
    let mut parts = version.trim().split('.');
    let major = parts.next()?.parse::<u32>().ok()?;
    let minor = parts.next().unwrap_or("0").parse::<u32>().ok()?;
    Some((major, minor))
}

fn version_text(version: (u32, u32)) -> String {
    format!("{}.{}", version.0, version.1)
}

fn display_path(path: &Path) -> String {
    let text = path.to_string_lossy();
    text.strip_prefix(r"\\?\")
        .unwrap_or(&text)
        .replace('\\', "/")
}

fn same_path(left: &Path, right: &Path) -> bool {
    let left = left.canonicalize().unwrap_or_else(|_| left.to_path_buf());
    let right = right.canonicalize().unwrap_or_else(|_| right.to_path_buf());
    let left = display_path(&left).trim_end_matches('/').to_string();
    let right = display_path(&right).trim_end_matches('/').to_string();
    if cfg!(windows) {
        left.eq_ignore_ascii_case(&right)
    } else {
        left == right
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v5::model::{
        GitKind, ItemStatus, Workspace, SCANNER_VERSION,
    };
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir(label: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "autotest-v5-runtime-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        fs::create_dir_all(&path).expect("temp dir");
        path
    }

    fn workspace(root: &Path) -> Workspace {
        Workspace {
            schema_version: 1,
            id: "ws-test".into(),
            name: "test".into(),
            root: display_path(root),
            scan_root: display_path(root),
            git_root: None,
            git_kind: GitKind::None,
            added_at: "a".into(),
            scanned_at: "b".into(),
            scanner_version: SCANNER_VERSION.into(),
            status: ItemStatus::Present,
            stale: false,
            env_root: ".".into(),
            components: Vec::new(),
            warnings: Vec::new(),
            stats: Default::default(),
        }
    }

    fn state() -> (V5State, PathBuf) {
        let root = temp_dir("state");
        (V5State::new(&root), root)
    }

    fn current_python() -> Option<PathBuf> {
        global_python_candidates().into_iter().next().map(|(path, _)| path)
    }

    fn usable_python() -> Option<PathBuf> {
        // Prefer the repository's own development venv; it has pytest and is
        // the environment this checkout is developed in. Fall back to probing
        // PATH candidates so the test remains meaningful outside this checkout.
        let manifest = Path::new(env!("CARGO_MANIFEST_DIR"));
        #[cfg(windows)]
        let repo_python = manifest
            .join("..")
            .join("..")
            .join(".venv")
            .join("Scripts")
            .join("python.exe");
        #[cfg(not(windows))]
        let repo_python = manifest
            .join("..")
            .join("..")
            .join(".venv")
            .join("bin")
            .join("python");
        if repo_python.is_file() {
            return Some(repo_python.canonicalize().unwrap_or(repo_python));
        }
        let supervisor_state =
            V5State::new(std::env::temp_dir().join("autotest-v5-runtime-test-adapters"));
        let supervisor = adapters::ensure_pytest(&supervisor_state)
            .ok()
            .map(|files| files.supervisor_script)?;
        for (path, _) in global_python_candidates() {
            let candidate = probe_candidate(&path, "test", "test", "now", &supervisor);
            if candidate.usable {
                return Some(path);
            }
        }
        None
    }

    #[test]
    fn a_broken_project_venv_fails_closed_instead_of_using_global_python() {
        let root = temp_dir("project");
        fs::create_dir_all(root.join(".venv").join("Scripts")).unwrap();
        fs::write(root.join(".venv").join("pyvenv.cfg"), "home = nowhere\n").unwrap();
        let (state, state_root) = state();
        let workspace = workspace(&root);
        let report = detect_python(&state, &workspace, "cmp-1", ".").expect("detect");
        assert_eq!(report.state, RuntimeState::ProjectIncompatible);
        assert!(report.selected.is_none());
        assert!(report.message.unwrap().contains("失败关闭"));
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn missing_explicit_choice_fails_closed() {
        let root = temp_dir("explicit");
        let (state, state_root) = state();
        let workspace = workspace(&root);
        let mut file = RuntimeFile::default();
        file.choices.insert(
            runtime_key("cmp-1", "python"),
            RuntimeChoice {
                path: display_path(&root.join("missing-python.exe")),
                source: "explicit".into(),
                selected_at: "now".into(),
            },
        );
        save_runtime_file(&state, &workspace.id, &file).unwrap();
        let report = detect_python(&state, &workspace, "cmp-1", ".").expect("detect");
        assert_eq!(report.state, RuntimeState::ExplicitInvalid);
        assert!(report.selected.is_none());
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn global_python_is_used_when_no_project_runtime_exists() {
        let Some(python) = current_python() else {
            return;
        };
        let root = temp_dir("global");
        let (state, state_root) = state();
        let workspace = workspace(&root);
        let report = detect_python(&state, &workspace, "cmp-1", ".").expect("detect");
        // A machine without pytest is a valid "missing" result; when pytest is
        // present, the global runtime must be selected.
        if report.state == RuntimeState::Ready {
            assert!(report.selected.is_some());
        } else {
            assert_eq!(report.state, RuntimeState::Missing);
        }
        assert!(report
            .candidates
            .iter()
            .any(|candidate| candidate.path.ends_with(&display_path(&python).rsplit('/').next().unwrap_or(""))));
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn select_requires_a_usable_interpreter_and_can_clear() {
        let Some(python) = usable_python() else {
            return;
        };
        let root = temp_dir("select");
        let (state, state_root) = state();
        let mut workspace = workspace(&root);
        workspace.components.push(crate::v5::model::Component {
            id: "cmp-1".into(),
            name: "demo".into(),
            path: ".".into(),
            role: crate::v5::model::Role::Business,
            sides: Vec::new(),
            languages: vec!["Python".into()],
            stacks: Vec::new(),
            manifests: Vec::new(),
            vcs: Default::default(),
            test_scopes: Vec::new(),
            confidence: 1.0,
            evidence: Vec::new(),
            status: ItemStatus::Present,
            override_source: false,
            package_name: None,
            version: None,
        });
        let invalid = select_python(
            &state,
            &workspace,
            "cmp-1",
            Some(&display_path(&root.join("missing.exe"))),
            ".",
        );
        assert!(invalid.is_err());
        let selected = select_python(
            &state,
            &workspace,
            "cmp-1",
            Some(&display_path(&python)),
            ".",
        )
        .expect("select");
        assert_eq!(selected.state, RuntimeState::Ready);
        assert_eq!(selected.selected.unwrap().kind, "explicit");
        let cleared = select_python(&state, &workspace, "cmp-1", None, ".").expect("clear");
        assert_ne!(cleared.selected.map(|candidate| candidate.kind), Some("explicit".into()));
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn version_requirements_are_enforced() {
        assert!(version_at_least("3.11.0", MIN_PYTHON));
        assert!(version_at_least("3.13.7", MIN_PYTHON));
        assert!(!version_at_least("3.10.12", MIN_PYTHON));
        assert!(!version_at_least("bogus", MIN_PYTHON));
        assert!(version_at_least("7.0.0", MIN_PYTEST));
        assert!(version_at_least("9.0.2", MIN_PYTEST));
        assert!(!version_at_least("6.2.5", MIN_PYTEST));
    }

    fn workspace_with_component(root: &Path) -> Workspace {
        let mut workspace = workspace(root);
        workspace.components.push(crate::v5::model::Component {
            id: "cmp-1".into(),
            name: "demo".into(),
            path: ".".into(),
            role: crate::v5::model::Role::Business,
            sides: Vec::new(),
            languages: vec!["Python".into()],
            stacks: Vec::new(),
            manifests: Vec::new(),
            vcs: Default::default(),
            test_scopes: Vec::new(),
            confidence: 1.0,
            evidence: Vec::new(),
            status: ItemStatus::Present,
            override_source: false,
            package_name: None,
            version: None,
        });
        workspace
    }

    #[test]
    fn credentials_are_redacted_from_logs() {
        assert_eq!(
            redact_credentials("https://user:secret@example.com/simple?x=1"),
            "https://***@example.com/simple?x=1"
        );
        assert_eq!(
            redact_credentials("pip --index-url https://token@example.com/simple"),
            "pip --index-url https://***@example.com/simple"
        );
        assert_eq!(redact_credentials("plain text"), "plain text");
    }

    #[test]
    fn bootstrap_validates_options_before_touching_the_environment() {
        let root = temp_dir("bootstrap-options");
        let (state, state_root) = state();
        let workspace = workspace_with_component(&root);
        let invalid_url = bootstrap_python(
            &state,
            &workspace,
            "cmp-1",
            ".",
            &RuntimeBootstrapOptions {
                index_url: Some("ftp://example.com/simple".into()),
                ..Default::default()
            },
            None,
            None,
        )
        .expect_err("bad index url");
        assert_eq!(invalid_url.code, BOOTSTRAP_ERROR);
        assert!(invalid_url.message.contains("indexUrl"));

        let missing_wheels = bootstrap_python(
            &state,
            &workspace,
            "cmp-1",
            ".",
            &RuntimeBootstrapOptions {
                offline_wheels: Some(display_path(&root.join("missing-wheels"))),
                ..Default::default()
            },
            None,
            None,
        )
        .expect_err("missing wheels");
        assert_eq!(missing_wheels.code, BOOTSTRAP_ERROR);
        assert!(missing_wheels.message.contains("离线 wheel"));

        let missing_component = bootstrap_python(
            &state,
            &workspace,
            "cmp-missing",
            ".",
            &RuntimeBootstrapOptions::default(),
            None,
            None,
        )
        .expect_err("missing component");
        assert_eq!(missing_component.code, "E_V5_WORKSPACE_NOT_FOUND");
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn bootstrap_refuses_to_override_an_invalid_explicit_interpreter() {
        let root = temp_dir("bootstrap-explicit");
        let (state, state_root) = state();
        let workspace = workspace_with_component(&root);
        let mut file = RuntimeFile::default();
        file.choices.insert(
            runtime_key("cmp-1", "python"),
            RuntimeChoice {
                path: display_path(&root.join("missing-python.exe")),
                source: "explicit".into(),
                selected_at: "now".into(),
            },
        );
        save_runtime_file(&state, &workspace.id, &file).unwrap();
        let error = bootstrap_python(
            &state,
            &workspace,
            "cmp-1",
            ".",
            &RuntimeBootstrapOptions::default(),
            None,
            None,
        )
        .expect_err("explicit blocks bootstrap");
        assert_eq!(error.code, BOOTSTRAP_ERROR);
        assert!(error.message.contains("无效的显式解释器"));
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }

    #[test]
    fn bootstrap_creates_a_venv_and_installs_pytest_offline() {
        let root = temp_dir("bootstrap-flow");
        let (state, state_root) = state();
        let supervisor = match adapters::ensure_pytest(&state) {
            Ok(files) => files.supervisor_script,
            Err(_) => {
                let _ = fs::remove_dir_all(&root);
                let _ = fs::remove_dir_all(&state_root);
                return;
            }
        };
        let base = match select_bootstrap_python(&supervisor) {
            Ok(base) => base,
            Err(_) => {
                let _ = fs::remove_dir_all(&root);
                let _ = fs::remove_dir_all(&state_root);
                return;
            }
        };
        let wheels = root.join("wheels");
        fs::create_dir_all(&wheels).unwrap();
        let wheel_path = wheels.join("pytest-7.0.0-py3-none-any.whl");
        let script = r#"
import sys, zipfile
with zipfile.ZipFile(sys.argv[1], "w") as archive:
    archive.writestr("pytest/__init__.py", "__version__ = '7.0.0'\n")
    archive.writestr("pytest-7.0.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: pytest\nVersion: 7.0.0\n")
    archive.writestr("pytest-7.0.0.dist-info/WHEEL", "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
    archive.writestr("pytest-7.0.0.dist-info/RECORD", "")
"#;
        let status = std::process::Command::new(&base.path)
            .arg("-c")
            .arg(script)
            .arg(&wheel_path)
            .status()
            .expect("build fake wheel");
        assert!(status.success());
        fs::write(root.join("requirements.txt"), "pytest>=7.0\n").unwrap();
        let workspace = workspace_with_component(&root);
        let report = bootstrap_python(
            &state,
            &workspace,
            "cmp-1",
            ".",
            &RuntimeBootstrapOptions {
                offline_wheels: Some(display_path(&wheels)),
                ..Default::default()
            },
            None,
            None,
        )
        .expect("bootstrap");
        assert_eq!(report.state, RuntimeState::Ready);
        let selected = report.selected.expect("selected runtime");
        assert_eq!(selected.kind, "project");
        assert_eq!(selected.pytest_version.as_deref(), Some("7.0.0"));
        assert!(root.join(".venv").join("pyvenv.cfg").is_file());
        let _ = fs::remove_dir_all(&root);
        let _ = fs::remove_dir_all(&state_root);
    }
}
