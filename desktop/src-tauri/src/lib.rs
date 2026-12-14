use tauri::Manager;
use tauri_plugin_decoration::WebviewWindowExt;

mod diagnostics;
pub mod host;
mod logging;
mod sidecar;

/// 激活自定义窗口装饰失败时，恢复原生标题栏，保证窗口仍可用。
async fn restore_window_chrome(
    window: &tauri::WebviewWindow,
    activation_error: impl std::fmt::Display,
) -> Result<&'static str, String> {
    match window.restore_decoration().await {
        Ok(()) => Ok("native"),
        Err(restore_error) => Err(format!(
            "custom decoration failed ({activation_error}); native restoration failed ({restore_error})"
        )),
    }
}

/// 激活失败必须留下原因：`kind` 区分「前端文档/样式表没准备好」还是「原生置位失败」，
/// `detail` 才是能定位的那一句。
fn report_activation_failure(error: &tauri_plugin_decoration::DecorationError) {
    logging::log(
        "ERROR",
        "decoration",
        &format!(
            "activate_decoration failed: kind={:?} detail={} ({error})",
            error.kind(),
            error.detail()
        ),
    );
    eprintln!(
        "decoration: activate_decoration failed: kind={:?} detail={} ({error})",
        error.kind(),
        error.detail()
    );
}

/// 前端挂载后调用：把原生标题栏换成应用内标题栏 + 原生窗口控件。
#[tauri::command]
async fn activate_window_chrome(window: tauri::WebviewWindow) -> Result<&'static str, String> {
    if let Err(error) = window.activate_decoration().await {
        report_activation_failure(&error);
        return restore_window_chrome(&window, &error).await;
    }

    #[cfg(target_os = "macos")]
    if let Err(error) = window.set_traffic_lights_inset(16.0, 20.0).await {
        report_activation_failure(&error);
        return restore_window_chrome(&window, &error).await;
    }

    Ok("custom")
}

/// 校验「在外部打开」的路径。
///
/// 只接受项目根内的绝对、存在、本地路径；拒绝控制字符与 UNC 路径。真正的打开
/// 走 `ShellExecuteW`，不经过 `cmd /C start`：后者会把文件名里的 `&` 当成命令
/// 分隔符（实测 `a&ver` 会执行第二条命令）。`ShellExecuteW` 不经过 shell，所以
/// 文件名里的 `& % ^` 都是合法字符，不需要黑名单。
///
/// `project_root` 是必需参数：`open_path` 是一个「启动文件」原语，若不限制在
/// 项目根内，WebView 里的任何脚本都能把任意本地可执行文件交给系统执行。
fn validate_open_path(path: &str, project_root: &str) -> Result<std::path::PathBuf, String> {
    if path.is_empty() {
        return Err("路径不能为空".into());
    }
    if project_root.is_empty() {
        return Err("缺少项目根，拒绝打开".into());
    }
    if path.chars().any(|character| character.is_control()) {
        return Err("路径包含控制字符".into());
    }
    if path.starts_with("\\\\") || path.starts_with("//") {
        return Err("不支持网络共享路径".into());
    }
    let target = std::path::PathBuf::from(path);
    if !target.is_absolute() {
        return Err("只接受绝对路径".into());
    }
    if !target.exists() {
        return Err(format!("路径不存在：{path}"));
    }
    let canonical = target
        .canonicalize()
        .map_err(|error| format!("路径无法解析：{error}"))?;
    let root = std::path::PathBuf::from(project_root)
        .canonicalize()
        .map_err(|error| format!("项目根无法解析：{error}"))?;
    if !canonical.starts_with(&root) {
        return Err("只允许打开项目根内的文件".into());
    }
    Ok(canonical)
}

#[cfg(target_os = "windows")]
mod windows_open {
    use std::ffi::{c_void, OsStr};
    use std::os::windows::ffi::OsStrExt;
    use std::path::Path;

    #[link(name = "shell32")]
    extern "system" {
        fn ShellExecuteW(
            hwnd: *mut c_void,
            operation: *const u16,
            file: *const u16,
            parameters: *const u16,
            directory: *const u16,
            show_cmd: i32,
        ) -> isize;
    }

    fn wide(value: &OsStr) -> Vec<u16> {
        value.encode_wide().chain(std::iter::once(0)).collect()
    }

    /// Open with the user's default handler. No parameters are passed, so a
    /// file name can never be interpreted as an argument or a shell command.
    pub fn open(path: &Path) -> Result<(), String> {
        let target = wide(path.as_os_str());
        let operation = wide(OsStr::new("open"));
        // SAFETY: NUL-terminated strings outlive the call; no output buffers.
        let result = unsafe {
            ShellExecuteW(
                std::ptr::null_mut(),
                operation.as_ptr(),
                target.as_ptr(),
                std::ptr::null(),
                std::ptr::null(),
                1, // SW_SHOWNORMAL
            )
        };
        if result <= 32 {
            Err(format!("无法打开路径（ShellExecuteW 返回 {result}）"))
        } else {
            Ok(())
        }
    }
}

/// 用系统默认程序打开一个文件或目录（编辑器的「在外部打开」）。
#[tauri::command]
fn open_path(path: String, project_root: String) -> Result<(), String> {
    let target = validate_open_path(&path, &project_root)?;
    #[cfg(target_os = "windows")]
    {
        windows_open::open(&target)
    }
    #[cfg(target_os = "macos")]
    {
        std::process::Command::new("open")
            .arg(&target)
            .spawn()
            .map_err(|error| error.to_string())?;
        Ok(())
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        std::process::Command::new("xdg-open")
            .arg(&target)
            .spawn()
            .map_err(|error| error.to_string())?;
        Ok(())
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_decoration::init())
        .plugin(tauri_plugin_dialog::init())
        .manage(sidecar::SidecarState::default())
        .manage(host::HostState::default())
        .setup(|app| {
            // Workspace notifications (`workspace.changed` / `workspace.build`)
            // are forwarded to the WebView through the app handle.
            app.state::<host::HostState>()
                .attach_app(app.handle().clone());
            autotest_host_core::log::set_sink(Box::new(|level, target, message| {
                logging::log(level, target, message);
            }));
            // 打包后没有控制台：日志必须在窗口出现之前就落盘，否则第一次启动
            // 失败（sidecar 起不来、Python 缺失）不会留下任何证据。
            match app.path().app_log_dir() {
                Ok(directory) => {
                    if let Err(error) = logging::init(&directory) {
                        eprintln!(
                            "logging: 日志目录不可写（{}）：{error}",
                            directory.display()
                        );
                    }
                }
                Err(error) => eprintln!("logging: 取日志目录失败：{error}"),
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            activate_window_chrome,
            open_path,
            diagnostics::export_diagnostics,
            sidecar::rpc,
            sidecar::sidecar_status,
            sidecar::sidecar_restart,
            host::host_adapter_status,
            host::host_adapter_start,
            host::host_adapter_restart,
            host::host_adapter_shutdown,
            host::host_project_open,
            host::host_project_close,
            host::host_project_status,
            host::host_project_recent,
            host::host_project_roots,
            host::host_project_info,
            host::host_project_config_set,
            host::host_project_paths,
            host::host_project_validate,
            host::host_project_python_detect,
            host::host_project_python_repair,
            host::host_project_scan,
            host::host_fs_stat,
            host::host_fs_read_text,
            host::host_fs_list,
            host::host_fs_write_text,
            host::host_edit_undo,
            host::host_draft_save,
            host::host_draft_get,
            host::host_draft_list,
            host::host_draft_clear,
            host::host_git_diff,
            host::host_case_templates,
            host::host_case_create,
            host::host_case_validate,
            host::host_git_status,
            host::host_workspace_open,
            host::host_workspace_status,
            host::host_workspace_get,
            host::host_workspace_unit,
            host::host_workspace_rows,
            host::host_workspace_refresh,
            host::host_workspace_delta,
            host::host_workspace_data_rows,
            host::host_workspace_diagnostics,
            host::host_workspace_watch_status,
            host::host_workspace_git,
            host::host_workspace_close,
            host::host_workspace_runs,
            host::host_run_import,
            host::host_run_status,
            host::host_run_log,
            host::host_run_start,
            host::host_run_cancel,
            host::host_run_attachment,
            host::host_run_list,
            host::host_run_latest
        ])
        .build(tauri::generate_context!())
        .expect("error while building tauri application");

    app.run(|app_handle, event| {
        if let tauri::RunEvent::Exit = event {
            app_handle.state::<sidecar::SidecarState>().shutdown();
            app_handle.state::<host::HostState>().adapter().shutdown();
        }
    });
}

#[cfg(test)]
mod tests {
    use super::validate_open_path;

    #[test]
    fn rejects_command_metacharacters() {
        // The old `cmd /C start "" <path>` executed the second command.
        assert!(validate_open_path("C:/tmp/a&ver", "C:/tmp").is_err());
        assert!(validate_open_path("C:/tmp/a|ver", "C:/tmp").is_err());
        assert!(validate_open_path("C:/tmp/a^b", "C:/tmp").is_err());
        assert!(validate_open_path("C:/tmp/a\"b", "C:/tmp").is_err());
    }

    #[test]
    fn rejects_relative_and_unc_paths() {
        assert!(validate_open_path("docs/readme.md", "C:/tmp").is_err());
        assert!(validate_open_path(r"\\server\share\file.txt", "C:/tmp").is_err());
        assert!(validate_open_path("", "C:/tmp").is_err());
    }

    #[test]
    fn rejects_control_characters() {
        assert!(validate_open_path("C:/tmp/a\nb", "C:/tmp").is_err());
    }

    #[test]
    fn accepts_an_existing_local_file() {
        // ``temp_dir`` can be locked down (sandboxed runners); ``target/`` is
        // always writable from a build and keeps the test self-contained.
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join(format!("autotest-open-path-{}.txt", std::process::id()));
        std::fs::write(&path, b"x").expect("write probe file");
        let result = validate_open_path(
            path.to_str().expect("utf-8 probe path"),
            path.parent()
                .expect("probe parent")
                .to_str()
                .expect("utf-8 root"),
        );
        std::fs::remove_file(&path).ok();
        assert!(result.is_ok(), "{result:?}");
    }
}
