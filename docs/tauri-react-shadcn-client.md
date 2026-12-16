# Tauri + React + shadcn 客户端方案

> **历史设计稿（已不反映当前实现）**：生产客户端已由 Rust 宿主直接接管文件、项目配置、
> 工作区投影与运行，Tauri 不再启动 Python sidecar，也没有 `rpc` 命令、`sidecar.rs`
> 或 sidecar 状态流。现行架构见 [`docs/host-architecture-v3.md`](host-architecture-v3.md)。
>
> 目标：单用户、单机、无多租户的桌面客户端；其他团队安装即用。
> 技术栈：**Tauri 2 + React 19 + TypeScript + Vite + Tailwind + shadcn/ui**；
> 数据/DB/Git 能力复用现有 Python 核心，做成 **sidecar**。
> 关联：[可复用客户端设计](reusable-client-design.md)、[中小企业测试数据方案](sme-test-data-solution.md)
>
> **布局说明（2026-12）**：仓库根是 `engine/`（Python）+ `desktop/`（本客户端）两个平级项目；sidecar 复用 `../../engine/src`，不复制引擎。

---

## 0. 结论

- **Tauri 做壳，React/shadcn 做 UI，Python 做 sidecar 引擎**；
- UI 不直接碰文件系统/数据库；所有数据操作走 sidecar；
- sidecar 用 **NDJSON + JSON-RPC 2.0 over stdio**，不开端口；
- 单用户单机：无登录、无角色、无租户；密钥进 OS Keychain；
- 复用现有 Python 数据引擎（SQLAlchemy/Faker/YAML/DB 驱动），不重写；
- 打包：Tauri bundle + PyInstaller sidecar；Windows/macOS/Linux。

**为什么不是纯 Rust**：数据引擎已有大量 Python 代码（DB 方言、脱敏、YAML、测试执行），重写成本高；sidecar 保留复用性，Tauri 只负责壳与进程管理。

---

## 1. 技术栈

| 层 | 选型 |
|---|---|
| Shell | Tauri 2（Rust） |
| UI | React 19 + TypeScript + Vite |
| 样式 | Tailwind CSS + shadcn/ui（Radix） |
| 路由 | TanStack Router |
| 服务端状态 | TanStack Query |
| 表格/虚拟列表 | TanStack Table + TanStack Virtual |
| 表单 | react-hook-form + zod |
| 代码编辑 | CodeMirror 6（YAML/Python） |
| Diff | `react-diff-viewer-continued` 或 CodeMirror merge |
| 图表 | Recharts（shadcn charts） |
| 图标 | lucide-react |
| Toast | sonner |
| 主题 | next-themes（dark/light） |
| 侧车 | Python 3.11/3.12 + JSON-RPC |
| 打包 | Tauri bundler + PyInstaller |

Tauri 插件：

- `dialog`（选目录）
- `opener`（打开日志/外部链接）
- `store`（最近项目、主题、窗口状态）
- `updater`（可选，签名更新）
- `log`（应用日志）
- `single-instance`（二次启动聚焦）
- `notification`（长任务完成，可选）

> 不需要 `fs`/`shell` 插件给前端：文件与命令全部在 sidecar 内完成，减少权限面。

---

## 2. 架构

```
┌────────────────────────────────────────────────────────────┐
│ Tauri WebView                                              │
│  React + shadcn/ui                                         │
│  invoke("rpc", {method, params})                           │
└───────────────────────┬────────────────────────────────────┘
                        │ Tauri IPC
┌───────────────────────▼────────────────────────────────────┐
│ Rust Core                                                  │
│  Sidecar Manager：spawn / stdin / stdout / stderr / restart │
│  Commands：rpc / app_info / open_project_dialog / …        │
│  Events：sidecar:status / rpc:event                        │
└───────────────────────┬────────────────────────────────────┘
                        │ NDJSON JSON-RPC over stdio
┌───────────────────────▼────────────────────────────────────┐
│ Python Sidecar（autotest-core）                            │
│  project / git / catalog / masking / baseline / run / …     │
│  adapters：GitHub/GitLab、Postgres/MySQL、local/S3          │
│  keyring / SQLAlchemy / PyYAML / Faker                     │
└───────────────────────┬────────────────────────────────────┘
                        │
        Git 仓库 / 测试库 / 只读副本 / 本地/S3 存储
```

关键约束：

1. **WebView 不做文件/DB IO**：只通过 `rpc`；
2. **Sidecar 不开端口**：stdio 通信，避免本地端口/防火墙；
3. **Rust 不执行业务**：只做进程、窗口、对话框、更新；
4. **单实例**：第二次启动聚焦已有窗口；
5. **单用户**：无登录态；权限来自 OS 用户 + Git/DB 凭证。

---

## 3. IPC 协议

### 3.1 帧格式

> 实现契约（方法、错误码、返回字段）以 [sidecar-protocol.md](sidecar-protocol.md) 为准；
> 下面是设计期的示例，字段名可能已按 camelCase 调整。

一行一个 JSON（NDJSON），UTF-8，stdout 只跑协议，日志走 stderr。

请求：

```json
{"jsonrpc":"2.0","id":1,"method":"project.open","params":{"path":"E:\\qa\\demo"}}
```

响应：

```json
{"jsonrpc":"2.0","id":1,"result":{"project":"demo","schema_version":1}}
```

错误：

```json
{"jsonrpc":"2.0","id":1,"error":{"code":-32001,"message":"PROJECT_NOT_FOUND","data":{"path":"..."}}}
```

事件（进度/日志/状态）：

```json
{"jsonrpc":"2.0","method":"event","params":{"type":"run.log","run_id":"r1","line":"..."}}
```

### 3.2 方法清单（MVP）

| 分组 | 方法 |
|---|---|
| 系统 | `ping`、`shutdown`、`doctor`、`diagnose` |
| 项目 | `project.open`、`project.init`、`project.validate`、`project.recent` |
| Git | `git.status`、`git.cases`、`git.read_case`、`git.branch`、`git.commit`、`git.push`、`git.open_pr`、`git.pr_status` |
| 数据目录 | `semantic.data`、`semantic.cases`、`workspace.refresh` |
| 脱敏 | `masking.read`、`masking.write`、`masking.preview` |
| 基线 | `baseline.list`、`baseline.refresh`、`baseline.check`、`baseline.rollback`、`baseline.manifest` |
| 清理 | `cleanup.scan`、`cleanup.run` |
| 运行 | `run.start`、`run.cancel`、`run.status`、`run.ledger` |
| 密钥 | `secret.set`、`secret.has`、`secret.delete`（不返回明文） |
| 连接 | `conn.test_db`、`conn.test_git`、`conn.test_storage` |

### 3.3 事件类型

- `sidecar.status`（ready/restarting/down）
- `project.opened`
- `data.progress`（refresh/check/cleanup）
- `run.log` / `run.step` / `run.finished`
- `git.pr.updated`
- `error`

### 3.4 超时与取消

- 普通 RPC 超时 30s；长任务立即返回 `job_id`，进度走事件；
- `*.cancel` 方法或 `run.cancel` 设置取消标志；
- Sidecar 崩溃：Rust 将 pending 请求全部失败，发 `sidecar.status=down`，UI 显示“重启”。

---

## 4. 仓库结构

仓库根：

```text
auto_test/
├── engine/                 # Python 引擎
└── desktop/                # 本客户端
```

`desktop/` 内部：

```
desktop/
├── src/                         # React
│   ├── app/
│   │   ├── router.tsx
│   │   ├── providers.tsx
│   │   └── layout.tsx
│   ├── components/
│   │   ├── ui/                  # shadcn 生成
│   │   └── app/                 # 业务组件
│   ├── features/
│   │   ├── project/
│   │   ├── cases/
│   │   ├── catalog/
│   │   ├── baseline/
│   │   ├── cleanup/
│   │   ├── runs/
│   │   └── settings/
│   ├── lib/
│   │   ├── host.ts
│   │   ├── query.ts
│   │   ├── format.ts
│   │   └── zod.ts
│   └── styles/globals.css
├── src-tauri/
│   ├── src/
│   │   ├── main.rs
│   │   ├── commands.rs
│   │   ├── sidecar.rs
│   │   └── events.rs
│   ├── capabilities/default.json
│   ├── binaries/                # sidecar 产物（按 target triple）
│   ├── icons/
│   ├── Cargo.toml
│   └── tauri.conf.json
├── sidecar/
│   ├── pyproject.toml
│   ├── autotest_core/
│   │   ├── __main__.py
│   │   ├── rpc.py
│   │   ├── methods/
│   │   ├── adapters/
│   │   └── models/
│   └── build.ps1 / build.sh
├── scripts/
│   ├── build-sidecar.ps1
│   ├── build-sidecar.sh
│   └── bump-version.mjs
├── package.json
├── vite.config.ts
├── tsconfig.json
└── components.json
```

---

## 5. Tauri 配置

### 5.1 `tauri.conf.json`

```json
{
  "$schema": "https://schema.tauri.app/config/2",
  "productName": "AutoTest Data",
  "version": "0.1.0",
  "identifier": "com.example.autotest",
  "build": {
    "beforeDevCommand": "pnpm dev",
    "devUrl": "http://localhost:1420",
    "beforeBuildCommand": "pnpm build",
    "frontendDist": "../dist"
  },
  "app": {
    "windows": [
      {
        "title": "AutoTest Data",
        "width": 1280,
        "height": 820,
        "minWidth": 1024,
        "minHeight": 700,
        "resizable": true
      }
    ],
    "security": {
      "csp": "default-src 'self'; connect-src ipc: http://ipc.localhost; img-src 'self' asset: data:; style-src 'self' 'unsafe-inline'"
    }
  },
  "bundle": {
    "active": true,
    "targets": "all",
    "externalBin": ["binaries/autotest-core"],
    "icon": [
      "icons/32x32.png",
      "icons/128x128.png",
      "icons/128x128@2x.png",
      "icons/icon.icns",
      "icons/icon.ico"
    ]
  }
}
```

### 5.2 `capabilities/default.json`

```json
{
  "$schema": "../gen/schemas/desktop-schema.json",
  "identifier": "default",
  "windows": ["main"],
  "permissions": [
    "core:default",
    "dialog:allow-open",
    "opener:default",
    "store:default",
    "log:default",
    "notification:default",
    "updater:default"
  ]
}
```

> 如果不用 Tauri 的 `shell` 插件，前端没有执行任意命令的能力；sidecar 的启动由 Rust 内部完成。

### 5.3 Sidecar 二进制命名

Tauri `externalBin` 要求按 target triple 命名：

```
src-tauri/binaries/
  autotest-core-x86_64-pc-windows-msvc.exe
  autotest-core-aarch64-apple-darwin
  autotest-core-x86_64-apple-darwin
  autotest-core-x86_64-unknown-linux-gnu
```

构建脚本用 `rustc -vV` 取 host triple，PyInstaller 产物重命名后复制。

---

## 6. Rust Sidecar Manager

### 6.1 职责

- 启动/重启 sidecar；
- 写请求、读响应、按 `id` 匹配；
- 转发事件到 WebView；
- 超时/崩溃处理；
- 退出时优雅关闭；
- stderr 写日志。

### 6.2 核心结构（示意）

```rust
pub struct Sidecar {
    stdin: Mutex<ChildStdin>,
    pending: Mutex<HashMap<u64, oneshot::Sender<RpcResponse>>>,
    next_id: AtomicU64,
}

impl Sidecar {
    pub async fn call(&self, method: &str, params: Value, timeout: Duration) -> Result<Value, RpcError> {
        let id = self.next_id.fetch_add(1, Ordering::SeqCst);
        let (tx, rx) = oneshot::channel();
        self.pending.lock().await.insert(id, tx);
        let line = json!({"jsonrpc":"2.0","id":id,"method":method,"params":params}).to_string();
        self.stdin.lock().await.write_all(format!("{line}\n").as_bytes()).await?;

        let msg = tokio::time::timeout(timeout, rx)
            .await
            .map_err(|_| RpcError::Timeout)?
            .map_err(|_| RpcError::Closed)?;
        if let Some(err) = msg.get("error") {
            return Err(RpcError::Remote(err.clone()));
        }
        Ok(msg.get("result").cloned().unwrap_or(Value::Null))
    }
}
```

### 6.3 读取循环

```rust
loop {
    let line = reader.next_line().await?;
    let msg: Value = serde_json::from_str(&line)?;
    if let Some(id) = msg.get("id").and_then(|v| v.as_u64()) {
        if let Some(tx) = pending.lock().await.remove(&id) {
            let _ = tx.send(msg);
        }
    } else if msg.get("method") == Some(&json!("event")) {
        app.emit("rpc:event", msg["params"].clone())?;
    }
}
```

### 6.4 生命周期

- `setup` 时启动；
- `ping` 失败 → 重试 3 次 → `sidecar.status=down`；
- 崩溃 → 退避重启（1s/2s/5s），最多 3 次；
- 退出 → `shutdown` + 2s 后 kill；
- 开发模式：`AUTOTEST_CORE_CMD="python -m autotest_core"`，不用打包二进制。

### 6.5 Tauri 命令

```rust
#[tauri::command]
async fn rpc(state: State<'_, Sidecar>, method: String, params: Value) -> Result<Value, String> {
    state.call(&method, params, Duration::from_secs(30)).await.map_err(|e| e.to_string())
}
```

前端：

```ts
import { invoke } from "@tauri-apps/api/core";

export async function rpc<T>(method: string, params: unknown = {}): Promise<T> {
  return invoke<T>("rpc", { method, params });
}
```

---

## 7. Python Sidecar

### 7.1 入口

```python
# autotest_core/__main__.py
import json
import sys
import threading

from .rpc import dispatch

def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        if req.get("method") == "shutdown":
            break
        threading.Thread(target=handle, args=(req,), daemon=True).start()

def handle(req: dict) -> None:
    try:
        result = dispatch(req["method"], req.get("params") or {})
        out = {"jsonrpc": "2.0", "id": req["id"], "result": result}
    except Exception as exc:  # noqa: BLE001
        out = {
            "jsonrpc": "2.0",
            "id": req.get("id"),
            "error": {"code": -32000, "message": type(exc).__name__, "data": {"detail": str(exc)}},
        }
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    sys.stdout.flush()

if __name__ == "__main__":
    main()
```

> 长任务不要阻塞处理线程：`run.start` 返回 `job_id`，后台线程发 `event`。

### 7.2 依赖

```toml
[project]
name = "autotest-core"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
  "pydantic>=2",
  "pyyaml>=6",
  "sqlalchemy>=2",
  "pymysql>=1.1",
  "psycopg[binary]>=3.1",
  "faker>=20",
  "keyring>=24",
  "requests>=2.31",
  "python-dotenv>=1",
]
```

### 7.3 适配器

```
autotest_core/adapters/
  git/
    github.py
    gitlab.py
    local.py          # git CLI
  db/
    postgres.py
    mysql.py
  storage/
    local.py
    s3.py
  runner/
    local.py          # subprocess
    github_actions.py # workflow_dispatch
    gitlab_ci.py
  mask/
    rules.py
```

- Git 操作用 `git` CLI（`subprocess.run([...])`，不用 shell）；
- PR 用 GitHub/GitLab REST API；
- DB 用 SQLAlchemy；
- Runner 执行项目里的任意命令（`pytest`、`npm test` 等）。

### 7.4 密钥

- `keyring` 存 OS Keychain：`service="autotest-client"`，`username="{project}:{env}:{key}"`；
- `secret.set` 只写；`secret.has` 只返回布尔；永不返回明文；
- CI 用环境变量，不经过 UI。

### 7.5 打包

```bash
pyinstaller --onefile --clean --noconfirm \
  --name autotest-core \
  --collect-all sqlalchemy \
  --hidden-import pymysql \
  --hidden-import psycopg \
  --exclude-module tests \
  autotest_core/__main__.py
```

- 产物按 target triple 重命名；
- Windows 代码签名，macOS 签名+公证；
- 体积约 30-60MB（含 DB 驱动），可接受。

---

## 8. 前端设计

### 8.1 初始化

```bash
pnpm create tauri-app@latest desktop --template react-ts
cd desktop
pnpm add tailwindcss @tailwindcss/vite
pnpm dlx shadcn@latest init
pnpm dlx shadcn@latest add \
  button card dialog alert-dialog sheet tabs table form input textarea select \
  badge command sidebar breadcrumb alert progress scroll-area tooltip \
  dropdown-menu resizable separator skeleton switch sonner
pnpm add @tanstack/react-router @tanstack/react-query @tanstack/react-table \
  @tanstack/react-virtual react-hook-form zod @hookform/resolvers \
  @uiw/react-codemirror @codemirror/lang-yaml @codemirror/lang-python \
  lucide-react next-themes recharts date-fns
pnpm tauri add dialog opener store updater log single-instance notification
```

### 8.2 布局

```
┌──────────────┬────────────────────────────────────────────┐
│ Sidebar      │ Topbar：项目 / 环境 / 分支 / Sidecar 状态   │
│  工作台      ├────────────────────────────────────────────┤
│  用例        │ Content                                    │
│  数据        │                                            │
│  基线        │                                            │
│  运行        │                                            │
│  清理        │                                            │
│  设置        │                                            │
├──────────────┴────────────────────────────────────────────┤
│ Statusbar：DB / Git / 漂移 / 版本                          │
└───────────────────────────────────────────────────────────┘
```

- `SidebarProvider` + `Sidebar`（shadcn）；
- `Breadcrumb` + `Command`（Cmd/Ctrl+K）；
- `Toaster`（sonner）；
- 路由懒加载。

### 8.3 页面与 shadcn 组件

| 页面 | 关键组件 |
|---|---|
| 项目向导 | `Card`、`Dialog`、`Form`、`Input`、`Select`、`Progress`、`Alert` |
| 工作台 | `Card`、`Badge`、`Table`、`Chart`、`Skeleton` |
| 用例库 | `DataTable`（TanStack Table）、`Input`、`Badge`、`DropdownMenu`、`Pagination` |
| 用例编辑器 | `ResizablePanelGroup`、`Tabs`（表单/YAML）、`Form`、`Textarea`、`CodeMirror`、`Dialog`（提交 PR）、`Diff` |
| 数据目录 | `Table`/`Card`、`Sheet`、`Form`、`Tabs`、`Badge` |
| AI 助手 | `ResizablePanel`（停靠）/ `Sheet`（窄屏）、`ScrollArea`、`Textarea`、Markdown 渲染 |
| 基线/漂移 | `Tabs`、`Table`、`Alert`、`Progress`、`Dialog`（刷新）、`Diff` |
| 运行中心 | `Table`、`Sheet`、`ScrollArea`、虚拟日志、`Progress`、`Badge` |
| 清理 | `Table`、`AlertDialog`、`Checkbox`、`Progress` |
| 设置 | `Tabs`、`Form`、`Input`、`Switch`、`Select`、`Button` |
| 诊断 | `Accordion`、`Alert`、`ScrollArea`、`Button`（导出） |

> 用例管理页的高保真原型：[case-management-prototype.md](case-management-prototype.md)（[HTML](case-management-prototype.html) / [PNG](case-management-prototype.png)）。
>
> 数据目录页的高保真原型：[data-catalog-prototype.md](data-catalog-prototype.md)（[HTML](data-catalog-prototype.html) / [PNG](data-catalog-prototype.png)）。

### 8.4 状态与数据

```ts
// lib/host.ts
export async function rpc<T>(method: string, params: unknown = {}): Promise<T> {
  return invoke<T>("rpc", { method, params });
}

// features/cases/queries.ts
export const casesQuery = (project: string) => ({
  queryKey: ["cases", project],
  queryFn: () => rpc<Case[]>("git.cases", { project }),
});
```

- TanStack Query 管 sidecar 数据；
- Zustand 管 UI 状态（当前项目、面板、主题）；
- 过滤器放 URL search params，便于刷新/深链；
- 所有 mutation 成功后 `invalidateQueries`。

### 8.5 关键交互

- **提交评审**：`Dialog` 填分支名/提交信息/PR 标题 → `git.branch` → `git.commit` → `git.push` → `git.open_pr` → 展示 PR 链接；
- **刷新基线**：向导 4 步（源/子集/脱敏/执行）→ 预览脱敏样本 → `baseline.refresh` → 进度事件 → manifest 摘要；
- **清理**：`cleanup.scan` → 表格勾选 → `AlertDialog` 输入项目名确认 → `cleanup.run` → 进度；
- **运行**：选环境/数据配置 → 预检 → `run.start` → 实时日志 → 结果/账本；
- **AI 助手**：右侧停靠面板，带 page/domain/dataset/env 上下文；`ai.ask` 流式返回，回答只读（引用用例、脱敏建议、复用建议），写操作仍需人工提交 PR；
- **破坏性操作**：必须二次确认 + 输入项目名；默认 dry-run。

---

## 9. 单用户/单机约束

既然不做多用户/多租户/多团队：

- 无登录页、无 RBAC、无工作区切换；
- 一个窗口一个项目；最近项目列表；
- 密钥属于当前 OS 用户；
- 数据库/Git 权限由各自凭证决定；
- 没有服务端会话/审计中心；审计 = Git 历史 + 本地日志；
- 其他团队复用 = 各自安装、各自打开自己的仓库，不共享状态。

### 9.1 本地状态

| 数据 | 位置 | 说明 |
|---|---|---|
| 最近项目/主题/窗口 | Tauri `store` | 可删除 |
| 用例索引/运行历史/账本 | `app_data_dir/autotest.db`（SQLite） | 可重建 |
| 基线/日志/诊断 | `app_data_dir` / 项目 `.autotest/` | 可清理 |
| 密钥 | OS Keychain | 不进文件 |
| 项目配置 | 项目 `autotest.yaml` | Git 可版本化 |

不建中心数据库；SQLite 只是本地缓存，项目数据仍在 Git/文件/DB。

---

## 10. 安全

- WebView 无文件/DB 权限；所有 IO 在 sidecar；
- Tauri CSP 限制外部资源；
- Sidecar 只读 stdin、写 stdout 协议；日志走 stderr；
- 密钥 OS Keychain；UI 只显示 `has_secret`；
- DB 连接串不写日志；错误信息脱敏；
- Git token 最小 scope；PAT 存 Keychain；
- `git`/测试命令用参数数组，不拼 shell；
- SQL 全部参数化；UI 不提供任意 SQL 执行（只读校验除外）；
- 清理默认 dry-run；不可回退数据禁止删除；
- 更新包签名校验；
- 诊断包导出前脱敏。

---

## 11. 构建与分发

### 11.1 开发

```bash
# 终端 1：前端
pnpm dev

# 终端 2：Tauri（sidecar 用 python -m）
AUTOTEST_CORE_CMD="python -m autotest_core" pnpm tauri dev
```

### 11.2 构建

```bash
# 1. 构建 sidecar（当前平台）
./scripts/build-sidecar.sh

# 2. 构建 Tauri
pnpm tauri build
```

产物：

- Windows：`.msi` / `.exe`
- macOS：`.dmg` / `.app`
- Linux：`.AppImage` / `.deb`

### 11.3 CI 矩阵

| 平台 | Runner | 说明 |
|---|---|---|
| Windows | `windows-latest` | 签名 |
| macOS arm64 | `macos-14` | 签名+公证 |
| macOS x64 | `macos-13` | 可选 |
| Linux | `ubuntu-22.04` | AppImage/deb |

使用 `tauri-apps/tauri-action`；sidecar 先构建、重命名、复制到 `src-tauri/binaries/`。

### 11.4 更新

- `tauri-plugin-updater`；
- `tauri.conf.json` 开启 `bundle.createUpdaterArtifacts: true`，配置 `plugins.updater.pubkey` 和 `endpoints`；
- 更新包签名，私钥只放 CI Secrets；
- 更新源：内部静态站点/S3/GitHub Releases；
- 启动检查 + 手动“检查更新”；
- sidecar 跟应用一起更新，不单独发版；
- 保留离线安装包兜底（更新失败可手动装）。

### 11.5 版本

- `package.json`、`Cargo.toml`、`tauri.conf.json`、sidecar `__version__` 同步；
- `scripts/bump-version.mjs`；
- `ping` 返回 `app_version`/`protocol_version`，不匹配提示更新。

---

## 12. 测试

| 层 | 方式 |
|---|---|
| Python core | pytest；DB 用 Testcontainers/SQLite |
| Rust | `cargo test`；RPC 帧/超时/崩溃 |
| React | Vitest + Testing Library；mock `rpc` |
| E2E | Playwright 对 Vite dev server；mock sidecar；可选 `tauri-driver` |
| 打包 | 三平台冒烟：启动、打开项目、doctor、运行 |
| 契约 | JSON-RPC schema + Pydantic/TS 类型一致性 |
| 模板 | `init` 产物 golden test |

---

## 13. MVP 路线

| 阶段 | 周期 | 交付 |
|---|---|---|
| T0 骨架 | 1 周 | Tauri + React + shadcn；sidecar 启停；`ping`/`doctor`；打开项目 |
| T1 用例 | 1-2 周 | 用例列表/编辑器/校验；Git 分支/commit/PR |
| T2 数据 | 2 周 | catalog/masking 编辑；baseline refresh/check；cleanup |
| T3 运行/打包 | 1-2 周 | 运行/日志/账本；设置/密钥；三平台打包 |

**团队**：1 名全栈（Rust/React）+ 1 名 Python/数据；4-6 周 MVP。

---

## 14. 风险与取舍

| 风险 | 影响 | 缓解 |
|---|---|---|
| Sidecar 体积 | 安装包 50-80MB | 精简依赖、UPX（Windows）、按需驱动 |
| Git 依赖 | 用户没装 Git | `doctor` 检测；提示安装；后续可内嵌 libgit2 |
| 三平台 WebView 差异 | UI 表现不一致 | 固定 Tauri 2；三平台冒烟；避免实验 CSS |
| PyInstaller 隐藏依赖 | 运行时报缺模块 | `--collect-all`、CI 冒烟、import 测试 |
| macOS 公证/Windows 签名 | 分发受阻 | 尽早申请证书；CI 签名 |
| 更新签名 | 更新失败 | 固定密钥；离线包兜底 |
| Python 与前端协议漂移 | 运行错误 | 共享 schema + 契约测试 + `protocol_version` |
| 大日志/大表卡顿 | UI 卡 | 虚拟列表、分页、日志流式 |

**取舍**：

- 不重写 Rust 数据引擎；接受 sidecar 体积；
- 不做本地 HTTP 服务；接受 stdio 协议实现成本；
- 不做多用户/多租户；接受无中心审计；
- 不做 TDM/CDC；数据刷新仍是每周/手动。

---

## 15. 不要做

- 为 Tauri 重写全部 Python 数据逻辑；
- 前端直接连数据库/执行 shell；
- 本地起 HTTP 端口给 WebView 调（除非确需 SSE）；
- 多用户/角色/租户；
- 平台内用例审批/评论；
- 明文密钥进配置文件/localStorage；
- v1 做自动更新/桌面壳以外的花活。

---

## 16. 一页纸

- **架构**：Tauri 2 壳 + React/shadcn UI + Python sidecar（stdio JSON-RPC）。
- **安全**：WebView 无文件/DB 权限；密钥 Keychain；sidecar 不开端口。
- **UI**：Sidebar + TanStack Router/Query/Table + shadcn 组件 + CodeMirror。
- **核心流程**：打开项目 → 用例编辑/提交 PR → 数据刷新/基线/漂移 → 清理 → 运行/日志。
- **单用户**：无登录/租户/团队；最近项目；每团队各自安装。
- **打包**：PyInstaller sidecar + Tauri bundle；三平台；签名/公证。
- **MVP**：4-6 周；1 全栈 + 1 Python。
- **复用**：`init` 模板 + `autotest.yaml` + 适配器 + 内部安装包。
