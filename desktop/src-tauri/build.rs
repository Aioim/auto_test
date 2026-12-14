/// Every `#[tauri::command]` registered in `lib.rs`.
///
/// Declaring the app manifest turns Tauri's ACL on for application commands:
/// the webview can call only the commands listed here *and* granted in
/// `capabilities/default.json`. Without it, every command is reachable from
/// every window and the permission files are decorative.
const COMMANDS: &[&str] = &[
    "activate_window_chrome",
    "open_path",
    "export_diagnostics",
    "host_adapter_status",
    "host_adapter_start",
    "host_adapter_restart",
    "host_adapter_shutdown",
    "host_project_open",
    "host_project_close",
    "host_project_status",
    "host_project_recent",
    "host_project_roots",
    "host_project_info",
    "host_project_config_set",
    "host_project_paths",
    "host_project_validate",
    "host_project_python_detect",
    "host_project_python_repair",
    "host_project_scan",
    "host_fs_stat",
    "host_fs_read_text",
    "host_fs_list",
    "host_fs_write_text",
    "host_edit_undo",
    "host_draft_save",
    "host_draft_get",
    "host_draft_list",
    "host_draft_clear",
    "host_git_diff",
    "host_case_templates",
    "host_case_create",
    "host_case_validate",
    "host_git_status",
    "host_workspace_open",
    "host_workspace_status",
    "host_workspace_get",
    "host_workspace_unit",
    "host_workspace_rows",
    "host_workspace_refresh",
    "host_workspace_delta",
    "host_workspace_data_rows",
    "host_workspace_diagnostics",
    "host_workspace_watch_status",
    "host_workspace_git",
    "host_workspace_close",
    "host_workspace_runs",
    "host_run_import",
    "host_run_status",
    "host_run_log",
    "host_run_start",
    "host_run_cancel",
    "host_run_attachment",
    "host_run_list",
    "host_run_latest",
];

fn main() {
    tauri_build::try_build(
        tauri_build::Attributes::new()
            .app_manifest(tauri_build::AppManifest::new().commands(COMMANDS)),
    )
    .expect("failed to run tauri-build");
}
