/// Every `#[tauri::command]` registered in `lib.rs`.
///
/// Declaring the app manifest turns Tauri's ACL on for application commands:
/// the webview can call only the commands listed here *and* granted in
/// `capabilities/default.json`. Without it, every command is reachable from
/// every window and the permission files are decorative.
const COMMANDS: &[&str] = &[
    "activate_window_chrome",
    "open_path",
    "rpc",
    "sidecar_status",
    "sidecar_restart",
];

fn main() {
    tauri_build::try_build(
        tauri_build::Attributes::new()
            .app_manifest(tauri_build::AppManifest::new().commands(COMMANDS)),
    )
    .expect("failed to run tauri-build");
}
