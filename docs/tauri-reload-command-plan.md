# Tauri command 实现方案：`reload_snapshot`

> **历史方案，已被 [workspace-data-layer.md](workspace-data-layer.md) 取代。**
> 当前实现删除了 Rust `reload_snapshot`、`snapshot.rs` / `snapshot.toml` 与一次性导出脚本，
> 数据由 sidecar 的文件服务、监听与语义 provider 提供。保留本文用于追溯设计取舍。
>
> 配套文档：[case-data-reload-design.md](case-data-reload-design.md)
> 目标：为用例管理页 / 测试数据页提供「重新加载」的数据通道
> 版本：v1.0 / 2026-12-07
>
> 2026-12-08 更新：`desktop/sidecar` 已实现 JSON-RPC `snapshot.reload`，返回与
> `reload_snapshot` 相同的 `Snapshot` 形状（见 [sidecar-protocol.md](sidecar-protocol.md)）。
> 当前页面仍走 Rust 命令；后续可切到 sidecar 而不改前端类型。

---

## 1. 问题分析

### 1.1 目标场景

页面当前的数据是**编译期常量**：`case-index.ts`（367K）、`case-sources.ts`（361K）、`test-data-index.ts`、`file-sources.ts`、`git-index.ts` 由 Python 脚本生成后被打进 bundle，`createCaseIndex()` 在组件初始化时执行一次。用户改完 `engine/tests/**` 或 `engine/test_data/**` 后，只能重新生成 TS 再整页刷新（丢失筛选、选中、分栏）。

目标场景：**不重启、不重载页面、不丢失 UI 状态**地重新读取 `engine/` 现状，原子替换各页面的数据。

### 1.2 输入输出

```ts
// 入参
invoke("reload_snapshot", { since: string | null, scope: "all" | "cases" | "data" })

// 成功
{
  version: string,        // 内容 hash，不含 generatedAt
  generatedAt: string,    // ISO8601
  unchanged: boolean,     // version === since
  cases: { meta, rows, sources },
  data:  { groups, files },
  git:   { repo, files },
  runs:  { generatedAt, source, repo, runs, notes },  // Allure 聚合的运行记录
  warnings: DataIssue[]
}

// 失败（invoke reject）
{ code: "E_NO_PROVIDER" | "E_IO" | "E_PARSE" | "E_SCHEMA" | "E_TIMEOUT" | "E_BUSY",
  stage: "resolve" | "spawn" | "collect" | "parse" | "validate" | "queue",
  message: string, detail?: string }
```

### 1.3 约束（决定了方案形态）

| 约束 | 来源 | 对方案的影响 |
| --- | --- | --- |
| pytest 收集期元数据（allure 标签、`skipif`、`parametrize` 实例、`yaml_data` 绑定、定义行号）无法在 Rust 侧复现 | `export_case_index.py` 的 `_Collector` 插件依赖 pytest 内部对象 | **Rust 只做进程编排，不做解析** |
| 源码与行号必须同批 | `case-sources.ts` 的既有约束 | 一次导出产出一个 JSON，禁止分两次调用拼装 |
| 刷新不能写 `desktop/src/**/data/*.ts` | 写 TS 会触发 Vite HMR 整页重载，UI 状态全丢，与需求相悖 | 命令**只读** `engine/`，结果走 IPC 返回，不落盘到源码树 |
| 打包态没有 Python 运行时 | `.venv` 是开发机产物；`binaries/README.md` 已约定 PyInstaller sidecar | 本期只覆盖 dev / 源码态，打包态明确返回 `E_NO_PROVIDER` |
| 全量 payload ≈ 745KB | 上面四个文件的实际体积 | 用 `since` + 服务端缓存短路，避免每次重传 |
| 单次扫描 0.5–2s，超时上限 8s | 设计文档 §3 | `tokio::time::timeout` + `kill_on_drop` |
| 用户可能连点 | 设计文档 §1.2 | `try_lock` → `E_BUSY`，不排队 |

### 1.4 明确不做

- 不常驻 sidecar 进程：一次性子进程，退出即释放，避免生命周期/僵尸进程管理；后续要做文件监听时再升级。
- 不用 `tauri-plugin-shell` / `tauri-plugin-fs`：会打开「任意命令执行 / 任意文件读写」的能力面，比一个用途单一的命令危险得多。
- 不在刷新时执行用例（`--run`）：8s 内跑不完，且会污染工作区。`lastRun` 只从已有 junit 合并。

---

## 2. 整体实现思路

### 2.1 模块划分

```
┌──────────────────────── 前端 (React) ────────────────────────┐
│ features/snapshot/provider.ts   invoke 封装 + 错误归一化      │
│ features/snapshot/use-snapshot.ts  状态机 / 自动刷新 / 重试   │
│ case-management-page.tsx · catalog-page.tsx  消费 snapshot    │
└───────────────────────────────┬──────────────────────────────┘
                                │ IPC (invoke)
┌───────────────────────────────▼──────────────────────────────┐
│ src-tauri/src/snapshot.rs                                     │
│  ├ engine_root()   路径解析（env → dev 源码树 → resource）    │
│  ├ python_bin()    解释器解析（env → .venv → PATH）           │
│  ├ run_export()    spawn + 8s 超时 + 结构化错误               │
│  ├ validate()      version / cases.rows / data.groups 存在性  │
│  └ SnapshotState   进程内缓存（version + payload），串行化     │
└───────────────────────────────┬──────────────────────────────┘
                                │ 子进程（临时 JSON 文件）
┌───────────────────────────────▼──────────────────────────────┐
│ engine/scripts/export_snapshot.py                             │
│  ├ build_cases()   复用 export_case_index._collect / _row_of  │
│  ├ build_sources() 复用 _write_sources 的文本读取             │
│  ├ build_data()    新增：YAML 解析 + yaml_data 绑定扫描       │
│  ├ build_git()     复用 export_git_status 的索引构建          │
│  ├ build_runs()    复用 export_run_index 的 Allure 聚合       │
│  └ version = sha256(canonical(cases.rows + data.files + git + runs)) │
└──────────────────────────────────────────────────────────────┘
```

关键取舍：**schema 的唯一真相仍在 Python 与 TS 两侧**。Rust 用 `serde_json::Value` 透传，不定义完整结构体——否则每加一个字段要改三处，且 Rust 结构体与 TS 类型漂移时编译期发现不了。

### 2.2 调用流程

1. 前端 `reloadSnapshot(since)` → 非 Tauri 环境（纯 Vite 预览）直接返回 `E_NO_PROVIDER`，不发 IPC。
2. `reload_snapshot` 拿 `state.cache.try_lock()`；拿不到 → `E_BUSY`（前端按钮已 disabled，这是双保险）。
3. 命中缓存且 `cached.version == since` → 立即返回 `{ ...cached.payload, unchanged: true }`，**不启进程**。
4. 解析 `engine_root` 与 `python`；找不到脚本 → `E_NO_PROVIDER`。
5. `spawn export_snapshot.py --json-out <tmp> --scope all`，`current_dir = engine_root`，Windows 下加 `CREATE_NO_WINDOW`。
6. 8s 超时：超时 → 子进程被 `kill_on_drop` 杀掉 → `E_TIMEOUT`。
7. 读临时文件 → `serde_json::from_str`；失败 → `E_PARSE`；结构校验失败 → `E_SCHEMA`；删除临时文件（`finally` 语义，用 guard 保证）。
8. 比对 `version` 与 `since`，写缓存，返回。

### 2.3 为什么用临时文件而不是 stdout

`pytest.main()` 即使被 `contextlib.redirect_stdout` 包住，仍会有第三方插件（allure、warnings）直接写 fd 1/2，混进 JSON 会解析失败。临时文件 + 结构化错误文件是唯一稳定的通道；文件名带 pid 防并发冲突。

---

## 3. 关键代码实现

### 3.1 `desktop/src-tauri/src/snapshot.rs`（新增）

```rust
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::time::Duration;

use serde::Serialize;
use serde_json::Value;
use tauri::{AppHandle, Manager, State};
use tokio::process::Command;

const RELOAD_TIMEOUT: Duration = Duration::from_secs(8);
const SCRIPT_REL: &str = "scripts/export_snapshot.py";

#[derive(Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ReloadError {
    pub code: String,
    pub stage: String,
    pub message: String,
    pub detail: Option<String>,
}

impl ReloadError {
    fn new(code: &str, stage: &str, message: impl Into<String>, detail: Option<String>) -> Self {
        Self { code: code.into(), stage: stage.into(), message: message.into(), detail }
    }
}

#[derive(Default)]
pub struct SnapshotState {
    cache: tokio::sync::Mutex<Option<Cached>>,
}

struct Cached {
    version: String,
    payload: Value,
}

#[tauri::command]
pub async fn reload_snapshot(
    app: AppHandle,
    state: State<'_, SnapshotState>,
    since: Option<String>,
    scope: Option<String>,
) -> Result<Value, ReloadError> {
    // 串行化：刷新中再次调用直接拒绝，不排队（排队会在 8s 后白跑一次全量扫描）。
    let mut guard = state
        .cache
        .try_lock()
        .map_err(|_| ReloadError::new("E_BUSY", "queue", "已有刷新在进行中", None))?;

    // 短路：版本没变就不启进程。前端重复点击、自动刷新都靠这条兜住。
    if let (Some(cached), Some(since)) = (guard.as_ref(), since.as_deref()) {
        if cached.version == since {
            let mut payload = cached.payload.clone();
            payload["unchanged"] = Value::Bool(true);
            return Ok(payload);
        }
    }

    let root = engine_root(&app)?;
    let script = root.join(SCRIPT_REL);
    if !script.is_file() {
        return Err(ReloadError::new(
            "E_NO_PROVIDER",
            "resolve",
            "当前构建没有快照导出脚本，无法重新加载",
            Some(script.display().to_string()),
        ));
    }
    let python = python_bin(&root);

    let out = std::env::temp_dir().join(format!(
        "autotest-snapshot-{}-{}.json",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0)
    ));
    let _cleanup = TempFileGuard(out.clone());

    run_export(&python, &script, &root, &out, scope.as_deref().unwrap_or("all")).await?;

    let raw = std::fs::read_to_string(&out)
        .map_err(|e| ReloadError::new("E_IO", "parse", "读取导出结果失败", Some(e.to_string())))?;
    let mut payload: Value = serde_json::from_str(&raw)
        .map_err(|e| ReloadError::new("E_PARSE", "parse", "导出结果不是合法 JSON", Some(e.to_string())))?;

    // Python 侧失败时也会写结构化错误，优先透传，保留真实阶段。
    if let Some(err) = payload.get("error") {
        return Err(ReloadError::new(
            err.get("code").and_then(Value::as_str).unwrap_or("E_IO"),
            err.get("stage").and_then(Value::as_str).unwrap_or("collect"),
            err.get("message").and_then(Value::as_str).unwrap_or("导出失败"),
            err.get("detail").and_then(Value::as_str).map(str::to_owned),
        ));
    }

    validate(&payload)?;

    let version = payload
        .get("version")
        .and_then(Value::as_str)
        .ok_or_else(|| ReloadError::new("E_SCHEMA", "validate", "缺少 version", None))?
        .to_owned();
    let unchanged = since.as_deref() == Some(version.as_str());
    payload["unchanged"] = Value::Bool(unchanged);

    *guard = Some(Cached { version, payload: payload.clone() });
    Ok(payload)
}

struct TempFileGuard(PathBuf);

impl Drop for TempFileGuard {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
    }
}

async fn run_export(
    python: &Path,
    script: &Path,
    root: &Path,
    out: &Path,
    scope: &str,
) -> Result<(), ReloadError> {
    let mut cmd = Command::new(python);
    cmd.arg(script)
        .arg("--json-out")
        .arg(out)
        .arg("--scope")
        .arg(scope)
        .current_dir(root)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .kill_on_drop(true);

    // 打包态不能弹黑框。
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }

    let child = cmd.spawn().map_err(|e| {
        ReloadError::new(
            "E_IO",
            "spawn",
            "无法启动 Python（检查 engine/.venv 或 AUTOTEST_PYTHON）",
            Some(format!("{python:?}: {e}")),
        )
    })?;

    match tokio::time::timeout(RELOAD_TIMEOUT, child.wait_with_output()).await {
        Err(_) => Err(ReloadError::new(
            "E_TIMEOUT",
            "collect",
            "扫描超时（> 8s）",
            Some("可缩小 engine/tests 范围或检查是否有用例在收集期阻塞".into()),
        )),
        Ok(Err(e)) => Err(ReloadError::new("E_IO", "collect", "导出进程异常退出", Some(e.to_string()))),
        Ok(Ok(output)) => {
            if output.status.success() {
                return Ok(());
            }
            // 非 0 退出：错误详情由 Python 写进 out 文件，这里只兜底。
            let stderr = String::from_utf8_lossy(&output.stderr);
            Err(ReloadError::new(
                "E_IO",
                "collect",
                format!("导出失败（exit {}）", output.status.code().unwrap_or(-1)),
                Some(stderr.chars().take(2000).collect()),
            ))
        }
    }
}

fn validate(payload: &Value) -> Result<(), ReloadError> {
    let check = |ok: bool, field: &str| -> Result<(), ReloadError> {
        if ok {
            Ok(())
        } else {
            Err(ReloadError::new("E_SCHEMA", "validate", "索引结构不兼容", Some(format!("缺少或类型不符：{field}"))))
        }
    };
    check(payload.get("version").map(Value::is_string).unwrap_or(false), "version")?;
    check(payload.pointer("/cases/rows").map(Value::is_array).unwrap_or(false), "cases.rows")?;
    check(payload.pointer("/cases/meta").map(Value::is_object).unwrap_or(false), "cases.meta")?;
    check(payload.pointer("/data/groups").map(Value::is_array).unwrap_or(false), "data.groups")?;
    check(payload.pointer("/git/files").map(Value::is_object).unwrap_or(false), "git.files")?;
    check(payload.pointer("/runs/runs").map(Value::is_array).unwrap_or(false), "runs.runs")?;
    Ok(())
}

fn engine_root(app: &AppHandle) -> Result<PathBuf, ReloadError> {
    let usable = |p: &Path| p.join(SCRIPT_REL).is_file();

    if let Ok(raw) = std::env::var("AUTOTEST_ENGINE_ROOT") {
        let path = PathBuf::from(raw);
        if usable(&path) {
            return Ok(path);
        }
    }

    // dev：CARGO_MANIFEST_DIR = desktop/src-tauri → 上两级 = 仓库根。
    #[cfg(debug_assertions)]
    {
        let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        if let Some(repo) = manifest.parent().and_then(Path::parent) {
            let path = repo.join("engine");
            if usable(&path) {
                return Ok(path);
            }
        }
    }

    if let Ok(resources) = app.path().resource_dir() {
        let path = resources.join("engine");
        if usable(&path) {
            return Ok(path);
        }
    }

    Err(ReloadError::new(
        "E_NO_PROVIDER",
        "resolve",
        "找不到 engine 目录（可用 AUTOTEST_ENGINE_ROOT 指定）",
        Some(format!("cwd={:?}", std::env::current_dir().ok())),
    ))
}

fn python_bin(root: &Path) -> PathBuf {
    if let Ok(raw) = std::env::var("AUTOTEST_PYTHON") {
        let path = PathBuf::from(raw);
        if path.is_file() {
            return path;
        }
    }
    let venv = if cfg!(windows) {
        root.join(".venv/Scripts/python.exe")
    } else {
        root.join(".venv/bin/python")
    };
    if venv.is_file() {
        return venv;
    }
    PathBuf::from(if cfg!(windows) { "python" } else { "python3" })
}
```

### 3.2 `desktop/src-tauri/src/lib.rs`（注册）

```rust
mod snapshot;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_decoration::init())
        .manage(snapshot::SnapshotState::default())
        .invoke_handler(tauri::generate_handler![
            activate_window_chrome,
            snapshot::reload_snapshot
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
```

### 3.3 `desktop/src/features/snapshot/provider.ts`（前端入口）

```ts
import { invoke, isTauri } from "@tauri-apps/api/core"

export interface ReloadFailure {
  code: "E_NO_PROVIDER" | "E_IO" | "E_PARSE" | "E_SCHEMA" | "E_TIMEOUT" | "E_BUSY"
  stage: string
  message: string
  detail?: string | null
}

export class SnapshotError extends Error {
  constructor(readonly failure: ReloadFailure) {
    super(failure.message)
    this.name = "SnapshotError"
  }
}

export async function reloadSnapshot(since?: string | null): Promise<Snapshot> {
  if (!isTauri()) {
    // 纯浏览器预览 / 打包态无通道：明确失败，不假装成功。
    throw new SnapshotError({
      code: "E_NO_PROVIDER",
      stage: "resolve",
      message: "当前为内置快照，无法重新加载",
      detail: "需重新生成索引后重启应用",
    })
  }
  try {
    return await invoke<Snapshot>("reload_snapshot", { since: since ?? null, scope: "all" })
  } catch (raw) {
    throw new SnapshotError(normalize(raw))
  }
}

function normalize(raw: unknown): ReloadFailure {
  if (raw && typeof raw === "object" && "code" in raw) return raw as ReloadFailure
  return { code: "E_IO", stage: "invoke", message: String(raw), detail: null }
}
```

### 3.4 `engine/scripts/export_snapshot.py`（新增，核心骨架）

```python
#!/usr/bin/env python3
"""导出整包快照（cases + sources + data + git）到单个 JSON。

给 Tauri `reload_snapshot` 命令用：只读 engine/，不写 desktop/src 下的生成文件。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import export_case_index as cases_mod
import export_git_status as git_mod
import export_test_data as data_mod


def build_cases(prev: dict | None) -> dict:
    items, pytest_version = cases_mod.collect_items()
    rows = [cases_mod.row_of(item) for item in items]
    sources = cases_mod.read_sources(rows)
    meta = cases_mod.build_meta(rows, pytest_version, has_run=False)

    # 刷新不跑用例：用已有 junit 合并 lastRun；没有就沿用上一份，避免把结果刷成 null。
    junit = cases_mod.latest_junit()
    if junit is not None:
        cases_mod.merge_junit(rows, junit)
        meta["hasRun"] = True
    elif prev:
        cases_mod.carry_last_run(rows, prev["cases"]["rows"])

    return {"meta": meta, "rows": rows, "sources": sources}


def build_data() -> dict:
    groups = data_mod.scan_groups(cases_mod.ENGINE_ROOT / "test_data/test_cases")
    files = {g["file"]: data_mod.read_text(g["path"]) for g in groups}
    return {"groups": groups, "files": files}


def build_git() -> dict:
    index = git_mod.build_index()
    return {"repo": index["repo"], "files": index["files"]}


def content_version(payload: dict) -> str:
    """内容 hash：排除 generatedAt，纯时间变化不算新版本。"""
    basis = {
        "cases": payload["cases"]["rows"],
        "data": payload["data"],
        "git": payload["git"]["files"],
    }
    blob = json.dumps(basis, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json-out", type=Path, required=True)
    parser.add_argument("--scope", default="all", choices=["all", "cases", "data"])
    args = parser.parse_args()

    prev = None
    if args.json_out.is_file():
        try:
            prev = json.loads(args.json_out.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            prev = None

    try:
        payload = {"generatedAt": cases_mod.now_iso(), "warnings": []}
        payload["cases"] = build_cases(prev)
        payload["data"] = build_data()
        payload["git"] = build_git()
        payload["version"] = content_version(payload)
    except Exception as exc:  # noqa: BLE001
        code, stage = data_mod.classify(exc)
        args.json_out.write_text(
            json.dumps({"error": {"code": code, "stage": stage,
                                  "message": str(exc), "detail": repr(exc)}},
                       ensure_ascii=False),
            encoding="utf-8",
        )
        return 1

    args.json_out.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print(f"cases={len(payload['cases']['rows'])} groups={len(payload['data']['groups'])} "
          f"version={payload['version']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

配套重构（必须做，否则上面调不到）：

| 现有实现 | 改法 |
| --- | --- |
| `export_case_index.main()` 里 `_collect` + `_row_of` + `_write_sources` 混在一起 | 抽出 `collect_items()` / `row_of()` / `read_sources()` / `build_meta()` / `merge_junit()` / `latest_junit()` / `carry_last_run()` 七个纯函数，`main()` 与 `export_snapshot` 共用 |
| `export_git_status` 只有 `main()` 直接拼 TS | 抽出 `build_index()` 返回 dict |
| 测试数据索引无生成器（`test-data-index.ts` 是手写快照） | 新增 `export_test_data.py`：`scan_groups()` 解析 YAML（`yaml.safe_load`，多文档用 `safe_load_all`）、扫描 `@pytest.mark.yaml_data("file#group")` 建立 binding、`classify()` 把异常映射成 `E_PARSE`/`E_SCHEMA` |

> `export_test_data.py` 输出的是 **RawGroup 形状**（`file/group/position/form/desc/rows/bindings/sources`），`issues` 仍由 TS 的 `analyzeGroup()` 计算——派生逻辑不搬家，避免两套校验规则。

---

## 4. 配置与依赖

### 4.1 `Cargo.toml`

```toml
[dependencies]
tauri = { version = "=2.12.5", features = [] }
serde = { version = "1", features = ["derive"] }
serde_json = "1"
tauri-plugin-decoration = "=3.0.5"
tokio = { version = "1", features = ["process", "time", "sync"] }
```

只加 `tokio`：`process`（spawn / wait_with_output）、`time`（timeout）、`sync`（Mutex）。不引入 `sha2`（hash 在 Python 算）、不引入 `which`（解释器解析手写）、不引入 `tempfile`（`std::env::temp_dir` + pid 足够）。

### 4.2 `tauri.conf.json`

**无需改动**。三点说明：

- `security.csp` 已含 `connect-src ipc: http://ipc.localhost`，自定义命令走 IPC，不需要新增白名单；
- 不使用 `assetProtocol`，因此不用配 `assetProtocol.scope`；
- `build.devUrl` / `frontendDist` 不变，命令与前端产物无关。

未来打包态启用 sidecar 时再加：

```json
"bundle": {
  "externalBin": ["binaries/autotest-core"]
}
```

### 4.3 权限（capabilities）

`src-tauri/permissions/snapshot.toml`（新增）：

```toml
[[permission]]
identifier = "allow-snapshot"
description = "只允许重新加载本地只读快照；不开放任意文件读写与进程执行。"
commands.allow = ["reload_snapshot"]
```

`src-tauri/capabilities/default.json` 的 `permissions` 追加 `"allow-snapshot"`：

```json
"permissions": [
  "core:default",
  "decoration:default",
  "core:window:allow-start-dragging",
  "core:window:allow-internal-toggle-maximize",
  "allow-window-chrome",
  "allow-snapshot"
]
```

沿用 `window-chrome.toml` 的既有约定（应用命令也走 permission 文件，而不是裸 `invoke_handler`）。好处是权限面可审计：删掉 `allow-snapshot` 后前端调用立刻被拒。

### 4.4 环境变量

| 变量 | 用途 | 默认 |
| --- | --- | --- |
| `AUTOTEST_ENGINE_ROOT` | 指定 engine 目录（CI / 多仓库） | dev 源码树推断 |
| `AUTOTEST_PYTHON` | 指定解释器（venv 不在默认位置时） | `engine/.venv/Scripts/python.exe` → `python3`/`python` |
| `AUTOTEST_ENV` | 快照 meta 的 `env` 字段 | `beta` |

---

## 5. 边界情况

| 场景 | 预期行为 | 落点 |
| --- | --- | --- |
| 连点刷新 / 自动刷新与手动刷新撞车 | 第二次 `try_lock` 失败 → `E_BUSY`，前端静默忽略（不弹错误条） | `snapshot.rs` |
| 版本未变 | 命中缓存短路，不启进程，返回 `unchanged: true`，前端提示「已是最新」 | 同上 |
| `pytest` 收集到 0 条（`exit 5`） | **视为失败** `E_PARSE`「未收集到用例」——把列表刷成空比报错更糟 | `export_snapshot.py` |
| 某个 YAML 语法错误 | 该文件跳过 + `warnings` 追加一条，其余数据正常返回；**只有被用例引用的 group 缺失才升级为 `E_PARSE`** | `export_test_data.py` |
| `engine/test_data/test_cases` 里的副本文件（`api_user_cases - 副本 (2).yaml`） | 按文件名规则跳过 `*副本*` / `~$*`，否则 group 重复导致绑定歧义 | 同上 |
| 文件名含空格 / 中文 / 括号 | 全程 `OsStr` 传参，不拼 shell 字符串；Python 侧用 `Path` 而非 `glob` 字符串 | `snapshot.rs` |
| YAML 带 UTF-8 BOM | 读取后 `lstrip("\ufeff")`，否则 `safe_load` 抛 ScannerError | `export_test_data.py` |
| Windows 长路径（> 260） | 子进程 `current_dir` 用短路径；必要时加 `\\?\` 前缀 | `snapshot.rs` |
| 8s 超时 | 子进程被 `kill_on_drop` 杀掉，临时文件由 `TempFileGuard` 清理 | `snapshot.rs` |
| 无 `.venv` / Python 不在 PATH | `E_IO` + 「检查 engine/.venv 或 AUTOTEST_PYTHON」 | `run_export` |
| 打包态（无脚本） | `E_NO_PROVIDER` + 「需重新生成索引后重启应用」，按钮不假装成功 | `engine_root` |
| 窗口关闭时刷新进行中 | Tauri 关闭 runtime，`kill_on_drop` 杀掉子进程，不留僵尸 | tokio |
| 大 payload（745KB） | 一次 IPC 传输约 100–300ms；`since` 短路后重复刷新为 0 传输 | 设计层面 |
| 刷新期间 `engine/` 被并发修改 | 允许；下次刷新版本号变化。不做文件锁（只读扫描，读到中间态最多一条 warning） | — |
| 刷新后 `desktop/src/**/data/*.ts` 与运行时不一致 | 正常现象：TS 是构建产物，运行时以 JSON 为准；不要在刷新里回写 TS | 设计约束 |

---

## 6. 验证步骤

### 6.1 编译与静态检查

```bash
cd desktop && npm run typecheck && npm run lint
cd desktop/src-tauri && cargo check
```

`cargo check` 需通过 `#[tauri::command]` 宏展开与 `State` 生命周期检查；若报 `state` 未注册，检查 `manage()` 是否在 `invoke_handler` 之前。

### 6.2 脚本层单测（不启桌面端）

```bash
cd engine
.venv/Scripts/python scripts/export_snapshot.py --json-out ../.tmp/snap.json
```

断言：`version` 为 16 位 hex；`cases.rows` 长度与 `case-index.ts` 的 `CASE_ROWS` 一致；`data.groups` 为 9 组；`git.files` 覆盖所有用例文件。再跑一次，`version` 应完全相同（内容未变）。

### 6.3 端到端

1. `npm run tauri:dev` 启动，点「刷新」：按钮进入 busy，≤8s 返回，chip 时间更新，`unchanged: true`（首次无 since 时为 false）。
2. 在 `engine/tests/unit/test_cache_utils.py` 末尾加一个 `def test_probe(): pass` → 刷新 → 用例总数 +1，模块树 `tests/unit` 计数 +1，代码面板能滚到新行。
3. 删掉刚加的用例 → 刷新 → 总数回落；若当时正选中它，选中回退到首条并弹提示。
4. 给 `api_user_cases.yaml#create_user` 加一行参数 → 刷新 → 数据页 `create_user` 参数行 +1，用例详情「测试数据」卡片同步。
5. 制造 YAML 语法错误（漏冒号）→ 刷新 → 该文件进 `warnings`，其余数据正常，页面不白屏。
6. 把 `AUTOTEST_PYTHON` 指向不存在的路径重启 → 刷新 → `E_IO` 错误条 + 「重试」，旧数据仍可筛选/看源码。
7. 在 `export_snapshot.py` 里插 `time.sleep(20)` → 刷新 → 8s 后 `E_TIMEOUT`，`tasklist | findstr python` 确认无残留进程。
8. 快速连点 5 次 → DevTools Network/IPC 只有 1 次调用，无重复 toast。
9. 删掉 `capabilities/default.json` 里的 `allow-snapshot` 重启 → 刷新 → 调用被拒（验证权限真的生效，不是摆设）。
10. `npm run build` 后 `npm run tauri:build`，在产物里点刷新 → `E_NO_PROVIDER` + 生成命令，不崩溃。

### 6.4 验收对照

| 设计文档验收项 | 本方案的验证点 |
| --- | --- |
| 旧数据不闪白 | 6.3-1（列表容器不卸载） |
| 用例与源码同批 | 6.3-2（行号与高亮一致） |
| 数据与绑定同步 | 6.3-4 |
| 失败保留旧数据 | 6.3-6 |
| 重复点击只一次 | 6.3-8 |
| 无 provider 不假装成功 | 6.3-10 |

---

## 7. 实施顺序

1. 重构 `export_case_index.py` / `export_git_status.py` 抽出纯函数（不改输出，跑一次 `--out` 对比 git diff 应无变化）。
2. 新增 `export_test_data.py`，先用它复现当前 `test-data-index.ts` 的 9 组 / 19 行，确认无差异。
3. 新增 `export_snapshot.py`，脚本层跑通（6.2）。
4. 实现 `snapshot.rs` + 权限 + `lib.rs` 注册，`cargo check` 通过。
5. 前端 `provider.ts` / `use-snapshot.ts` 接入，各页面切换数据源。
6. 按 6.3 逐条验证。

---

## 8. 实施记录（2026-12-07）

按 §7 落地完成。与计划不一致的四处，都是实现时发现更优或受阻后的调整：

| 计划 | 实际 | 原因 |
| --- | --- | --- |
| Cargo 增加 `tokio{process,time,sync}` | **未加任何依赖** | 无法确认 Tauri runtime 是否编译了 tokio 的 process 驱动；改用 `std::process` + `tauri::async_runtime::spawn_blocking` + 轮询 `try_wait()` 做超时，行为可预测且零新增依赖 |
| 中间 JSON 落系统临时目录 | 落 `engine/.tmp/` | 本机 `%TEMP%` 对子进程不可写（Python 建探针文件失败后回退 cwd）。`engine/.tmp` 已被 `.gitignore` 忽略，pytest 的 junit 也写在这里 |
| `export_test_data.py` 复现现有索引 | 额外新增 `engine/test_data/group-meta.yaml` | `desc` 与 `sources` 是人工判断，YAML 结构里没有对应字段，无法从扫描推导。元信息放在数据目录旁边，而不是硬编码进脚本或页面 |
| 刷新按钮放 `CasePageHead` | 放工具栏 `trailing`（`CaseToolbar` 新增该 prop） | 与数据页「新增数据组」同一位置，两个页面视觉一致；`CaseSnapshotChip` / `DataSnapshotChip` 增加了 `refreshing` / `stale` 两态 |

另有两处与设计文档的差异：

- 设计文档里的 `stale` 状态未作为存储状态，而是由 `isSnapshotStale(loadedAt)` 派生——省掉一个定时器，且不会出现「状态说 stale 但时间戳已经刷新」的中间态。
- 启动时不预加载快照：页面先用编译期数据渲染，首次刷新成功后才切到运行时快照。没有 Python 环境时应用照常可看，只是刷新会明确失败。

### 验证结果

| 项 | 结果 |
| --- | --- |
| `export_case_index.py` 重构后输出 | 539 行与重构前逐字段一致（除 lastRun），`case-sources.ts` 逐字节相同 |
| `export_test_data.py` | 4 文件 / 9 组 / 19 行 / 6 条副本跳过告警，与手写快照的 position、form、sources、binding（含 markerLine 102/160/181、params/fixtures 顺序）完全一致 |
| `export_snapshot.py` | 两次运行 `version` 同为 `d58dbbcd6db7e97d`；payload 811KB；失败路径返回 `{error:{code,stage,...}}` + exit 1 |
| `cargo check` | 通过；`allow-snapshot` 已出现在 `gen/schemas/acl-manifests.json` |
| `cargo test --lib snapshot::` | 3 passed（含真实跑一次导出并校验结构） |
| `npm run check` | typecheck + lint（6 条既有告警，0 error）+ build 通过 |
