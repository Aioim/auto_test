//! Command planning for `run.start`: argv/filters/env expansion, executable
//! resolution and Windows batch wrapping.

use std::path::{Path, PathBuf};

use serde_json::Value;

use crate::error::HostError;
use crate::manifest::EngineManifest;
use crate::paths::canonicalize_lenient;

use super::to_posix;

/// One user-selected pytest batch. The case page uses the same number; the
/// host is the fallback for callers that bypass the UI.
const MAX_EXPLICIT_TARGETS: usize = 100;
/// Windows CreateProcess limit is 32,767 UTF-16 units. Leave room for the
/// interpreter path, quoting and the batch wrapper.
#[cfg(windows)]
const WINDOWS_COMMAND_BUDGET: usize = 30_000;

// ---------------------------------------------------------------------------
// Live command runs (`run.start`, command mode)
// ---------------------------------------------------------------------------

const ENV_WHITELIST: [&str; 15] = [
    "PATH",
    "PATHEXT",
    "COMSPEC",
    "SYSTEMROOT",
    "WINDIR",
    "SYSTEMDRIVE",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    "TZ",
];
const ENV_PREFIXES: [&str; 17] = [
    "PYTHON",
    "JAVA_HOME",
    "GO",
    "GIT_",
    "NODE_",
    "NPM_",
    "RUSTUP",
    "CARGO_",
    "MAVEN_",
    "GRADLE_",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "PYTEST_",
];

pub(super) struct Plan {
    pub(super) argv: Vec<String>,
    pub(super) cwd: PathBuf,
    pub(super) results_dir: Option<PathBuf>,
    pub(super) env: Vec<(String, String)>,
    pub(super) raw_arg: Option<String>,
}

pub(crate) fn run_error(code: &str, message: impl Into<String>) -> HostError {
    HostError::new(code, message)
}

fn render(token: &str, values: &[(&str, &str)], field: &str) -> Result<String, HostError> {
    let mut out = String::with_capacity(token.len());
    let mut rest = token;
    while let Some(open) = rest.find('{') {
        out.push_str(&rest[..open]);
        let after = &rest[open + 1..];
        let Some(close) = after.find('}') else {
            return Err(run_error(
                "E_ENGINE_SCHEMA",
                format!("{field} 含有未闭合的占位符"),
            ));
        };
        let key = &after[..close];
        let Some((_, value)) = values.iter().find(|(name, _)| *name == key) else {
            return Err(run_error(
                "E_ENGINE_SCHEMA",
                format!("{field} 残留未知占位符 {{{key}}}"),
            ));
        };
        out.push_str(value);
        rest = &after[close + 1..];
    }
    if rest.contains('}') {
        return Err(run_error(
            "E_ENGINE_SCHEMA",
            format!("{field} 含有未闭合的占位符"),
        ));
    }
    out.push_str(rest);
    Ok(out)
}

pub(super) fn relative_native(path: &Path, base: &Path) -> String {
    match path.strip_prefix(base) {
        Ok(relative) => {
            let value = to_posix(relative).replace('/', std::path::MAIN_SEPARATOR_STR);
            if value.is_empty() {
                ".".to_string()
            } else {
                value
            }
        }
        Err(_) => path.to_string_lossy().into_owned(),
    }
}

fn merged_env(runtime_env: &std::collections::BTreeMap<String, String>) -> Vec<(String, String)> {
    let mut merged: Vec<(String, String)> = Vec::new();
    for (key, value) in std::env::vars() {
        if keep_env(&key) {
            merged.push((key, value));
        }
    }
    for (key, value) in runtime_env {
        if key.eq_ignore_ascii_case("PATH") {
            if let Some(existing) = merged
                .iter_mut()
                .find(|(name, _)| name.eq_ignore_ascii_case("PATH"))
            {
                if !existing.1.is_empty() && !value.is_empty() {
                    existing.1.push(if cfg!(windows) { ';' } else { ':' });
                    existing.1.push_str(value);
                } else if existing.1.is_empty() {
                    existing.1 = value.clone();
                }
            } else {
                merged.push((key.clone(), value.clone()));
            }
        } else {
            merged.retain(|(name, _)| !name.eq_ignore_ascii_case(key));
            merged.push((key.clone(), value.clone()));
        }
    }
    merged
}

pub(crate) fn keep_env(key: &str) -> bool {
    let upper = key.to_ascii_uppercase();
    ENV_WHITELIST.contains(&upper.as_str())
        || ENV_PREFIXES
            .iter()
            .any(|prefix| upper.starts_with(prefix.to_ascii_uppercase().as_str()))
}

pub(super) fn clean_results(directory: &Path, root: &Path) {
    let Ok(resolved) = canonicalize_lenient(directory) else {
        return;
    };
    if !resolved.starts_with(root) {
        return;
    }
    let _ = std::fs::remove_dir_all(&resolved);
}

pub(crate) fn pathext() -> Vec<String> {
    let raw = std::env::var("PATHEXT").unwrap_or_else(|_| ".COM;.EXE;.BAT;.CMD".to_string());
    raw.split(';')
        .map(|item| item.trim().to_string())
        .filter(|item| !item.is_empty())
        .collect()
}

fn resolve_executable(name: &str, cwd: &Path) -> Option<PathBuf> {
    if name.trim().is_empty() {
        return None;
    }
    let direct = Path::new(name);
    if direct.is_absolute() || name.contains('/') || name.contains('\\') {
        let candidate = if direct.is_absolute() {
            direct.to_path_buf()
        } else {
            cwd.join(direct)
        };
        if candidate.is_file() {
            return Some(canonicalize_lenient(&candidate).unwrap_or(candidate));
        }
    }
    let local = cwd.join(name);
    if local.is_file() {
        return Some(canonicalize_lenient(&local).unwrap_or(local));
    }
    #[cfg(windows)]
    {
        for suffix in pathext() {
            let candidate = cwd.join(format!("{name}{suffix}"));
            if candidate.is_file() {
                return Some(canonicalize_lenient(&candidate).unwrap_or(candidate));
            }
        }
    }
    let path = std::env::var_os("PATH")?;
    for directory in std::env::split_paths(&path) {
        let candidate = directory.join(name);
        if candidate.is_file() {
            return Some(canonicalize_lenient(&candidate).unwrap_or(candidate));
        }
        #[cfg(windows)]
        {
            for suffix in pathext() {
                let candidate = directory.join(format!("{name}{suffix}"));
                if candidate.is_file() {
                    return Some(canonicalize_lenient(&candidate).unwrap_or(candidate));
                }
            }
        }
    }
    None
}

fn quote_windows_arg(arg: &str) -> String {
    if arg.is_empty() {
        return "\"\"".to_string();
    }
    if !arg
        .chars()
        .any(|character| character.is_whitespace() || "\"&|<>^".contains(character))
    {
        return arg.to_string();
    }
    format!("\"{}\"", arg.replace('"', "\\\""))
}

fn reject_cmd_metachars(values: &[String]) -> Result<(), HostError> {
    let bad: Vec<char> = values
        .iter()
        .flat_map(|value| value.chars())
        .filter(|character| "&|<>^%\r\n".contains(*character))
        .collect();
    if bad.is_empty() {
        Ok(())
    } else {
        Err(run_error(
            "E_ENGINE_SCHEMA",
            format!("参数包含 Windows 命令元字符（{bad:?}），已拒绝"),
        ))
    }
}

/// Resolve `argv[0]` and wrap `.cmd/.bat` files in `cmd /d /s /c`.
/// Returns the raw command-line suffix needed when a batch wrapper is used.
fn resolve_command(
    argv: &mut Vec<String>,
    cwd: &Path,
    dynamic: &[String],
) -> Result<Option<String>, HostError> {
    let Some(first) = argv.first().cloned() else {
        return Ok(None);
    };
    let Some(resolved) = resolve_executable(&first, cwd) else {
        return Ok(None);
    };
    argv[0] = resolved.to_string_lossy().into_owned();
    #[cfg(not(windows))]
    {
        let _ = dynamic;
        return Ok(None);
    }
    #[cfg(windows)]
    {
        let extension = resolved
            .extension()
            .and_then(|extension| extension.to_str())
            .unwrap_or("")
            .to_ascii_lowercase();
        if extension != "cmd" && extension != "bat" {
            let _ = dynamic;
            return Ok(None);
        }
        reject_cmd_metachars(dynamic)?;
        let inner = argv
            .iter()
            .map(|item| quote_windows_arg(item))
            .collect::<Vec<_>>()
            .join(" ");
        let comspec = std::env::var("COMSPEC").unwrap_or_else(|_| "cmd.exe".to_string());
        *argv = vec![
            comspec,
            "/d".to_string(),
            "/s".to_string(),
            "/c".to_string(),
            inner.clone(),
        ];
        Ok(Some(format!("\"{inner}\"")))
    }
}

pub(super) fn build_plan(
    manifest: &EngineManifest,
    project_root: &Path,
    python: &str,
    targets: &[String],
    filters: &Value,
    env_label: Option<&str>,
) -> Result<Plan, HostError> {
    let execution = &manifest.execution;
    if execution.mode != "command" {
        return Err(run_error(
            "E_UNSUPPORTED",
            format!("引擎执行模式为 {}，不能直接运行命令", execution.mode),
        ));
    }
    let root = canonicalize_lenient(project_root)
        .map_err(|error| HostError::io(format!("项目根无法解析：{error}")))?;
    let cwd = canonicalize_lenient(&root.join(&execution.cwd))
        .map_err(|_| run_error("E_OUTSIDE_ROOT", "execution.cwd 超出项目根"))?;
    if !cwd.starts_with(&root) {
        return Err(run_error("E_OUTSIDE_ROOT", "execution.cwd 超出项目根"));
    }
    let results_dir = execution.results.as_ref().map(|spec| root.join(&spec.dir));
    if results_dir.is_none()
        && execution
            .argv
            .iter()
            .any(|item| item.contains("{resultsDir}"))
    {
        return Err(run_error(
            "E_ENGINE_SCHEMA",
            "execution.argv 使用了 {resultsDir}，但清单没有声明 execution.results",
        ));
    }
    let results_token = results_dir
        .as_ref()
        .map(|path| relative_native(path, &cwd))
        .unwrap_or_default();
    let root_token = root.to_string_lossy().into_owned();
    let base_values = [
        ("resultsDir", results_token.as_str()),
        ("projectRoot", root_token.as_str()),
        ("python", python),
    ];
    let mut argv: Vec<String> = execution
        .argv
        .iter()
        .map(|item| render(item, &base_values, "execution.argv"))
        .collect::<Result<_, _>>()?;
    let mut dynamic: Vec<String> = Vec::new();

    let mut selected: Vec<String> = targets
        .iter()
        .filter(|target| !target.is_empty())
        .cloned()
        .collect();
    if selected.len() > MAX_EXPLICIT_TARGETS {
        return Err(run_error(
            "E_VALIDATION",
            format!(
                "一次最多运行 {MAX_EXPLICIT_TARGETS} 条目标，当前选择了 {} 条；请缩小筛选范围后分批运行",
                selected.len()
            ),
        ));
    }
    if let Some(spec) = execution.targets.as_ref() {
        if selected.is_empty() {
            selected = spec.default.clone();
        }
        if !selected.is_empty() {
            if spec.mode == "file" {
                let mut resolved = Vec::new();
                for (index, target) in selected.iter().enumerate() {
                    if target.contains('\\')
                        || target.starts_with('/')
                        || target
                            .chars()
                            .nth(1)
                            .map(|character| character == ':')
                            .unwrap_or(false)
                    {
                        return Err(run_error(
                            "E_ENGINE_SCHEMA",
                            format!("targets[{index}] 必须是项目相对 POSIX 路径"),
                        ));
                    }
                    if target.split('/').any(|part| part == "..") {
                        return Err(run_error(
                            "E_OUTSIDE_ROOT",
                            format!("targets[{index}] 不能包含 .."),
                        ));
                    }
                    let absolute = canonicalize_lenient(&root.join(target)).map_err(|_| {
                        run_error("E_OUTSIDE_ROOT", format!("targets[{index}] 超出项目根"))
                    })?;
                    if !absolute.starts_with(&root) {
                        return Err(run_error(
                            "E_OUTSIDE_ROOT",
                            format!("targets[{index}] 超出项目根"),
                        ));
                    }
                    resolved.push(relative_native(&absolute, &cwd));
                }
                selected = resolved;
            } else {
                for (index, target) in selected.iter().enumerate() {
                    if target.trim().is_empty() {
                        return Err(run_error(
                            "E_ENGINE_SCHEMA",
                            format!("targets[{index}] 不能为空"),
                        ));
                    }
                }
            }
            let uses_single = spec.argv.iter().any(|item| item.contains("{target}"));
            let uses_plural = spec.argv.iter().any(|item| item.contains("{targets}"));
            if uses_single && uses_plural {
                return Err(run_error(
                    "E_ENGINE_SCHEMA",
                    "execution.targets.argv 不能同时使用 {target} 和 {targets}",
                ));
            }
            if uses_single {
                for target in &selected {
                    for item in &spec.argv {
                        argv.push(render(
                            item,
                            &[("target", target.as_str())],
                            "execution.targets.argv",
                        )?);
                    }
                }
            } else {
                let joined = selected.join(&spec.join);
                for item in &spec.argv {
                    argv.push(render(
                        item,
                        &[("targets", joined.as_str())],
                        "execution.targets.argv",
                    )?);
                }
            }
            dynamic.extend(selected.iter().cloned());
        }
    } else if !selected.is_empty() {
        return Err(run_error(
            "E_UNSUPPORTED",
            "引擎未声明 execution.targets，不能按目标运行",
        ));
    }

    let mut filter_values: Vec<(String, Vec<String>)> = Vec::new();
    if let Some(object) = filters.as_object() {
        for (name, value) in object {
            let values = match value {
                Value::String(text) => vec![text.clone()],
                Value::Array(items) => items
                    .iter()
                    .filter_map(Value::as_str)
                    .filter(|text| !text.is_empty())
                    .map(str::to_string)
                    .collect(),
                _ => Vec::new(),
            };
            filter_values.push((name.clone(), values));
        }
    }
    for (name, _) in &filter_values {
        if !execution.filters.iter().any(|filter| filter.name == *name) {
            return Err(run_error(
                "E_UNSUPPORTED_FILTER",
                format!("引擎不支持过滤器 {name}"),
            ));
        }
    }
    for filter in &execution.filters {
        let Some((_, values)) = filter_values.iter().find(|(name, _)| *name == filter.name) else {
            continue;
        };
        for single in values {
            dynamic.push(single.clone());
            for item in &filter.argv {
                argv.push(render(
                    item,
                    &[("value", single.as_str())],
                    &format!("execution.filters.{}", filter.name),
                )?);
            }
        }
    }
    if let Some(env_label) = env_label.filter(|label| !label.is_empty()) {
        dynamic.push(env_label.to_string());
        for item in &execution.env_argv {
            argv.push(render(item, &[("value", env_label)], "execution.env.argv")?);
        }
    }
    if argv.is_empty() {
        return Err(run_error(
            "E_ENGINE_SCHEMA",
            "命令为空：清单声明的 argv 与目标组合后没有任何参数",
        ));
    }
    #[cfg(windows)]
    {
        let command_line = argv
            .iter()
            .map(|item| quote_windows_arg(item))
            .collect::<Vec<_>>()
            .join(" ");
        if command_line.chars().count() > WINDOWS_COMMAND_BUDGET {
            return Err(run_error(
                "E_VALIDATION",
                "本次运行目标过多，Windows 命令行超过安全长度；请缩小筛选范围后分批运行",
            ));
        }
    }
    let raw_arg = resolve_command(&mut argv, &cwd, &dynamic)?;
    Ok(Plan {
        argv,
        cwd,
        results_dir,
        env: merged_env(&manifest.runtime.env),
        raw_arg,
    })
}
