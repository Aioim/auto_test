use tauri::Manager;
use tauri_plugin_decoration::WebviewWindowExt;

mod path_inspect;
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
/// `detail` 才是能定位的那一句。之前这里把 `DecorationError` 直接丢掉、只回一个
/// `"native"`，于是界面上变成「原生 + 自绘」两条标题栏，且没有任何可排查的线索。
fn report_activation_failure(error: &tauri_plugin_decoration::DecorationError) {
    eprintln!(
        "decoration: activate_decoration failed: kind={:?} detail={} ({error})",
        error.kind(),
        error.detail()
    );
}

/// 前端挂载后调用：把原生标题栏换成应用内标题栏 + 原生窗口控件。
///
/// 返回 `"custom"`（插件接管窗口控件）或 `"native"`（回退原生标题栏，前端必须
/// 收起自绘标题栏，否则两条并存）。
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

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_decoration::init())
        .manage(sidecar::SidecarState::default())
        .invoke_handler(tauri::generate_handler![
            activate_window_chrome,
            path_inspect::discover_project_paths,
            path_inspect::inspect_project_path,
            sidecar::rpc,
            sidecar::sidecar_status,
            sidecar::sidecar_restart
        ])
        .build(tauri::generate_context!())
        .expect("error while building tauri application");

    app.run(|app_handle, event| {
        if let tauri::RunEvent::Exit = event {
            app_handle.state::<sidecar::SidecarState>().shutdown();
        }
    });
}
