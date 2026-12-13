# 项目路径配置设计

> **已被取代（2026-12）**：本文描述的是「localStorage 项目配置 + Rust 路径自动扫描」模型。
> 当前实现改为「项目内 `autotest.project.yaml` 声明根 + 引擎注册表解析」，`path_inspect.rs`
> 已删除；请以 [`sidecar-protocol.md`](sidecar-protocol.md)、[`engine-plugin-solution.md`](engine-plugin-solution.md)
> 与 [`repository-layout.md`](repository-layout.md) 为准。本文仅保留作历史背景。
>
> 实现位置：`desktop/src/features/projects/`
> 自动识别：`desktop/src-tauri/src/path_inspect.rs`
> 规则单测：`desktop/tests/project-path-rules.test.ts`、`desktop/tests/project-store.test.ts`
> 存储键：`autotest.project-config.v2`（localStorage，v1 只读迁移）

## 1. 目标与范围

一个工作区可以有多个项目（例如「电商后台」「支付网关」「运营平台」）。每个项目独立维护三组路径：

| 类型 | `kind` | 用途 | 典型目录 |
|---|---|---|---|
| 代码路径 | `code` | 被测系统 / SDK / 测试框架源码 | `engine/src`、`desktop/src` |
| 测试数据路径 | `testData` | YAML / JSON / CSV / SQL 等测试数据 | `engine/test_data` |
| 测试用例路径 | `testCase` | pytest / Playwright / Jest 等用例 | `engine/tests/unit` |

每组都允许 0..N 条路径，因此同一项目可以同时登记「前端源码 + 后端源码」「回归数据 + 造数数据」「单元测试 + 端到端测试」。

**项目配置页只配置当前选中的项目**：页面不显示项目列表，也不提供新建项目；项目切换、新增都在标题栏项目下拉完成。新建项目时可以直接登记代码 / 测试数据 / 测试用例三条初始路径（可选），保存后由桌面端自动识别语言、框架与数据格式；页面内则只人工配置路径数据（名称、路径、说明、启停）。

## 2. 概念模型

```text
ProjectConfigDocument                 # 只持久化路径数据
├── schemaVersion: 2
├── activeProjectId: string | null    # 当前项目
└── projects: Project[]
    ├── id: string                    # prj_<uuid>
    ├── name: string                  # 工作区内唯一
    ├── rootPath: string              # 绝对路径 / 项目相对路径 / "."
    ├── description: string
    └── paths: ProjectPath[]          # 归属由嵌套 + projectId 双重表达
        ├── id / projectId / kind / name / path / description / enabled
        └── 时间戳

PathInspection                        # 不持久化，按 pathId 缓存在内存
├── status: ok | warning | error
├── resolvedPath / exists / isDirectory
├── fileCount / truncated
├── languages: DetectionTag[]         # Python / TypeScript / ...
├── frameworks: DetectionTag[]        # pytest / Playwright / ...
├── dataFormats: DetectionTag[]       # YAML / JSON / ...
└── warnings / message
```

- **项目 → 路径是一对多**：路径嵌在项目的 `paths` 数组里，删除项目即级联删除路径。
- **`path.kind` 只表达用途**：不再决定「必须手填哪个枚举字段」，因此 `ProjectPath` 是单一结构，而不是按字段分叉的联合。
- **`path.projectId` 是显式外键**：嵌套结构已经表达归属，冗余存一份 `projectId` 是为了让单条路径可以被独立读写 / 迁移，并在加载时做一致性校验（不一致自动修正并告警）。
- **识别结果是派生数据**：目录内容会变，把 `language` / `format` / `framework` 存进配置会得到一份无法自动失效的过期结论；因此只缓存于内存，页面打开、保存路径或手动点击时重新扫描。

## 3. 数据结构

### 3.1 文档

```ts
interface ProjectConfigDocument {
  schemaVersion: 2
  activeProjectId: string | null
  projects: Project[]
  updatedAt: string // ISO 8601
}
```

### 3.2 项目

```ts
interface Project {
  id: string          // 全局唯一，prj_<uuid>
  name: string        // 工作区内唯一（大小写不敏感），1..60
  rootPath: string    // 绝对路径、项目相对路径，或 "." 表示当前工作区
  description: string // 0..200，可换行
  createdAt: string
  updatedAt: string
  paths: ProjectPath[]
}
```

`rootPath` 为 `"."` 时，所有相对路径都以当前工作区为基准；写成 `C:/repo` 或 `/repo` 时，相对路径以该绝对目录为基准。

路径不要求都在项目根目录下：

- `path` 写绝对路径时，可以指向项目外的共享数据、另一个仓库或另一个盘符；
- `path` 写相对路径时，默认相对项目根；如果 `basePath` 非空，则相对该基准目录；
- `basePath` 只接受绝对路径，空字符串表示项目根；绝对 `path` 会忽略 `basePath`。

### 3.3 路径

```ts
interface ProjectPath {
  id: string          // 全局唯一，path_<uuid>；编辑时不变
  projectId: string   // 必须等于所属 Project.id
  kind: "code" | "testData" | "testCase"
  name: string        // 项目 + kind 内唯一（大小写不敏感），1..60
  path: string        // 已规范化，1..1024
  basePath: string    // 相对路径的基准；空 = 项目根，绝对路径 = 独立基准
  description: string // 0..200，可换行
  enabled: boolean    // 停用后保留配置，不参与自动识别
  createdAt: string
  updatedAt: string
}
```

没有 `language` / `format` / `framework` 字段。不同 `kind` 的差异只体现在识别时看哪一类标签：

| `kind` | 识别主结果 | 展示 |
|---|---|---|
| `code` | `languages` | Python / TypeScript / JavaScript / Java / Go |
| `testData` | `dataFormats` | YAML / JSON / CSV / Excel / SQL |
| `testCase` | `frameworks` | pytest / Playwright / Jest / Vitest / JUnit / Go testing |

### 3.4 识别结果（运行期）

```ts
type InspectionStatus = "ok" | "warning" | "error"

interface DetectionTag {
  id: string        // python / pytest / yaml ...
  label: string     // 展示名
  fileCount: number // 命中文件数；清单文件命中记 1
  evidence: string[] // 相对被扫描目录的证据路径，最多 4 条
}

interface PathInspection {
  status: InspectionStatus
  checkedAt: string   // 前端收到结果的时间
  resolvedPath: string
  exists: boolean
  isDirectory: boolean
  fileCount: number
  truncated: boolean
  languages: DetectionTag[]
  frameworks: DetectionTag[]
  dataFormats: DetectionTag[]
  warnings: string[]
  message: string
}
```

状态语义：

| 状态 | 含义 | 页面表现 |
|---|---|---|
| `ok` | 目录可读，且识别到当前 `kind` 对应的标签 | 绿色 Sparkles + 标签徽标；悬停看命中文件与证据 |
| `warning` | 目录可读，但没有识别到对应类型 | 黄色警告文案 + “重新检测” |
| `error` | 路径不存在、不是目录、无权限，或 IPC 不可用 | 红色错误文案；仍保留路径配置 |

`warning` / `error` **不会阻止保存**：用户可以先登记计划中的目录，等目录创建后再检测。

### 3.5 存储示例

```json
{
  "schemaVersion": 2,
  "activeProjectId": "prj_auto_test",
  "updatedAt": "2026-12-08T14:30:00.000Z",
  "projects": [
    {
      "id": "prj_auto_test",
      "name": "auto_test",
      "rootPath": ".",
      "description": "当前仓库",
      "createdAt": "2026-12-08T14:30:00.000Z",
      "updatedAt": "2026-12-08T14:30:00.000Z",
      "paths": [
        {
          "id": "path_engine_src",
          "projectId": "prj_auto_test",
          "kind": "code",
          "name": "Python 引擎源码",
          "path": "engine/src",
          "basePath": "",
          "description": "",
          "enabled": true,
          "createdAt": "2026-12-08T14:30:00.000Z",
          "updatedAt": "2026-12-08T14:30:00.000Z"
        },
        {
          "id": "path_test_data",
          "projectId": "prj_auto_test",
          "kind": "testData",
          "name": "引擎测试数据",
          "path": "engine/test_data",
          "basePath": "",
          "description": "",
          "enabled": true,
          "createdAt": "2026-12-08T14:30:00.000Z",
          "updatedAt": "2026-12-08T14:30:00.000Z"
        },
        {
          "id": "path_tests_unit",
          "projectId": "prj_auto_test",
          "kind": "testCase",
          "name": "引擎单元测试",
          "path": "engine/tests/unit",
          "basePath": "",
          "description": "",
          "enabled": true,
          "createdAt": "2026-12-08T14:30:00.000Z",
          "updatedAt": "2026-12-08T14:30:00.000Z"
        }
      ]
    }
  ]
}
```

## 4. 自动识别

### 4.1 调用链

```text
保存路径 / 打开页面 / 点击重新检测
        │
        ▼
project-store.refreshPathInspection()
        │  rootPath + path + kind
        ▼
path-inspection.ts  invoke("inspect_project_path")
        │
        ▼
path_inspect.rs  resolve_base → 校验目录 → 有界扫描
        │  languages / frameworks / dataFormats
        ▼
normalizeInspection() → inspections[pathId]（仅内存）
```

- 页面打开时自动补齐当前项目所有**启用**路径的识别结果；页面不可见时不扫盘，
  避免应用启动就遍历用户目录；
- 命令由 Tauri capability `allow-path-inspect` 单独放行，只允许扫描并返回识别结果，
  不开放任意文件读写；
- 新增 / 修改路径后，路径数组变化触发同一套自动扫描；
- 项目根路径变化会作废该项目全部识别缓存并重扫；
- 同一路径的并发请求合并；路径编辑期间旧扫描结果会被丢弃，等旧任务结束后按新路径重扫；
- 识别失败（路径不存在、无权限、浏览器预览无 IPC）会生成 `status: "error"` 结果并显示原因，不会静默失败。

### 4.2 扫描范围与上限

| 项 | 值 | 说明 |
|---|---|---|
| 最大深度 | 6 层 | 覆盖常见 `src/main/java`、`tests/e2e/cases` |
| 最大条目 | 5000 | 超过后设置 `truncated: true` 并提示 |
| 单标签证据 | 4 条 | 只保留相对路径，避免 IPC 体积膨胀 |
| 清单文件读取 | 128KB | `pyproject.toml` / `package.json` / `pom.xml` 等 |
| 跳过目录 | `node_modules`、`.venv`、`.git`、`dist`、`build`、`target`、缓存目录等 | 依赖与产物不代表项目内容；隐藏目录默认跳过 |
| 符号链接 | 不跟随目录链接 | 避免环与越界 |

### 4.3 识别规则

语言（文件扩展名 + 清单文件）：

| 标签 | 依据 |
|---|---|
| Python | `.py`；`pyproject.toml` / `setup.py` / `setup.cfg` / `requirements.txt` / `Pipfile` |
| TypeScript | `.ts` / `.tsx` / `.mts` / `.cts`；`tsconfig.json` |
| JavaScript | `.js` / `.jsx` / `.mjs` / `.cjs`；`package.json`（无 TypeScript 时） |
| Java | `.java`；`pom.xml` / `build.gradle` / `build.gradle.kts` |
| Go | `.go`；`go.mod` |

测试框架：

| 标签 | 依据 |
|---|---|
| pytest | `conftest.py` / `pytest.ini` / `tox.ini`；`pyproject.toml` 等含 `pytest`；`test_*.py` / `*_test.py` |
| Playwright | `playwright.config.*`；`package.json` 含 `@playwright/test` |
| Jest | `jest.config.*`；`package.json` 含 `"jest"` |
| Vitest | `vitest.config.*`；`package.json` 含 `"vitest"` |
| JUnit | `pom.xml` / Gradle 含 `junit`；`*Test.java` |
| Go testing | `*_test.go` |
| 测试文件 | 仅找到 `*.test.*` / `*.spec.*` 但没有任何框架标记时的兜底标签 |

数据格式：

| 标签 | 扩展名 |
|---|---|
| YAML | `.yaml` / `.yml` |
| JSON | `.json` |
| CSV | `.csv` / `.tsv` |
| Excel | `.xlsx` / `.xls` / `.xlsm` / `.xlsb` |
| SQL | `.sql` |

标签按命中文件数降序、同数按名称排序；徽标里的数字表示命中文件数（1 不显示），悬停展示证据路径。

### 4.4 自动发现路径（新克隆项目）

刚拉下来的项目通常还没有任何路径配置。桌面端提供 `discover_project_paths`：
扫描指定目录（默认项目根），按目录名与文件构成推荐代码 / 测试数据 / 测试用例路径。

| 项 | 值 |
|---|---|
| 输入 | `rootPath`（项目根）+ `scanPath`（要扫描的目录；可选，默认项目根） |
| 深度 / 条目上限 | 6 层 / 3000 个条目 |
| 代码候选 | `src` / `source` / `lib` / `app` / `cmd` / `internal` / `pkg`，或顶层源码目录兜底 |
| 测试数据候选 | `test_data` / `testdata` / `test-data` / `data` / `fixtures` / `datasets` 且含数据文件 |
| 测试用例候选 | `tests` / `test` / `spec` / `e2e` / `unit` / `integration` / `__tests__` 等，或以 `test` 开头 / 结尾、含 `_test` / `-test` 且含测试文件 / 配置 |
| 扁平仓库兜底 | 常见目录都不存在时，源码 / 测试 / 数据直接位于根目录的项目返回 `"."` 候选 |
| 去重 | 同类只保留最浅的目录（选了 `tests` 就不再推荐 `tests/unit`）；同一路径不跨类型重复（根目录 `.` 兜底除外） |
| 数量 | 代码 ≤4、数据 ≤2、用例 ≤2 |
| 路径形式 | 扫描根在项目根内 → 返回相对项目根的路径；扫描根在项目外 → 返回绝对路径 |

每条候选返回 `kind` / `name` / `path` / `reason` / `fileCount`。结果只用于界面推荐，
不会自动落库；用户在新建项目弹窗点「从该目录发现」填入空行，或在空项目页点
「扫描并添加」明确采纳后才写入配置。扫描目录可以填项目外的绝对路径，因此多个
仓库 / 共享测试数据目录也能参与推荐。

### 4.5 浏览器预览降级

`npm run dev` 不带 Tauri 壳时没有文件系统权限：

- 页面显示「自动识别需在桌面端运行」；
- 重新检测 / 自动发现按钮禁用；
- 配置的增删改查、校验、持久化仍可用。

不伪造识别结果，避免用户以为目录已被检查。

## 5. 存储结构

### 5.1 位置与格式

| 项 | 值 |
|---|---|
| 介质 | WebView `localStorage`（单用户 / 单机） |
| 键 | `autotest.project-config.v2` |
| 旧键 | `autotest.project-config.v1`（只读迁移，不删除） |
| 格式 | UTF-8 JSON，缩进 2 空格，顶层带 `schemaVersion` |
| 损坏备份 | `autotest.project-config.v2.corrupt` |
| 当前版本 | `schemaVersion: 2` |

首次打开（两个键都不存在）会写入一个示例项目 `auto_test`（根路径 `.`，5 条示例路径），保证页面不是空白；用户可以直接改名、改路径或删除。

### 5.2 v1 → v2 迁移

v1 的路径上存有 `language` / `format` / `framework`。加载 v1 文档时：
1. `sanitizeDocument` 接受 `schemaVersion: 1`，按 v2 结构重建；
2. v1 的专属字段直接丢弃，不迁移成“默认值”——它们本来就应该由目录决定；
3. 追加一条提示「本地配置已从 v1 升级：语言与数据格式不再手工配置，改由系统自动识别」；
4. 迁移后的文档写入 v2 键，v1 键保留作为回滚备份；
5. 打开项目配置页后自动扫描目录，重新得到识别结果。

`basePath` 是 v2 内新增的可选字段：旧 v2 文档缺少它时按项目根处理，不需要升级版本。

### 5.3 启动加载流程

```text
读取 v2 键；为空则读 v1 键
├── 都不存在 → 示例项目 → 写入 v2
├── JSON 解析失败 → 备份原始内容 → 示例项目 → 写入
├── schemaVersion 不识别 → 备份原始内容 → 示例项目 → 写入
└── 解析成功 → sanitizeDocument()
    ├── 逐个项目 / 路径校验
    ├── 丢弃非法项并记录 warnings（项目重名自动加序号，路径重名 / 重复路径丢弃，缺失根路径回退 "."）
    ├── 修复 projectId、activeProjectId
    └── 有迁移 / 修复时回写 v2（避免每次启动重复告警）
```

### 5.4 为什么识别结果不落库

- 目录内容变化没有可靠的通知源；持久化会得到一份看起来可信、实际过期的结论；
- 识别成本低（有界扫描，单目录通常毫秒级），每次会话重扫可接受；
- 项目配置保持“人写的路径数据”，便于将来落成 `autotest.yaml` 纳入 Git；机器派生结果不污染版本库。

## 6. 校验规则

### 6.1 项目

| 字段 | 规则 | 错误文案示例 |
|---|---|---|
| `name` | 必填；trim 后 1..60；无控制字符；工作区内大小写不敏感唯一（编辑排除自身） | 请填写项目名称 / 工作区内已存在同名项目 |
| `rootPath` | 必填；允许 `"."`；否则按路径规则校验；≤1024 | 请填写项目根路径 / 路径不能包含 .. |
| `description` | 可选；≤200；允许换行，不允许其他控制字符 | 说明不能超过 200 个字符 |
| 项目总数 | 新建时 ≤50 | 工作区内最多配置 50 个项目 |

### 6.2 路径

| 字段 | 规则 | 错误文案示例 |
|---|---|---|
| `kind` | 必须是三个枚举之一 | 未知的路径类型 |
| `name` | 必填；trim 后 1..60；无控制字符；同一项目 + 同一 kind 内大小写不敏感唯一 | 同一项目下代码路径名称重复 |
| `path` | 必填；trim + 规范化后 1..1024；见 6.3 | 路径不能为空 / 同一项目下已存在相同路径 |
| `basePath` | 可选；空表示项目根；非空必须是绝对路径且通过路径级校验 | 基准目录必须是绝对路径 |
| `description` | 可选；≤200 | 说明不能超过 200 个字符 |
| `enabled` | 缺省 `true` | — |
| 数量 | 同一项目 + 同一 kind ≤50 | 同一项目下测试用例路径最多 50 条 |

不再有「请选择代码语言 / 数据格式 / 测试框架」这类字段错误；这些维度只出现在自动识别结果里。

所有校验失败都返回 `FieldErrors = Record<string, string>`，页面把字段错误显示在对应输入框下；`_form` 表示整体错误（项目不存在、数量超限等），显示在表单顶部。校验失败**不写入**内存与存储。

### 6.3 路径规范化与路径级规则

规范化（`normalizePathValue`）：

1. 反斜杠统一为 `/`；
2. 折叠重复 `/`；
3. 去掉空段与 `.` 段（单独写 `.` 时保留为 `.`，表示项目根目录）；
4. 去掉末尾 `/`（盘符根 `C:/` 除外，保留为 `C:/`）；
5. 保留 `..` 段，交给校验明确拒绝，避免 `a/../b` 被静默折叠后“看起来在项目内”。

校验（`pathValueError`）：

| 规则 | 说明 |
|---|---|
| 非空 | trim 后为空直接报错 |
| 长度 ≤1024 | 规范化后计算 |
| 无控制字符 | `\n`、`\t` 等 |
| 无 `< > " \| ? *` | 跨平台最稳妥的文件名限制 |
| 冒号只在盘符后 | 拒绝 `C:/a:b`，允许 `C:/repo` |
| 不是文件系统根 | 拒绝 `/`、`//`、`C:/` |
| 不允许 `..` | 相对路径不能越过项目根；绝对路径也不接受 `..` |

`rootPath` 额外允许单独写 `"."`（表示当前工作区）。路径 `path` 也允许单独写 `"."`，表示项目根目录本身，用于源码 / 测试文件直接放在根目录的扁平仓库；它不会绕过 `..` 与文件系统根目录的限制。

解析顺序（`resolvePathIdentity` 与实际扫描共用同一规则）：

1. `path` 是绝对路径 → 直接使用，忽略 `basePath` 与项目根；
2. `path` 是相对路径且 `basePath` 非空 → 以 `basePath` 为基准；
3. 其余相对路径 → 以项目根为基准。

因此同一个项目可以同时包含：

```text
engine/src                     # 相对项目根
D:/shared/testdata             # 项目外绝对路径
fixtures  (basePath=D:/shared) # 相对独立基准
```

### 6.4 查重键

| 维度 | 查重范围 | 规范化 |
|---|---|---|
| 项目名 | 整个工作区 | trim + `toLowerCase()` |
| 路径名 | 同一 `project.id` + 同一 `kind` | trim + `toLowerCase()` |
| 路径值 | 同一 `project.id` + 同一 `kind` | `resolvePathIdentity()`：先解析基准，再规范化 + `toLowerCase()` |

- **同类型**下名称与路径都唯一，保证列表中两条记录可区分；
- **不同类型**允许相同路径：同一个 `engine/test_data` 目录可以同时登记为「测试数据路径」和「测试用例路径」；
- 绝对 / 相对、`/` / `\`、大小写差异都视为同一个路径；
- 不同 `basePath` 但解析到同一目录（例如 `fixtures` + `D:/shared` 与 `D:/shared/fixtures`）视为重复；
- 编辑时把自己排除，不会和自己冲突。

## 7. 身份与关联

| 标识 | 作用 | 约束 |
|---|---|---|
| `Project.id` | 项目主键 | `prj_<uuid>`；全局唯一；创建后不变 |
| `ProjectPath.id` | 路径主键 | `path_<uuid>`；全局唯一；编辑时不变 |
| `ProjectPath.projectId` | 外键 → `Project.id` | 必须等于所属项目 id；加载时自动修正 |
| `ProjectPath.kind` | 用途判别 | 决定展示哪类自动识别标签；编辑时锁定 |
| `activeProjectId` | 当前项目 | 必须指向存在的项目；失效时回退第一条 |
| `inspections[pathId]` | 识别缓存键 | 只存在于当前会话；不进入文档 |

- **区分**：同一项目下的多条路径由 `id` 稳定区分；同类型内的名称 / 路径唯一，避免出现两条“看不出区别”的记录。
- **关联**：路径嵌在 `project.paths` 中，`projectId` 再做一次显式外键；删除项目级联删除其全部路径与识别缓存。
- **隔离**：路径查重只在单个项目内进行，不同项目可以使用同名路径；项目名则在整个工作区内唯一。

## 8. 操作

| 操作 | 入口 | 行为 |
|---|---|---|
| 新建项目 | **标题栏项目下拉 →「添加项目」** | 校验后生成 `prj_<uuid>`，自动设为当前项目并进入配置页；可同时写入三条初始路径（任一非法则整体回滚） |
| 切换当前项目 | **标题栏项目下拉** | 更新 `activeProjectId`；标题栏与项目配置页同步切换到该项目 |
| 编辑项目 | 当前项目详情「编辑项目」 | 保留 id、paths、createdAt；更新 name / rootPath / description；根路径变化会作废旧识别缓存 |
| 删除项目 | 当前项目详情「删除当前项目」 | 二次确认；级联删除全部路径与识别缓存；当前项目回退到剩余第一条 |
| 新增路径 | 当前项目每个分区「新增」 | `kind` 预选；校验后生成 `path_<uuid>`；保存后自动识别 |
| 自动发现 | 新建项目弹窗「从该目录发现」；空项目页「扫描并添加」 | 可扫描项目根、子目录或项目外绝对目录；弹窗只填空行，页面经用户确认后批量写入 |
| 连续新增 | 路径弹窗「保存并继续添加」 | 成功后保留类型、清空字段并聚焦名称，不关闭弹窗 |
| 编辑路径 | 行内铅笔 | 保留 id / projectId / createdAt；类型锁定；路径值或基准目录变化会作废旧识别结果并重扫 |
| 删除路径 | 行内垃圾桶 | 二次确认；只删配置与识别缓存，不动磁盘文件 |
| 启停路径 | 行内开关 | `enabled` 取反；停用路径不参与自动识别 |
| 重新检测单条 | 行内刷新按钮 | 强制重扫该路径，成功 / 失败都有 toast |
| 全部重新检测 | 页头按钮 | 强制重扫当前项目所有启用路径，串行度 3 |

所有成功的写操作都会：更新内存文档 → 写入 localStorage → 通知订阅者（App 外壳、页面、标题栏同步刷新）。识别结果更新只通知页面，不落盘。

## 9. 页面与交互

- **标题栏项目下拉**：显示当前项目名；展开后列出全部项目（名称 + 根路径，勾选当前项）、「添加项目」、「管理项目配置」。添加项目后自动成为当前项目并进入项目配置页。
- **新建项目弹窗**：项目名称 / 根路径 / 说明 + 三条可选的初始测试路径（代码 / 数据 / 用例各一条）；支持填写扫描目录（默认项目根，可填项目外绝对路径）后「从该目录发现」自动填入候选；名称留空时尝试使用根目录名，路径名称留空时使用类型名；保存后自动识别，并直接打开当前项目配置页。
- **项目配置页只展示当前项目**：项目卡展示名称、当前项目标记、根路径、说明，以及自动识别健康度（已识别 / 待检测 / 异常）；不再有左侧项目列表。
- 项目还没有任何路径时，项目卡下方显示「扫描并添加」卡片：可扫描项目根或指定目录，推荐并写入路径；扫描目录在项目外时，候选会以绝对路径写入。
- 没有项目时显示空状态，提示从标题栏项目下拉添加或切换项目；页面不提供新建入口。
- 三类路径统计卡展示总数、启用数、已识别数与识别进度条。
- 路径工具栏提供搜索（名称 / 路径 / 基准目录 / 说明 / 识别标签）与状态筛选（全部 / 已识别 / 待检测 / 有异常 / 已停用）；筛选结果为空时显示独立空状态和「清除筛选」。
- 路径行：启停开关、名称、规范化路径、基准目录（非空时）、识别标签 / 警告 / 错误、说明、重新检测 / 编辑 / 删除。
- 新增 / 编辑路径弹窗：类型、名称、路径、基准目录（可选）、说明、启用开关；新增时支持「保存并继续添加」；顶部固定说明「语言引擎与数据格式由系统自动识别」；不再有语言 / 格式 / 框架下拉框。
- 加载时若发生自动修复，页头显示黄色提示条；写入 localStorage 失败时显示红色提示条；页脚提示配置仅保存在本机。
- 侧栏「项目配置」显示项目数，进入后管理**当前项目**的路径数据与手动重扫。

## 10. 验证

```powershell
cd desktop
npm run test:projects     # 33 条用例：25 条规则 + 8 条仓库 / 识别缓存 / 迁移 / 建项带路径 / 批量添加
npm run typecheck
npm run lint
npm run build
cd src-tauri
cargo test --lib path_inspect   # 15 条 Rust 扫描 / 发现用例
```

单测覆盖：路径规范化、大小写 / 分隔符查重、`..` 越界、根目录、非法字符、数量上限、项目查重、独立基准目录与解析后查重、`sanitizeDocument` 的修复 / 丢弃 / v1→v2 迁移 / 非法基准回退、`normalizeInspection` 的 IPC 收窄、`primaryDetectionTags` 的类别映射、`filterProjectPaths` 的状态与关键词筛选、新建项目时带初始路径的原子写入 / 回滚、批量添加路径的原子性，以及无 IPC 环境下识别失败的降级结果。

Rust 用例覆盖：Python + pytest + YAML、TypeScript + Playwright、缺失路径、文件冒充目录、依赖目录忽略、空目录警告、扫描截断、独立基准目录扫描，以及新项目路径发现（源码 / 数据 / 用例、嵌套目录去重、扁平仓库根目录、项目外扫描目录改写为绝对路径、空根目录与缺失根目录）。

## 11. 已知边界

- 识别是启发式：根据扩展名、清单文件与测试文件命名推断，不解析完整 AST / 依赖图；命名不规范的目录可能得到 `warning`，可手动重新检测。
- 开发态 `"."` 解析为仓库根；打包态回退到应用资源目录，建议安装后的项目根路径填绝对路径。
- 不读取 `.gitignore`、不跟随符号链接；`node_modules` 等固定目录直接跳过。
- 不提供路径排序、批量导入导出；数组顺序即展示顺序。
- localStorage 与浏览器 profile 绑定；换机器 / 清缓存会丢失。需要团队共享时，把同一份 JSON 结构落到 `autotest.yaml` 并纳入 Git 是下一步。
