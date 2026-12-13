# 代码审视报告（2026-12-11）

审视范围：本次「测试引擎插件化」重构涉及的全部代码 —— `desktop/sidecar/autotest_core`（51 个文件）、
`engine/`（适配器与清单）、`desktop/scripts/pack_engine.py`、`desktop/src`（前端）、
`desktop/src-tauri`（Rust 宿主与权限配置）。

方法：逐文件阅读 + 关键路径实测。**带「实测」标记的结论有可复现证据**（脚本见
`.tmp/review/verify*.py`，只在 `.tmp/` 下写文件）；其余为代码审查结论，标注了依据行号。

---

## 0. 结论

| 维度 | 评级 | 一句话 |
|---|---|---|
| 架构方向 | 好 | 「引擎只读包 / 项目拥有资产 / 宿主是唯一 I/O 边界」这个不变式是对的，协议与清单设计也自洽 |
| 代码质量 | 良好 | 类型齐全、无 `any` 滥用、注释解释「为什么」、错误码统一；但巨型文件（`workspace.py` 1464 行、`catalog-page.tsx` 1082 行）与三份复制粘贴的前端样板明显 |
| 安全 | **不合格（阻塞）** | 信任判定只拦住了 `run.start`：**未信任引擎照样被执行**，且信任记录可以按「字节相同的清单」复用 |
| 功能正确性 | **不合格（阻塞）** | **引擎根与项目根没有分离**：打包/注册的引擎扫不到项目，用例页与数据页为空；run 结果目录同样错位 |
| 性能 | 有严重瓶颈 | 一次保存 = sidecar 侧 O(路径×单元) 无效化（持大锁）+ 前端整页索引重建 |

**总体判断：架构与代码纪律都在平均线以上，但「信任」和「跨根」这两件事只落在文档与 UI 上，没有落在执行路径上。当前不适合发布，先修 3 个 P0。**

---

## 1. 实测证据（6 个探针）

| # | 探针 | 结果 |
|---|---|---|
| 1 | 未信任引擎 + `workspace.open()` | `trust=untrusted`、`profile=readonly`，**适配器仍被启动并执行了代码**（探针写的标记文件出现） |
| 2 | `write_text(eol="crlf")` 返回版本 vs `read_text` 版本 | `c708d7ef…` vs `92adc0cc…`，**不一致**；用返回的版本再保存一次 → `E_CONFLICT` |
| 3 | 打包引擎（`engine root != project root`）绑到独立项目 | `phase=ready`，**`data: files=0`，`cases: WORKSPACE_NOT_READY`** —— 项目里的 1 个用例文件与 1 个数据文件完全不可见 |
| 4 | 项目内放「字节相同的清单 + 适配器入口」，并新增一个未被哈希的 `scripts/__init__.py` | `trust=trusted`、`profile=full`，**未哈希文件被执行** |
| 5 | Windows 路径名归一化 | `.git./config` 实际落到 `.git/config`；`x.py:stream`（NTFS ADS）可读写 |
| 6 | `cmd /C start "" <path>` + 文件名 `a&ver` | 输出 `Microsoft Windows [Version …]` —— **`&` 被 cmd 解释，第二条命令执行了** |

---

## 2. P0（阻塞发布）

### P0-1 引擎根与项目根未分离，打包/注册引擎功能不可用（实测 #3）

**现象**：`workspace.open()` 走完 `phase=ready`，但用例/数据投影是空的。

**根因**：`engine/scripts/adapter.py:139-149` 把 `engineRoot=self.root` 和 `repoRoot=projectRoot` 一起下发，
但 `engine/scripts/semantic/worker.py:87-91` 之后**全部以 `engine_root` 为根**：

- `data.py:290` `data_root = engine_root / options["dataRoot"]`
- `cases.py:115` `contextlib.chdir(engine_root)` 后跑 pytest，`cases.py:135` `base = engine_root / raw`
- `worker.py:112` `expectedHashes` 用 `engine_root / relative` 校验
- `git.py:766-767` 扫 `engine_root / "tests"`

而宿主下发的 `paths`/`dataRoot` 是**项目相对路径**（`workspace.py:826-843`）。自包含示例（`engine/` 既是引擎又是项目）
恰好同根所以看不出来；打包引擎把 `tests/`、`test_data/` 排除了（`test_packaged_engine.py:80-84` 断言如此），
于是扫到空目录。

**同一处不一致还导致 run 结果永远为空**：`adapter.py:285-286` 以 `projectRoot` 为 cwd 追加相对路径
`--alluredir=output/allure-results`（写到项目），宿主却按 `(binding.runtime.root / results.dir)`
从**引擎包内**读取（`run.py:292` 附件回落、`run.py:347` 运行结束解析、`run.py:368` 附件收集）；
`workspace.py:810-814` 的 `_results_prefixes` 又把同一个 `results.dir` 当成**项目相对**前缀交给语义库。
三处对同一个字段有三种理解。

**建议**：明确唯一语义 —— `projectRoot` 是扫描/哈希/结果根，`engineRoot` 只作 `codeRoot`（import 路径）。
`worker` 增加 `project_root` 参数贯穿 `cases/data/junit/git`；结果目录统一落到项目可写目录
（如 `<project>/output/<format>` 或 `<project>/.autotest/results`），并同步 `run.py` 三处、`doctor()`、
`run.attachment` 回落、`docs/sidecar-protocol.md`。补「引擎与项目不同根」的 collect/run 集成测试 ——
这是当前测试覆盖为零的场景。

### P0-2 未信任引擎在信任判定之前就被启动（实测 #1）

**根因**：`workspace.py:368` 构造 `EngineHost`，`workspace.py:427` `host.warm()` 直接起线程 spawn；
`host.py:124-175` 的 `_ensure_ready_locked` 只看 `entry_hash`/`_closed`/`command`，**从不看 `binding.trust`**。
`project.py:198-206` 把未信任写成 `warnings` 就继续绑定。`profile.py` 算出的 `readonly` 只进了 UI 描述
（`runtime.py:154`、`methods/engine.py:123`），全仓没有任何一处据此拒绝调用。

同一条链上还有两个执行点：
`preflight.py:111-113` 会执行清单声明的 `runtime.tools[].probe`（任意 argv），而 `resolve_engine_binding`
（`runtime.py:269`）在**每次** `project.open` / `engine.list` 都会跑它。

**影响**：打开一个含恶意 `autotest.engine.yaml` 的目录（克隆别人的仓库）即可执行任意代码，
而 UI 上显示的是「未受信任 / 只读」。这是整个方案最重要的安全承诺，目前不成立。

**建议**：把信任收敛成一个强制闸门，放在比 `EngineHost` 更靠上的位置：

1. `EngineBinding` 增加 `executable` 概念；`EngineHost.__init__` 接收 `TrustStatus`，`not ok` 直接 `E_UNTRUSTED`，
   spawn 入口只有一处。
2. `workspace.open/refresh`、`cases.validate`、`engine.doctor/logs` 统一先过闸门；`readonly` 只允许读**已落盘**的投影。
3. probe 同样是执行：未信任时只做「文件存在性」静态检查，不 spawn。

### P0-3 信任记录可以按「字节相同的清单 + 入口文件」复用（实测 #4）

**根因**：
- `manifest.py:197-198` `manifest_hash` = 清单文件字节哈希；`manifest.py:200-230` `adapter_entry_hash`
  只哈希**一个**入口文件；`integrity.files` 是可选的（内置清单 `engine/autotest.engine.yaml` 没声明 → `None`）。
- `trust.py:129` 只按 `manifest.id` 取记录，**记录里没有引擎根路径**。
- `runtime.py:204-223` 允许项目自带 `autotest.engine.yaml` 优先于注册表。
- `app.py:64-72` 每次启动给内置引擎自动签一条信任记录。

于是：项目里放一份与内置引擎**逐字节相同**的清单 + 逐字节相同的 `scripts/adapter.py`，再加一个
`scripts/__init__.py`（`-m scripts.adapter` 会先导入父包）→ 哈希全部命中 → `trusted` + `profile=full`
→ 未哈希的代码被执行，`run.start` 也放行。

**建议**：

1. 记录里加 `root`（绝对路径，`normcase` 后比较）与 `kind`；不匹配即 untrusted。
2. 对 `codeRoot` 做**全树**哈希（排除 `.venv/**`、`output/**`、`__pycache__/**`），而不是只哈希入口；
   没有 `integrity.files` 的引擎按「全树哈希」兜底。
3. `kind: builtin/installed` 不接受「项目内自带清单」，只有 `kind: project` 可以（自包含引擎本来就是用户自己在编辑）。
4. 自动信任只用于「首次安装、没有记录」；记录存在但哈希不匹配 ⇒ 视为被篡改，要求重新确认，
   不要静默重签（这一点同时修掉 `app.py:64-72` 的盲信）。

---

## 3. P1（高）

| # | 位置 | 问题 | 建议 |
|---|---|---|---|
| 1 | `src-tauri/src/lib.rs:55-88`（实测 #6） | `open_path` 走 `cmd /C start "" <path>`：Rust 只对含空格/制表符/引号的参数加引号，`&` 原样到达 cmd，被当成命令分隔符。项目里放一个名为 `a&powershell` 的普通文件，用户点「外部打开」即起一个 shell（文件名不含空格，所以只能注入**无参**命令，但 `powershell`/`cmd` 无参就是交互式 shell）。UNC 路径还会让 `start` 去连 SMB 共享 | 不要经 cmd：用 `ShellExecuteW`（`std::process::Command::new(&path)` 也可，但会丢文件关联），或加 `rundll32 url.dll,FileProtocolHandler`；同时拒绝 `& \| < > ^ % "` 与 UNC |
| 2 | `services/files.py:283-314`（实测 #2） | `write_text` 返回的 `version` 用 `text` 计算（`files.py:310`），但落盘的是 `body = _apply_eol(text, eol)`。一旦 eol 转换改变了字节，返回值 ≠ 下次 `read_text` 的 version。前端 `case-editor.tsx:138-141` 恰好把 `content.eol` 传回来，而 `<textarea>` 的 value 会把 CRLF 归一成 LF ⇒ **CRLF 文件第一次保存成功、第二次必弹冲突** | `version` 用 `body.encode()` 计算（并与 `read_text` 的 BOM 处理对齐） |
| 3 | `services/edit.py:66-92`（`:72`） | `undo()` 把 `index.json` 里的 `backup` 字段直接拼到 `self.base`，没有 `relative_to` 校验。`.autotest/edits/` 在**项目内**、工程可控 ⇒ 写一条 `{"path":"tests/x.py","backup":"../../../Users/x/.ssh/id_rsa"}`，用户点「撤销」就能把任意文件内容搬进项目再 `fs.readText` 读出来 | 对 `session`/`backup` 做正则白名单（`<16hex>.<ts>.bak`）+ `resolve().relative_to(base)`；索引文件不可信 |
| 4 | `services/engines/run.py:344-355`、`results.py:210-233` | `parse_cases` 在 `_finish_when_done` 的 try **之外**；`_iso` 对 `NaN` 抛 `ValueError`、对 `1e300` 抛 `OverflowError`，`_junit_duration` 对 `1e999` 同样抛。异常杀死 daemon 线程 ⇒ `_active` 永不清除 ⇒ 之后所有 `run.start` 都返回 `E_RUN_BUSY`，直到重启应用。引擎是不可信代码，写坏一个结果文件就能触发 | 解析包 try 并落「解析失败」账本；`_iso/_duration/_junit_duration` 捕获 `(TypeError, ValueError, OverflowError)`；线程用 `try/finally` 保证 `_active.pop` |
| 5 | `services/git.py:43`、`:171`、`:202-216` | git 子进程用 `{**os.environ}`（唯一没走 `worker_env()` 白名单的地方）；`git status` 会执行仓库 `.git/config` 里的 `core.fsmonitor`，`git diff` 未加 `--no-textconv`，`.gitattributes` 的 `diff.*.textconv` 同样执行程序。`project.open` 自动跑 `git status` ⇒ 打开仓库即执行仓库自带命令，并把这些命令放进带 `GITHUB_TOKEN`/`AWS_*` 的环境 | 换 `worker_env()`；追加 `-c core.fsmonitor=false -c core.hooksPath= --no-textconv`；`git.status(path)` 限定在项目根内 |
| 6 | `methods/fs.py:67-99`、`methods/cases.py:62-92/94-125/128-252` | 写方法没有集中的信任/profile 闸门：`fs.writeText`/`cases.create`/`edit.undo` 只看 `policy.resolve_write`（根是否 authoring），`draft.*` 完全不看。只读 profile 是靠「authoring_kinds 为空 ⇒ 没有可写根」间接实现的，一旦清单声明了 authoring 就与信任无关 | 在 `registry.invoke` 或 `Context` 层做一次白名单式门禁：`trust.ok == False` ⇒ 拒绝全部写方法 |
| 7 | `services/engines/protocol.py:265-290` | 适配器 stdout 逐行 `for raw in stdout` 且**无单帧上限**；`json.loads` 只捕 `JSONDecodeError`，超大整数抛 `ValueError`、深嵌套抛 `RecursionError` ⇒ 读取线程直接退出，`finally` 只把 pending 标成 crash，之后的调用全部超时。引擎是不可信代码，一条超长/深嵌套帧即可 | 限长读取（`readline(MAX_FRAME_BYTES)` + 丢弃余量，参考 `app.py:149-159`）；捕获 `(ValueError, RecursionError)`；超限计为 `E_ENGINE_PROTOCOL` 并重启进程 |
| 8 | `src/features/editing/components/case-editor.tsx:293`、`:218`、`:67-108`、`:111-127` | 「放弃我的改动」只 `setConflict(null)`，不回滚 buffer/version；「撤销」的 `disabled` 含 `!dirty`，刚保存完（正是想撤销的时候）按钮是灰的；切换用例/关掉编辑面板时未保存内容直接丢弃（草稿是 2s 防抖，切走即卸载，定时器被清理） | 放弃 = 重读磁盘并重置 `text/saved/version/eol` + 清草稿；撤销只依赖 `editable/saving`；切 `path`/卸载前 `saveDraft` 或弹确认。三者与 P1-2 叠加会形成「每两次保存必冲突 → 放弃又无效」的死循环 |
| 9 | `src/features/editing/use-project-profile.ts:26-44`、`projects/components/project-switcher.tsx:62-89` | profile 缓存是模块级、**没有项目键**、TTL 5s ⇒ 切项目后 5s 内门控按上一个项目判断；`submit` 在 `await switchTo()` 之后读本次渲染闭包的旧 `error`（`setError` 尚未生效）⇒ 切换失败也被当成成功，且 `switchTo` 里先调 `openProject` 再调会自己 `openProject` 的 `bootstrapWorkspace`（两次 120s 超时的 RPC） | 缓存键加 projectId；`switchTo` 返回 `{ok,error}` 由调用方判断；只走 `bootstrapWorkspace` |
| 10 | `services/semantic/store.py:351-358` + `services/workspace.py:938-953` | `_invalidate_one` 对**每个**改动路径遍历全部单元（`for kind, units ... for uri, unit ...`），而 `_on_batch` 在 `with self._lock` 内调用它。一批最多 5000 条改动（`watch.py` `MAX_PENDING`）⇒ 单批 10 秒级，全程持 workspace 大锁，`status/manifest/get/delta` 全部排队 | 维护 `project_path → {(kind,uri)}` 倒排索引；先快照单元集合，锁外计算 |
| 11 | `store.py:546-558`、`src/features/workspace/store-core.ts:222`、`catalog-page.tsx:159-167` | 投影版本号靠 `_without_timestamps` 深拷贝 + `json.dumps(sort_keys=True)` 序列化**整份投影**（含每行 rows）只为取 16 字符；前端每次 data 增量把 `groups` 全量摊平成新数组、再 `.map()` 新建每个 group 对象 ⇒ 下游 memo 全部失效；`createTestDataIndex` 还把 `gitFiles` 烘进 group，而任何 `.py/.yaml` 改动都会让 git 投影变化 ⇒ 改一个文件 = 数据页全量重算 | 版本号改为「各 unit.version 的集合哈希」；前端保留未变 slice 的 `DataGroup` 引用（WeakMap 记忆）、git 状态移出索引对象按需查询 |

---

## 4. P2（中）

### 4a. 安全 / 边界

| 位置 | 问题 | 建议 |
|---|---|---|
| `path_policy.py:235-238`（实测 #5） | 写黑名单用 `resolved.relative.lower()` 字符串前缀比较。Windows 会把中间组件的尾随点去掉：`.git./config` 实际写到 `.git/config`，而 `.git./config` 不以 `.git/` 开头 ⇒ **绕过「永不写入」清单**。配合 P1-5（git 会跑 `core.fsmonitor`）可升级为代码执行。同理可写 `.autotest./…` 污染编辑快照 | 每个组件：拒绝 `:`、拒绝以 `.`/空格结尾、拒绝设备名；黑名单按「每段 strip('. ') 后」比较 |
| `path_policy.py:303-318`（实测 #5） | `x.py:stream` 通过校验，`read/write_text` 会读写 NTFS ADS：主文件内容与 mtime 不变 ⇒ 绕过内容版本（CAS）语义 | 组件含 `:` 一律拒绝 |
| `files.py:302`、`edit.py:82/130`、`drafts.py:57`、`registry.py:155`、`trust.py:114` 五处 | 临时文件名可预测（`.<name>.<pid>.tmp`）、`write_bytes` 是 `O_CREAT|O_TRUNC` 跟随符号链接、失败时残留；同进程两个线程写同一文件会撞同一个临时名 | `tempfile.mkstemp(dir=target.parent)` + `fsync` + `os.replace`，异常路径清理 |
| `run.py:422-443` | `on_notification` 不校验 `runId` 是否本进程签发：伪造 `run.finished`/`run.log` 可让 `_payloads`/`_logs` 无界增长（每条日志 4000 行上限，run 数量无上限） | `run_id not in self._active` 直接丢弃；两个字典设总量上限 |
| `services/engines/registry.py:93` + `app.py:64-72` | `builtin_engine_root()` 包含 `Path.cwd()` 向上查找，命中即**自动信任**：sidecar 的 cwd 落在某个项目里时，该项目自带的 `engine/autotest.engine.yaml` 会被当成内置引擎并免确认执行 | 去掉 cwd 候选；自动信任前校验路径在 `resource_dir` 内 |
| `run.py:212-239` | `run.import` 接受任意绝对目录，解析其中的 XML/JSON 并把绝对路径回显 ⇒ 一个「读取任意目录结果文件」的原语 | 限定为项目根或 `results.dir` 子目录 |
| `methods/git.py:34-42` | `git.status(path)` 的 `path` 只要求「存在且是目录」，可指向任意路径 | 限定在项目根内 |
| `server.py:304-311`、`files.py:323-324` | `_internal_error` 把异常类名 + `str(exc)`（带绝对路径）返回给前端；`AUTOTEST_SIDECAR_DEBUG` 时还带 traceback | 前端只保留稳定 `E_*`；细节进日志 |
| `src-tauri/capabilities/default.json:6-14` + `permissions/*.toml` + `build.rs` | `build.rs` 没有声明 `tauri_build::AppManifest::commands`，而 Tauri v2 的默认行为是「应用内命令对所有窗口放行」。三个权限文件（`allow-sidecar`/`allow-path-inspect`/`allow-window-chrome`）因此是**装饰性的**，文档里「不开放任意命令执行」的最小权限承诺没有生效；`open_path` 更是没有任何权限条目 | 要么在 `build.rs` 声明命令表并补 `open_path` 的 permission，要么删掉这些误导性的权限文件并在文档里说清 |

### 4b. 正确性

| 位置 | 问题 | 建议 |
|---|---|---|
| `run.py:344-351` | `_finish_when_done` 用**结束时**的 `self.context.engine` 解析结果与收集附件：运行期间切换项目会读到另一个引擎的结果目录 | 在 `start()` 里把 binding/runtime 快照传进线程 |
| `run.py:380-395` | 通用宿主里硬编码 `pytest -q … -m/-k/--env/--alluredir` 作为「命令快照」：Node/Go 引擎的审计记录是错的，且 `params["env"]` 的 `--env` 只有内置引擎的 conftest 定义（打包时还被排除了） | 由适配器回报真实 argv，宿主只存回报值 |
| `run.py:70-73` + `host.py` | 「检查无 active」与「登记 active」分两次持锁（server 有 4 个 worker）⇒ 并发 `run.start` 都可能通过；适配器侧也不拒绝重复 `runId` | 同一锁内 check+占位 |
| `run.py:146-156` | 适配器已崩溃时 `cancel` 仍返回 `canceling`，且 `host.call` 会顺手拉起一个新进程（新进程没有该 runId）⇒ run 永远不结束 | 由进程退出/EOF 驱动 run 失败；cancel 先看 host 状态 |
| `adapter.py:326-327` | `engine.shutdown` 直接返回 `ok` 并 `break`，不终止 `_running` 里的 pytest；随后 host 的 `taskkill /PID` 打在一个已退出的 PID 上 ⇒ pytest/webdriver 成孤儿，而 `RunService` 还在等满 `timeout_sec` | shutdown 先 cancel/join 所有 run；host 在 shutdown 前先整树杀 |
| `adapter.py:47-60` | 注释说「kills pytest and its children」，POSIX 分支只有 `process.kill()`，孙进程存活 | 独立进程组 + `killpg` |
| `adapter.py:262-287` | `targets` 未校验就拼进 pytest argv（`-p`、`--rootdir`、`--alluredir` 可注入），而 `args` 反而被强制要求以 `-` 开头 | target 前插 `--` 或拒绝 `-` 开头；`args` 走白名单 |
| `adapter.py:368` | `getattr(adapter, method.split(".",1)[-1])` 无白名单：`engine._run_command`、`engine.manifest` 等都能被调用（后者非 callable 会抛 TypeError） | 显式方法表 |
| `adapter.py:150`、`semantic/cases.py:115` | collect 在适配器进程内 `import` 用户测试并跑 pytest，只 `redirect_stdout`：`os.write(1,…)`、`sys.__stdout__`、替换 `sys.stdout` 或子进程继承 fd 都会把非协议文本写进 NDJSON（粘连时丢响应 → 超时） | 启动时 dup 真实 stdout 专用于协议；用户代码放子进程 |
| `manifest.py:445-449` | `integrity: [SHA256SUMS]`（类型写错）被 `_optional_str` 当成 `{}` 静默接受 ⇒ 完整性校验静默失效 | 先 `_mapping` 再取 `files` |
| `manifest.py:380-487` | 未知键全部静默忽略，与文件头「不完全理解的清单会被拒绝」矛盾（`capabilites` 拼错也不报错） | 维护允许键集合并报错 |
| `manifest.py:200-224` + `preflight.py:94-106` | `adapter_entry_path()` 只找 `*.py`/`-m`：`RUNTIME_KINDS` 允许 node/java/go，但这些引擎 preflight 必报「找不到适配器入口」⇒ 不可运行 | 按 `runtime.kind` 探测，或把入口检查改成可选 |
| `manifest.py:490-518` | `adapter.command` 不校验 NUL/换行，`Popen` 抛 `ValueError`（不在 `OSError` 捕获内）⇒ 未分类异常穿透 | 校验并转 `ManifestError` |
| `yaml_min.py:319-340` | 文档声称块标量 `\|`/`>` 会报错，实测 `a: \|`（文件末尾）被解析成字符串 `"\|"` | `_scalar` 对 `\|`/`>` 开头显式抛 `YamlError` |
| `yaml_min.py:103-126` | `...` 被忽略、`---` 在任意缩进都被当分隔符 ⇒ `a: 1\n...\nb: 2` 静默合并成一份文档 | 只支持单文档并显式报错 |
| `yaml_min.py:336-337`、`:190-262` | 5000 位整数抛 `ValueError`、900 层嵌套抛 `RecursionError`，都不是 `YamlError`，`load_manifest_text` 只捕 `YamlError` ⇒ 穿透 API | 捕获并转 `YamlError`；限制深度/标量长度/文件大小 |
| `yaml_min.py:82-100`、`:68-76` | `name: it's # note` 的注释没剥；BOM 不剥（`\ufeffschemaVersion` 会让清单报错）；`required: yes` 与 PyYAML 的 `True` 解释不一致 | 注释只认「引号外且前面有空白」；`utf-8-sig`；明确支持集合 |
| `results.py:74`、`:137`、`:179` | 结果解析无单文件大小上限（`rglob("*.xml")` 先 `sorted` 全量路径再截断）；CTRF 的 `tests` 不受 `MAX_CASES` 限制；`key` 不去重；JUnit 带默认命名空间时 `root.iter("testcase")` 匹配不到 | 加 `MAX_RESULT_FILE_BYTES` 与文件数上限；`iterparse` + `clear()`；按 localname 遍历 |
| `results.py:104-114` | Allure attachment 的 `source` 未校验绝对路径/`..`，与文档「附件相对 `results.dir`」不符 | 解析时拒绝 |
| `services/edit.py:149-158` + `methods/fs.py:87` | `.autotest/edits` 每次启动一个新 session 目录，`_prune` 只按 session 保留 20 份，**旧 session 永不清理** ⇒ 无界增长；`_append_index` 每次快照做 read-modify-write 整个 JSON（O(n²)） | 全局按数量/时间清理旧 session；索引改为追加式（JSONL） |
| `workspace.py:900-917` | 自写抑制窗口内会连**真实外部改动**一起丢弃（2 秒内的外部保存被当成自己写的）；`_self_writes` 无过期清理 | 记录 version 而非仅时间戳，version 不符则不抑制 |

### 4c. 性能

| 位置 | 问题 | 建议 |
|---|---|---|
| `services/engines/ledger.py:146-166` + `run.py:168-210` | `list()` 持锁逐个 `_read(20MB)` 全量解析所有账本文件再排序截断；`history()` 把每条 run 的 `cases` 全量内联 ⇒ 单次响应可达数 MB～数十 MB，而 `run.finished` 事件会触发一次全量读 | 先按 mtime/size 取前 N 个再解析；`history` 只回摘要，用例详情走 `run.get` |
| `workspace.py:638-652` + `app.py:46` | `refresh` 在 RPC worker 里同步等最多 90s，worker 池只有 4 个 ⇒ `fs.readText`/`data.rows` 这类小请求排队 | refresh 改异步作业 |
| `watch.py:184-231` + `workspace.py:421` | 800ms 一轮全树 `os.walk` + 每文件 `stat`；`prime()` 在 `open()` 的大锁内执行 | 间隔提高/分片；`prime()` 移出锁 |
| `store.py:475` | `workspace.cases` 每次 `copy.deepcopy(projection)`（`data` 已刻意跳过，注释写着 deepcopy 曾耗 250ms） | 与 data 对齐：浅拷贝顶层、共享 `files` |
| `store.py:615`、`:804-834` | 每次 cases 重建都 `_save_last_run()` 做 `json.dumps(sort_keys=True)` + 写盘，且在 `store._lock` 内 | 内容不变不写；写盘移出锁 |
| `store.py:41, 380` | `MAX_FILE_PATHS_PER_BATCH = 20`：批量改动 >20 个文件（切分支/格式化）直接退化成「所有 kind 全量重建」 | 阈值提高或分片提交 |
| `git.py:142-171` + `project.py:237` | 一次 `git status` 串行 spawn 7 个 git 子进程（Windows 上 100-300ms），`project.open` 同步等 | `status --porcelain=v2 --branch -z` 一次拿全；或后台探测 |
| `src/features/catalog/components/data-toolbar.tsx:124-134` | 搜索框每次击键触发两次全量 filter + 两次全量 `localeCompare` 排序（`visibleGroups` 与 `gitScope` 各一遍） | 120-200ms 防抖；`gitScope` 从 `visible` 派生；`Intl.Collator` 单例 |
| `src/features/catalog/components/data-yaml-panel.tsx:57/70/134` | 每次 group 变化三次全文 `split("\n")` + 逐行 DOM（无虚拟滚动），而 group 对象每次 data 增量都是新的 | 缓存 `findGroupRange`/`maskYamlSource`；行列表虚拟化 |
| `run.py:426-434` + `workspace.py:869-878` | `run.log` 每行一条 JSON-RPC 通知 → 一条 Tauri 事件 → 一次 JS 回调，而前端根本没有消费 `run.log` | 批量/合并，或直接不下发 |

### 4d. 可维护性 / 死代码

| 位置 | 问题 |
|---|---|
| `src-tauri/src/path_inspect.rs`（约 1500 行 + 15 个测试 + 权限文件 + 两处文档） | 前端已无任何调用方（`grep inspect_project_path` 只命中文档与注册处）——「A 阶段删除 detect_layout」时漏掉的 Rust 侧死代码，且仍暴露两个可扫描任意目录的 IPC 命令 |
| `desktop/src/features/editing/lib/edit-state.ts:19-56` | `needsConflictDialog`/`runIntent`/`allowedActions` **只被测试引用**；文件头承诺「UI 不重复实现这些规则」，但 `case-editor.tsx` 只 import 了 `isDirty`，冲突三选是自己另写的一套 ⇒ 测试覆盖的规则与线上运行的规则是两套 |
| `features/engines/profile.ts:31,36`、`workspace/store.ts:622,653`、`git/lib/git-assets.ts:148`、`editing/client.ts:165` | 生产代码 0 引用的导出（`canRun`/`canUseEditTools`/`closeAndResetWorkspace`/`disposeWorkspaceEvents`/`repoPathOfDataGroup`/`listDrafts`） |
| `features/engines/client.ts:80`、`editing/client.ts:79`、`workspace/client.ts:90` | 三份逐字相同的 `call<T>()` 壳；`profile` 字面量联合定义三处（一处还带 `as` 断言）；能力门控三套实现；localStorage 布局持久化三套；全局快捷键三份；`current` 项目四份 |
| `case-management-page.tsx`（1172 行）、`catalog-page.tsx`（1082 行） | 巨型组件：筛选/分页/树/布局/持久化/快捷键/focus 跳转都在一个函数里，`useState` >20 个 |
| `run.py:506` | `_ = (ENGINE_NOT_FOUND,)` 这种「消 unused import」的写法；`errors.py` 里的 `-320xx` 在 `methods/cases.py` 等处被重复写成魔数 |
| `files.py:1-9` | 模块文档仍写「Read-only on purpose」，但已经实现了 `write_text` |
| `docs/project-path-config-design.md`、`desktop/README.md:164/174/408-411` | 描述的是已被删除的 localStorage 项目配置与 `path_inspect` 扫描能力 |
| `src/**` | `text-[Npx]` 任意值 189 处、硬编码调色板颜色（`amber-600`/`emerald-500`）与已有语义 token 并存 |

---

## 5. 已经做对的地方（不是误报）

1. **路径归属是「先 realpath 再按分量比较」**（`path_policy.py:108/130/150/285-293`），不是字符串前缀 —— `C:\proj-evil` 冒充 `C:\proj` 不成立；`\\server\share`、`\\?\C:\` 在 `_normalize:313` 被拒。
2. **写边界三层顺序正确**：引擎根永不写 → 根必须 `authoring` → 黑名单（`path_policy.py:225-239`）。
3. **没有 `shell=True`**：`protocol.py:129-141`、`preflight.py:221-239`、`git.py:46-53`、`engine.py:147-164` 全是 argv 数组；`adapter.cwd`/`codeRoot`/`results.dir` 过 `_ensure_inside`（`manifest.py:749-764`）。
4. **子进程环境是白名单**（`engine.py:51-122`），注释明确针对「带 GITHUB_TOKEN 的 shell」；`context.environment()` 还会按键名脱敏。
5. **进程树终止在 Windows 上是 `taskkill /T /F`**（`engine.py:26-44`、`protocol.py:186`、`sidecar.rs:232-251`）。
6. **宿主侧帧长度有上限**（`sidecar.rs:257-287` + 单测），sidecar 自己的 stdin 也限长（`app.py:149-159`）。
7. **前端无 `dangerouslySetInnerHTML`**，CSP 的脚本源是 `default-src 'self'`、无 `script-src 'unsafe-inline'`。
8. **`store._envelope("data")` 共享 slice 而非深拷贝**、`_build_data` 的服务端增量、表格虚拟滚动 —— 这几处性能是刻意设计过的，不是问题。
9. **`_apply_result` 的锁顺序**（workspace → store、workspace → watcher）没有反向持锁，未发现死锁路径。
10. **`parse_cases` 的 XXE 结论**：`xml.etree` 不取外部实体/DTD，外部实体引用直接 `ParseError`；真正的风险是无大小上限与实体膨胀（取决于 expat 版本），不是文件读取。

---

## 6. 建议修复顺序

| 批次 | 内容 | 理由 |
|---|---|---|
| **第 1 批（发布阻塞）** | P0-1 跨根语义、P0-2 信任闸门、P0-3 信任记录绑根 + 全树哈希 | 不修这三条，「插件化」既不能用也不安全 |
| **第 2 批（数据安全/一致性）** | P1-1 `open_path`、P1-2 版本哈希、P1-3 `edit.undo`、P1-4 结果解析兜底、P1-5 git 加固、P1-6 写方法统一门禁、P1-7 帧上限 | 都是「本地可利用 / 会让用户丢数据」的量级 |
| **第 3 批（编辑器体验）** | P1-8、P1-9 四件事 | 与第 2 批的 P1-2 一起改，否则冲突循环依旧 |
| **第 4 批（性能）** | P1-10、P1-11 + 4c 的前 4 项 | 需要先有基准测试，见第 7 节 |
| **第 5 批（清理）** | `path_inspect.rs` 死代码、`edit-state` 三套门控合一、三份 RPC 壳、巨型页面拆分、权限文件与文档对齐 | 可独立进行，风险低 |

## 7. 测试缺口（本次所有 P0/P1 里，有一半是「测试本该拦住」的）

- **跨根场景零覆盖**：所有 workspace 测试都用「引擎 == 项目」的自包含 fixture，从没跑过 `manifest.root != project_root`。P0-1 与结果目录错位都因此漏过。
- **真实适配器零覆盖**：`test_engine_host`/`test_workspace`/`test_run_ledger` 全是 fake adapter；`test_packaged_engine` 只验证 pack→register→trust→preflight→bind，**从未运行 `engine/scripts/adapter.py`**。
- **未信任路径零覆盖**：没有「untrusted 引擎不得 spawn」的断言（P0-2 正是它的缺失）。
- **协议错误分支零覆盖**：超长帧、深嵌套、超大整数、非 UTF-8、半行+EOF、`id: null`、未知方法、通知形式的 `collect/run`。
- **CAS 与 EOL 零覆盖**：`write_text(eol=…)` 的返回值与 `read_text` 的一致性（P1-2）没有测试。
- **结果解析边界零覆盖**：`_parse_ctrf` 完全没有测试；JUnit 畸形 XML/巨大 `time`/命名空间、Allure `NaN/Infinity/1e300` 均无。
- **`yaml_min` 只剩「正常解析 + 几个显式错误」**：第 4b 节列出的 9 个畸形输入全部没有用例。
- **前端无 hook/组件测试**：`package.json` 里没有 jsdom/RTL/vitest，profile 门控、CAS 冲突流程、草稿链路的真值表都没有测试；`tsconfig.app.json` 只 include `src`，`tests/` 不参与 `tsc -b` ⇒ 测试里的类型漂移（手写 fixture）不会被 `npm run check` 拦住。
- **建议的基准测试**：`invalidate()` 在 5k 单元 / 500 修改下的耗时、投影重建耗时、`_cases_delta` 的字节数不随总文件数线性增长、10k 组的前端索引组合耗时、`parse_cases` 对 50MB JUnit 的峰值。

---

## 8. 附：实测脚本

`.tmp/review/verify.py`（信任绕过 spawn、EOL 版本、路径解析）、`verify2.py`（信任复用、Windows 名字形式）、
`verify3.py`（尾随点/设备名/ADS）、`verify4.py`（`cmd start` 注入）、`verify5.py`（打包引擎跨根 collect）。
均在 `.tmp/` 下自建目录运行，未修改仓库任何源文件。

---

## 9. 修复状态（2026-12-11）

| 审视项 | 状态 | 落地位置 / 验证 |
|---|---|---|
| P0-1 跨根语义 | 已修复 | 适配器协议 2：`projectRoot` 为唯一扫描/哈希/结果根，`results.dir` 项目相对，缓存/`last-run` 移到 appData；`engine/scripts/semantic/*` 全部按项目根；框架 `PROJECT_ROOT` 读 `AUTOTEST_PROJECT_ROOT`（`ENGINE_ROOT` 留给 locales）；`test_cross_root.py`、`test_packaged_engine.py`（打包引擎 + 独立项目）、`test_semantic_cross_root.py` |
| P0-2 未信任仍执行 | 已修复 | `EngineBinding.executable`；`workspace.open` 未信任/缺工具链时不建 host、不 spawn、空投影 + `phase=ready`；`EngineHost` 二道闸；`Registry.invoke` 统一 `requires` 门禁；probe 未信任不执行；`test_trust_gate.py` |
| P0-3 信任记录复用 | 已修复 | 记录 schema 2 绑定 `root` + 全树 `treeHash`（自包含引擎跳过）；未知清单字段拒绝；`test_trust_record.py` |
| P1-1 `open_path` 注入 | 已修复 | `ShellExecuteW` + 字符/UNC 校验；Rust 单测 4 条 |
| P1-2 EOL 版本不一致 | 已修复 | `write_text`/`_version_for` 均按落盘文本哈希；`test_files.py` CRLF 往返 |
| P1-3 `edit.undo` 越界 | 已修复 | 会话/备份名白名单 + 双重包含检查 + 全局会话清理；投毒索引测试 |
| P1-4 运行解析/忙标志 | 已修复 | `_finish_when_done` `try/finally`、解析包 try、`E_RUN_BUSY` 锁内 check+占位、未知 runId 丢弃、`run.import` 限定项目内；`test_run_ledger.py` |
| P1-5 Git 加固 | 已修复 | `worker_env()`、关闭 fsmonitor/hooks/textconv、`git.status` 限定项目内；`test_git_hardening.py` |
| P1-6 写方法无门禁 | 已修复 | `MethodSpec.requires` + `Registry._enforce_requirement` |
| P1-7 协议帧无上限 | 已修复 | `readline(MAX_FRAME_BYTES+1)` + 丢弃余量 + 中止进程；超长帧测试 |
| P1-8 编辑器三处 | 已修复 | 放弃=重读磁盘、撤销不再要求 dirty、切换/卸载 flush 草稿、复用 `needsConflictDialog`/`allowedActions` |
| P1-9 profile 缓存 | 已修复（缓存键）；「旧闭包 error / 双开」当前代码不存在 | `use-project-profile.ts` 按 `workspaceId` 分桶 |
| P1-10 失效 O(单元×改动) | 已修复 | `store` 倒排索引 + 锁内只算命中项；`test_perf_budget.py` |
| P1-11 版本/前端重算 | 已修复 | cases 版本按 unit 版本集合、envelope 共享 rows、lastRun 不重复序列化；data-index 按内容签名复用 group；搜索防抖 + `Intl.Collator` |
| 4a 安全/边界 | 已修复 | 路径组件规则（`:`/尾随点/设备名）、原子写（mkstemp+fsync）、`_internal_error` 不泄露、Tauri ACL 真正生效、`builtin_engine_root` 去掉 cwd、`run.import`/`git.status` 限界 |
| 4b 正确性 | 已修复 | 运行快照绑定、真实 argv、`cancel` 失联处理、adapter shutdown 杀 run、POSIX killpg、targets/args 校验、协议 dup、方法与 `-m` 入口、`adapter.command` 校验、结果解析上限/命名空间、`yaml_min` 加固、自写抑制按版本、`edit` 会话清理 |
| 4c 性能（前 8 项） | 已修复 | 账本先 stat 后读窗口、git 单次 v2 status、watch prime 出锁/间隔 1.5s、`run.log` 不再下发、store/envelope/版本优化、数据页派生去重 |
| 4d 清理 | 已修复（部分） | 删除 `path_inspect.rs` + 权限文件、死导出、三份 RPC 壳合并为 `sidecarCaller`、`EngineProfile` 单点定义、魔数收口、文档对齐 |
| 非目标 | 保留 | 两个千行页面拆分、`text-[Npx]`/调色板清扫、localStorage/快捷键去重、`workspace.refresh` 异步化、语义 `runs` 与账本双源合并 |

**新增/更新的门禁**：sidecar `python -m unittest discover -s tests -t .`（273 tests）；
engine 语义单测（52 tests）；`npm run check`；`cargo check` + `cargo test --lib`（11 tests）。

**探针复跑（2026-12-11）**：`verify.py` → 未信任引擎 `adapter executed: False`、CRLF 写读版本一致且
二次保存成功；`verify2.py` → 复用记录判为「另一个引擎目录」、未哈希的 `__init__.py` 未执行、
`a.py.`/`.git./config`/`CON`/`aux.py`/`x.py:stream`/`::$DATA` 全部 `E_INVALID_PATH`；
`verify5.py` → 打包引擎 + 独立项目：`same root: False`、`cases files=1`、`data files=1`。

