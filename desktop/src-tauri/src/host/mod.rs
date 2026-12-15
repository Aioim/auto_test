//! Tauri command surface for the V5 host.
//!
//! All legacy project/engine/sidecar commands were removed from the runtime
//! handler. This module contains only V5 commands and the shared blocking
//! helper; workspace state lives in the V5 state directory via the service.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::time::Duration;

use serde_json::Value;
use tauri::{AppHandle, Emitter};

use autotest_host_core::error::HostError;
use autotest_host_core::v5::model::Workspace as V5Workspace;
use autotest_host_core::v5::model::{Role as V5Role, Side as V5Side};
use autotest_host_core::v5::service::{
    AddOutcome as V5AddOutcome, RelocateOutcome as V5RelocateOutcome,
    RemoveOutcome as V5RemoveOutcome, WorkspaceList as V5WorkspaceList,
    WorkspaceService as V5WorkspaceService,
};
use autotest_host_core::v5::resolve::ResolvedExecution as V5ResolvedExecution;
use autotest_host_core::v5::run::{
    RunAttachmentContent as V5RunAttachmentContent, RunRecord as V5RunRecord,
    RunRequest as V5RunRequest, RunSummary as V5RunSummary,
};
use autotest_host_core::v5::runtime::{
    RuntimeBootstrapOptions as V5RuntimeBootstrapOptions,
    RuntimeReport as V5RuntimeReport,
};
use autotest_host_core::v5::runtime_jobs::{
    validate_request as validate_runtime_bootstrap_request,
    RuntimeBootstrapJob as V5RuntimeBootstrapJob,
    RuntimeBootstrapRequest as V5RuntimeBootstrapRequest,
    RuntimeJobManager as V5RuntimeJobManager,
};
use autotest_host_core::v5::semantic::SemanticSummary as V5SemanticSummary;
use autotest_host_core::v5::fileops::{
    ApplyOptions as V5ApplyOptions, ApplyOutcome as V5ApplyOutcome,
    FileChange as V5FileChange, SnapshotEntry as V5SnapshotEntry, SourceFile as V5SourceFile,
};
use autotest_host_core::v5::drafts::DraftRecord as V5DraftRecord;
use autotest_host_core::v5::validate::FileValidation as V5FileValidation;
use autotest_host_core::v5::templates::{
    BuiltinCapabilities as V5BuiltinCapabilities, CaseCreateOutcome as V5CaseCreateOutcome,
    CaseTemplate as V5CaseTemplate, DataCreateOutcome as V5DataCreateOutcome,
    DataTemplate as V5DataTemplate,
};
use autotest_host_core::v5::jobs::{ScanJob as V5ScanJob, ScanJobManager as V5ScanJobManager};
use autotest_host_core::v5::scaffold::ProjectInitRequest as V5ProjectInitRequest;
use autotest_host_core::v5::state::V5State;

/// Run blocking host work off the UI thread; a Tauri command must never make
/// the window wait for a spawn, a 20-second handshake, or a git invocation.
async fn run_blocking<T, F>(work: F) -> Result<T, HostError>
where
    T: Send + 'static,
    F: FnOnce() -> Result<T, HostError> + Send + 'static,
{
    match tauri::async_runtime::spawn_blocking(work).await {
        Ok(result) => result,
        Err(error) => Err(HostError::internal(format!("后台任务失败：{error}"))),
    }
}


// ---------------------------------------------------------------------------
// V5 workspace commands
// ---------------------------------------------------------------------------
//
// These commands are the new entry point. They read only the V5 state
// directory and never touch `projects.json`, `.autotest`, engine packages,
// registries or trust records.

#[tauri::command]
pub async fn host_v5_workspace_list() -> Result<V5WorkspaceList, HostError> {
    run_blocking(|| Ok(V5WorkspaceService::from_env().list()?)).await
}

#[tauri::command]
pub async fn host_v5_workspace_get(
    id: Option<String>,
) -> Result<Option<V5Workspace>, HostError> {
    run_blocking(move || V5WorkspaceService::from_env().get(id.as_deref())).await
}

#[tauri::command]
pub async fn host_v5_workspace_add(path: String) -> Result<V5AddOutcome, HostError> {
    run_blocking(move || V5WorkspaceService::from_env().add(Path::new(&path))).await
}

#[tauri::command]
pub async fn host_v5_workspace_select(id: String) -> Result<V5WorkspaceList, HostError> {
    run_blocking(move || V5WorkspaceService::from_env().select(&id)).await
}

#[tauri::command]
pub async fn host_v5_workspace_rescan(id: String) -> Result<V5Workspace, HostError> {
    run_blocking(move || V5WorkspaceService::from_env().rescan(&id)).await
}

#[tauri::command]
pub async fn host_v5_workspace_remove(id: String) -> Result<V5RemoveOutcome, HostError> {
    run_blocking(move || V5WorkspaceService::from_env().remove(&id)).await
}

#[tauri::command]
pub async fn host_v5_workspace_relocate(
    id: String,
    path: String,
) -> Result<V5RelocateOutcome, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().relocate(&id, Path::new(&path))
    })
    .await
}

#[tauri::command]
pub async fn host_v5_workspace_add_async(
    path: String,
    app: AppHandle,
) -> Result<V5ScanJob, HostError> {
    let job = run_blocking(move || {
        let state = V5State::new(V5State::default_dir());
        Ok(V5ScanJobManager::global().start_add(state, PathBuf::from(path)))
    })
    .await?;
    watch_scan_job(app, job.id.clone());
    Ok(job)
}

#[tauri::command]
pub async fn host_v5_project_init(
    parent_dir: String,
    name: String,
    template: Option<String>,
    python: Option<String>,
    git_init: Option<bool>,
    app: AppHandle,
) -> Result<V5ScanJob, HostError> {
    let request = V5ProjectInitRequest {
        parent_dir,
        name,
        template,
        python,
        git_init: git_init.unwrap_or(false),
    };
    let job = run_blocking(move || {
        let state = V5State::new(V5State::default_dir());
        Ok(V5ScanJobManager::global().start_init(state, request))
    })
    .await?;
    watch_scan_job(app, job.id.clone());
    Ok(job)
}

#[tauri::command]
pub async fn host_v5_workspace_rescan_async(
    id: String,
    app: AppHandle,
) -> Result<V5ScanJob, HostError> {
    let job = run_blocking(move || {
        let state = V5State::new(V5State::default_dir());
        let workspace = state.load_model(&id)?;
        Ok(V5ScanJobManager::global().start_rescan(
            state,
            &id,
            PathBuf::from(workspace.root),
        ))
    })
    .await?;
    watch_scan_job(app, job.id.clone());
    Ok(job)
}

#[tauri::command]
pub async fn host_v5_scan_status(job_id: String) -> Result<Option<V5ScanJob>, HostError> {
    run_blocking(move || Ok(V5ScanJobManager::global().get(&job_id))).await
}

#[tauri::command]
pub async fn host_v5_scan_cancel(job_id: String) -> Result<bool, HostError> {
    run_blocking(move || Ok(V5ScanJobManager::global().cancel(&job_id))).await
}

fn watch_scan_job(app: AppHandle, job_id: String) {
    std::thread::spawn(move || {
        let manager = V5ScanJobManager::global();
        let mut last = String::new();
        loop {
            let Some(job) = manager.get(&job_id) else {
                break;
            };
            let signature = format!(
                "{:?}|{}|{}|{}",
                job.state,
                job.phase,
                job.percent.unwrap_or(0),
                job.message
            );
            if signature != last {
                let _ = app.emit("workspace.scan.progress", &job);
                last = signature;
            }
            if job.state.is_terminal() {
                let _ = app.emit("workspace.scan.done", &job);
                break;
            }
            std::thread::sleep(Duration::from_millis(120));
        }
    });
}

#[tauri::command]
pub async fn host_v5_component_override_set(
    id: String,
    path: String,
    role: Option<V5Role>,
    sides: Option<Vec<V5Side>>,
    remove: bool,
) -> Result<V5Workspace, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().set_component_override(
            &id,
            &path,
            role,
            sides,
            remove,
        )
    })
    .await
}

#[tauri::command]
pub async fn host_v5_scope_resolve(
    id: String,
    scope_id: String,
) -> Result<V5ResolvedExecution, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().resolve_scope(&id, &scope_id)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_scope_resolved(
    id: String,
    scope_id: String,
) -> Result<Option<V5ResolvedExecution>, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().get_resolved(&id, &scope_id)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_run_start(
    id: String,
    scope_id: String,
    targets: Option<Vec<String>>,
    markers: Option<String>,
    keyword: Option<String>,
    timeout_secs: Option<u64>,
    profile: Option<String>,
) -> Result<V5RunRecord, HostError> {
    let request = V5RunRequest {
        targets: targets.unwrap_or_default(),
        markers,
        keyword,
        timeout_secs,
        profile,
    };
    run_blocking(move || {
        V5WorkspaceService::from_env().start_run(&id, &scope_id, &request)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_run_cancel(
    id: String,
    scope_id: String,
    run_id: String,
) -> Result<bool, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().cancel_run(&id, &scope_id, &run_id)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_run_get(
    id: String,
    scope_id: String,
    run_id: String,
) -> Result<Option<V5RunRecord>, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().get_run(&id, &scope_id, &run_id)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_run_list(
    id: String,
    scope_id: String,
    limit: Option<usize>,
) -> Result<Vec<V5RunSummary>, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().list_runs(&id, &scope_id, limit)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_run_index(
    id: String,
    limit: Option<usize>,
) -> Result<Vec<V5RunSummary>, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().list_workspace_runs(&id, limit)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_run_log(
    id: String,
    scope_id: String,
    run_id: String,
) -> Result<Option<String>, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().read_run_log(&id, &scope_id, &run_id)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_run_attachment(
    id: String,
    scope_id: String,
    run_id: String,
    name: String,
) -> Result<V5RunAttachmentContent, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().read_run_attachment(
            &id, &scope_id, &run_id, &name,
        )
    })
    .await
}

#[tauri::command]
pub async fn host_v5_runtime_detect(
    id: String,
    component_id: String,
    config_root: Option<String>,
) -> Result<V5RuntimeReport, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().detect_runtime(
            &id,
            &component_id,
            config_root.as_deref(),
        )
    })
    .await
}

#[tauri::command]
pub async fn host_v5_runtime_select(
    id: String,
    component_id: String,
    language: String,
    path: Option<String>,
    config_root: Option<String>,
) -> Result<V5RuntimeReport, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().select_runtime(
            &id,
            &component_id,
            &language,
            path.as_deref(),
            config_root.as_deref(),
        )
    })
    .await
}

#[tauri::command]
pub async fn host_v5_runtime_bootstrap(
    id: String,
    component_id: String,
    config_root: Option<String>,
    index_url: Option<String>,
    offline_wheels: Option<String>,
    upgrade: Option<bool>,
    app: AppHandle,
) -> Result<V5RuntimeBootstrapJob, HostError> {
    let request = V5RuntimeBootstrapRequest {
        workspace_id: id,
        component_id,
        config_root,
        options: V5RuntimeBootstrapOptions {
            index_url,
            offline_wheels,
            upgrade: upgrade.unwrap_or(false),
        },
    };
    let job = run_blocking(move || {
        validate_runtime_bootstrap_request(&request)?;
        let state = V5State::new(V5State::default_dir());
        Ok(V5RuntimeJobManager::global().start(state, request))
    })
    .await?;
    watch_runtime_job(app, job.id.clone());
    Ok(job)
}

#[tauri::command]
pub async fn host_v5_runtime_bootstrap_status(
    job_id: String,
) -> Result<Option<V5RuntimeBootstrapJob>, HostError> {
    run_blocking(move || Ok(V5RuntimeJobManager::global().get(&job_id))).await
}

#[tauri::command]
pub async fn host_v5_runtime_bootstrap_cancel(job_id: String) -> Result<bool, HostError> {
    run_blocking(move || Ok(V5RuntimeJobManager::global().cancel(&job_id))).await
}

fn watch_runtime_job(app: AppHandle, job_id: String) {
    std::thread::spawn(move || {
        let manager = V5RuntimeJobManager::global();
        let mut last = String::new();
        loop {
            let Some(job) = manager.get(&job_id) else {
                break;
            };
            let signature = format!(
                "{:?}|{}|{}|{}|{}",
                job.state,
                job.phase,
                job.percent.unwrap_or(0),
                job.message,
                job.logs.len()
            );
            if signature != last {
                let _ = app.emit("runtime.bootstrap.progress", &job);
                last = signature;
            }
            if job.state.is_terminal() {
                let _ = app.emit("runtime.bootstrap.done", &job);
                break;
            }
            std::thread::sleep(Duration::from_millis(120));
        }
    });
}

#[tauri::command]
pub async fn host_v5_scope_analyze(
    id: String,
    scope_id: String,
) -> Result<V5SemanticSummary, HostError> {
    run_blocking(move || V5WorkspaceService::from_env().analyze_scope(&id, &scope_id)).await
}

#[tauri::command]
pub async fn host_v5_scope_semantic(
    id: String,
    scope_id: String,
) -> Result<Option<V5SemanticSummary>, HostError> {
    run_blocking(move || V5WorkspaceService::from_env().get_semantic(&id, &scope_id)).await
}

#[tauri::command]
pub async fn host_v5_scope_analysis(
    id: String,
    scope_id: String,
) -> Result<Option<Value>, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().get_semantic_analysis(&id, &scope_id)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_file_read(
    id: String,
    scope_id: String,
    path: String,
) -> Result<V5SourceFile, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().read_file(&id, &scope_id, &path)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_file_write(
    id: String,
    scope_id: String,
    path: String,
    text: String,
    expected_version: Option<String>,
) -> Result<V5SourceFile, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().write_file(
            &id,
            &scope_id,
            &path,
            &text,
            expected_version.as_deref(),
        )
    })
    .await
}

#[tauri::command]
pub async fn host_v5_file_undo(
    id: String,
    scope_id: String,
    path: String,
) -> Result<V5SourceFile, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().undo_file(&id, &scope_id, &path)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_file_snapshots(
    id: String,
    scope_id: String,
    path: String,
) -> Result<Vec<V5SnapshotEntry>, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().list_file_snapshots(&id, &scope_id, &path)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_file_restore_snapshot(
    id: String,
    scope_id: String,
    path: String,
    snapshot_id: String,
) -> Result<V5SourceFile, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().restore_file_snapshot(
            &id,
            &scope_id,
            &path,
            &snapshot_id,
        )
    })
    .await
}

#[tauri::command]
pub async fn host_v5_file_validate(
    id: String,
    scope_id: String,
    path: String,
    text: Option<String>,
) -> Result<V5FileValidation, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().validate_file(
            &id,
            &scope_id,
            &path,
            text.as_deref(),
        )
    })
    .await
}

#[tauri::command]
pub async fn host_v5_file_validate_text(
    id: String,
    scope_id: String,
    path: String,
    text: String,
) -> Result<V5FileValidation, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().validate_text(&id, &scope_id, &path, &text)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_file_apply(
    id: String,
    scope_id: String,
    changes: Vec<V5FileChange>,
    options: Option<V5ApplyOptions>,
) -> Result<V5ApplyOutcome, HostError> {
    let options = options.unwrap_or_default();
    run_blocking(move || {
        V5WorkspaceService::from_env().apply_changes(&id, &scope_id, &changes, &options)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_draft_save(
    id: String,
    scope_id: String,
    path: String,
    text: String,
    base_version: Option<String>,
) -> Result<V5DraftRecord, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().save_draft(
            &id,
            &scope_id,
            &path,
            &text,
            base_version.as_deref(),
        )
    })
    .await
}

#[tauri::command]
pub async fn host_v5_draft_get(
    id: String,
    scope_id: String,
    path: String,
) -> Result<Option<V5DraftRecord>, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().get_draft(&id, &scope_id, &path)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_draft_clear(
    id: String,
    scope_id: String,
    path: String,
) -> Result<bool, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().clear_draft(&id, &scope_id, &path)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_git_status(
    id: String,
    scope_id: Option<String>,
) -> Result<Value, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().git_status(&id, scope_id.as_deref())
    })
    .await
}

#[tauri::command]
pub async fn host_v5_git_diff(
    id: String,
    scope_id: String,
    path: String,
) -> Result<Value, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().git_diff(&id, &scope_id, &path)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_case_templates(
    id: String,
    scope_id: String,
) -> Result<Vec<V5CaseTemplate>, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().case_templates(&id, &scope_id)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_case_create(
    id: String,
    scope_id: String,
    template_id: String,
    fields: BTreeMap<String, String>,
) -> Result<V5CaseCreateOutcome, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().create_case(
            &id,
            &scope_id,
            &template_id,
            &fields,
        )
    })
    .await
}

#[tauri::command]
pub async fn host_v5_data_templates(
    id: String,
    scope_id: String,
) -> Result<Vec<V5DataTemplate>, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().data_templates(&id, &scope_id)
    })
    .await
}

#[tauri::command]
pub async fn host_v5_data_create(
    id: String,
    scope_id: String,
    template_id: String,
    fields: BTreeMap<String, String>,
) -> Result<V5DataCreateOutcome, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().create_data_group(
            &id,
            &scope_id,
            &template_id,
            &fields,
        )
    })
    .await
}

#[tauri::command]
pub async fn host_v5_builtin_capabilities(
    id: String,
    scope_id: String,
) -> Result<V5BuiltinCapabilities, HostError> {
    run_blocking(move || {
        V5WorkspaceService::from_env().builtin_capabilities(&id, &scope_id)
    })
    .await
}
