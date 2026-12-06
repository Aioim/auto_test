use tauri_plugin_decoration::WebviewWindowExt;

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

/// 前端挂载后调用：把原生标题栏换成应用内标题栏 + 原生窗口控件。
#[tauri::command]
async fn activate_window_chrome(window: tauri::WebviewWindow) -> Result<&'static str, String> {
    if let Err(error) = window.activate_decoration().await {
        return restore_window_chrome(&window, error).await;
    }

    #[cfg(target_os = "macos")]
    if let Err(error) = window.set_traffic_lights_inset(16.0, 20.0).await {
        return restore_window_chrome(&window, error).await;
    }

    Ok("custom")
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_decoration::init())
        .invoke_handler(tauri::generate_handler![activate_window_chrome])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
