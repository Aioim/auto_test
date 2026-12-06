# 全量代码审视报告（2026-12-04）

> 审视对象：`E:\Code\auto_test`（Playwright + pytest 自动化框架）
> 审视范围：`src/`、`pages/`、`tests/`、`scripts/`、`environments/`、`.github/`、工程配置与文档，共 109 个 Python 文件（约 1.3 万行），以**当前工作区**为准（77 个已修改文件 + 多个新增文件尚未提交）。
> 状态标记：**[实测]** = 本次运行复现；**[已核对]** = 逐行读码 / 核对库签名确认；**[推断]** = 由代码结构推导，未单独复现。

---

## 0. 摘要

### 0.1 一句话结论

上一轮（`docs/code-review-2026-12-03.md`）的 A1/A2/A3/A4/A5/A6/A7/A8/A9 与 B5–B15 大部分**确实修好了**（并有真实路径测试），但当前工作区存在 **6 条阻断级回归/残留**、**25 条高危**、**30 余条中危**：其中 `.env` 凭据被一行残留代码清空、`--env prod` 直接无法运行、密钥轮换对引号/超长密文静默跳过、SQL 恒真式守卫仍可全表删改、日志过滤器会把 `password=%s` 这类记录整条丢弃并把参数明文打到 stderr——都属于"看起来修好了、实际仍会静默出错"的同一类问题。

### 0.2 现状面板（本次实测）

| 指标 | 结果 | 判断 |
|---|---|---|
| `ruff check .` | 0 issue | 优秀 |
| `ruff format --check .` | 109 files already formatted | 已刷平 |
| `mypy src pages` | 0 error | 门禁有效 |
| `mypy scripts tests` | **29 error / 9 files** | 未纳入门禁，`scripts/log_monitor.py` 有 8 处 |
| `pytest` | **450 passed / 18 skipped / 32.6s** | 绿，但 18 skip 掩盖了真实风险 |
| `pytest tests/api` | 21 passed / **17 skipped** | API 契约断言全 skip |
| 覆盖率（src+pages） | **67%**（6984 stmts / 2290 missing） | 高风险模块仍 18%–36% |
| `except Exception` | 约 124 处（含 tests/scripts） | 防御过度，掩盖真实错误 |
| `--env prod` 收集 | **exit 4**（UsageError） | 阻断：生产环境无法跑单测 |
| `.env` 裸 `USERNAME/PASSWORD` | `settings.username is None` | 阻断：凭据链路失效 |

### 0.3 最该先修的 10 条

| ID | 问题 | 后果 |
|---|---|---|
| C1 | `_DOTENV_VALUES` 被第 62 行无条件清空 | `.env` 的 `USERNAME/PASSWORD` 永远进不了配置，登录/API 用例静默 skip |
| C2 | restrictions 门禁在 `-m` 过滤之前执行 | `pytest --env prod -m "not e2e"` 直接 exit 4，生产环境不可用 |
| C3 | 密钥轮换只重加密"严格匹配"的 `ENC[...]` | 带引号或超过 1024 字节的密文被静默跳过，换钥后永久不可解 |
| C4 | `process_env_file` 对带引号密文二次加密 | 产出 `ENC[ENC[...]]`，口令变成密文，且行内注释丢失 |
| C5 | SQL 恒真式黑名单可绕过 | `NOT FALSE` / `id >= id` / `1 IN (1)` 等可全表 UPDATE/DELETE |
| C6 | Filter 先脱敏格式串，再 `%` 插值 | `logger.info("password=%s", pwd)` 记录丢失，且 args 明文经 `handleError` 打到 stderr |
| H1 | DB 异常日志带 `[parameters: (...)]` | 数据库口令、用户密码、PII 进 `logs/error.log` |
| H2 | `@network_capture` 把原始请求头/体挂进 Allure | Authorization/Cookie/token 进 CI 报告 |
| H3 | `@smart_login_decorator` 直接取配置原文 | 配置为 `ENC[...]` 时把**密文**填进密码框 |
| H20 | ErrorMonitor 默认注册 dialog 监听却不处理 | Playwright 不再自动 dismiss，未预期弹窗把页面卡死 |

---

## 1. 审视方法与复现

### 1.1 执行过的检查

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m mypy src pages            # 0
.\.venv\Scripts\python.exe -m mypy scripts tests        # 29
.\.venv\Scripts\python.exe -m pytest -q --cov=src --cov=pages --cov-report=term-missing
.\.venv\Scripts\python.exe -m pytest tests/api -q
.\.venv\Scripts\python.exe -m pytest --env prod --collect-only -q -m "not e2e"
```

### 1.2 本次实际复现的实验

| # | 实验 | 结果 |
|---|---|---|
| 1 | 读取 `.env` 后 `settings.get("username"/"password")` | 均为 `None`；`_DOTENV_VALUES` 长度 0 |
| 2 | `pytest --env prod --collect-only -m "not e2e"` | `468 collected`，**exit 4**，e2e 仍被判违规 |
| 3 | `DatabaseHelper._validate_condition("NOT FALSE")` 等 6 种条件 | `NOT FALSE` / `NULL IS NULL` / `TRUE IS TRUE` 被接受 |
| 4 | `process_env_file()` 处理 `PASSWORD="ENC[..]"` | 输出 `ENC[ENC[...]]`（2 层），`# note` 丢失 |
| 5 | `APIClient._mask_sensitive_strings("... Authorization: Bearer opaque-token")` | `Authorization: *** opaque-token`，token 原文保留 |
| 6 | YAML `<<: *defaults` + 显式覆盖键 | 被当作重复键拒绝 |
| 7 | `get_storage_state_path("user@corp.com")` vs `"usercorp.com"` | 同一文件名 `usercorp.com_beta.json` |
| 8 | `SecretStr("12345678")` 的掩码 | `123*5678`（8 位露出 7 位） |
| 9 | `logger.info("password=%s", "hunter2")` | `TypeError`，记录被丢弃；stderr 打印 `Arguments: ('hunter2',)` 明文 |
| 10 | `mask_sensitive_data("password: 12345678")` / 行中 `X-Api-Key` / `/reset/abc123/confirm` | 三种形态均**原样保留** |
| 11 | `_to_url_predicate("/api/login?x=1")("https://host/api/login?x=1")` | **False**（查询串里的 `?` 被当成通配符） |
| 12 | `SmartLogin(env="prod")` 的缓存校验 | meta env=`prod` 但 `settings.env=beta` → 判无效，缓存永远无法复用 |

> 说明：沙箱最初拒绝工作区子目录写入，导致 `import logger`/`pytest` 启动失败；本次通过会话权限调整完成运行验证。上述结果均来自当前工作区，不是对 HEAD 的验证。

---

## 2. 阻断级缺陷（P0）

### C1 `.env` 的高风险裸凭据被一行残留代码清空 **[实测]**

`src/config/settings.py:53-62`、`:534-541`

```python
try:
    from dotenv import dotenv_values as _dotenv_values
    _DOTENV_VALUES: dict[str, str] = { ... }   # 正确读入 .env
except Exception:
    _DOTENV_VALUES = {}

_DOTENV_VALUES = {}                            # ← 第 62 行无条件清空
...
if low in cls.UNSAFE_BARE_NAMES:
    if low in _DOTENV_VALUES:                  # 永远为 False
        ...
    continue                                    # 进程环境里的同名变量也被丢弃
```

**机制**：`load_dotenv(override=False)` 不会覆盖 Windows 已存在的 `USERNAME`；配置层本应回读 `.env` 原始值，但 `_DOTENV_VALUES` 在模块导入时被清空，`USERNAME`/`PASSWORD`/`API_SECRET_KEY`/`OAUTH_CLIENT_*` 全部丢失。仓库实际 `.env` 正是用裸名（`.env` 中可见 `USERNAME`/`PASSWORD`/`API_SECRET_KEY` 等键）。

**实测**：

```text
dotenv_values_loaded: 0
settings.username set: False
settings.password set: False
credentials resolved: False False
```

**影响**：`security.default_credentials()` 返回 `(None, None)`，`tests/api/conftest.py:44-47` 与 `tests/e2e/conftest.py:282-285` 直接 `pytest.skip`；登录、鉴权、数据初始化类用例静默消失。README 第 235/416 行"`USERNAME` 只从 `.env` 原始值读取 / `PASSWORD` 写 `.env` 即可"的排障说明与实现直接矛盾。

**修法**：删除第 62 行；补一个临时 `.env` 的回归测试（只断言键被读取，不打印值）；同时按 H13 讨论是否继续忽略进程环境中的 `PASSWORD`。

### C2 restrictions 门禁在 `-m/-k/--deselect` 之前执行，生产环境直接不可用 **[实测]**

`tests/conftest.py:159-191`

```python
@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config, items):
    ...
    violations = _restriction_violations(items, restrictions)
    if violations:
        raise pytest.UsageError(...)
```

**机制**：pytest 的 `deselect_by_mark` 也实现 `pytest_collection_modifyitems`，`tryfirst=True` 让 restrictions 先看到**尚未被 `-m` 过滤**的 `items`。因此 `-m "not e2e"` 明明排除了 e2e，仍会被判违规。

**实测**：

```text
pytest --env prod --collect-only -q                      → 468 collected, exit=4
pytest --env prod --collect-only -q -m "not e2e"         → 468 collected, exit=4
pytest --env prod --collect-only -q -m "not e2e" tests/unit → 427 collected, exit=0
```

**影响**：README 的标准命令 `pytest -m "not e2e and not network and not db"` 一旦叠加 `--env prod` 就 exit 4；生产环境连单元测试都无法运行，只能改代码或去掉门禁。

**修法**：把检查移到 `pytest_collection_finish(session)`（此时 `session.items` 已被 `-m/-k/--deselect` 过滤），或改用 `trylast`；补用例"`--env prod -m 'not e2e' tests/unit` 必须 exit 0"。

### C3 密钥轮换静默跳过"带引号/超长"的 `ENC[...]`，换钥后永久不可解 **[已核对]**

`src/security/key_rotator.py:167-186`、`src/security/secure_env_loader.py:26-27、224-229`

```python
raw_value = value.strip()
if not SecureEnvLoader.is_encrypted_value(raw_value):
    result.append(line)      # 原样保留旧密文
    continue
```

`is_encrypted_value()` 的判定是 `^ENC\[...\]$`，且长度超过 `MAX_ENC_LENGTH=1024` 直接返回 `False`：

```python
ENC_PATTERN = re.compile(r"^ENC\[(?P<value>[A-Za-z0-9_\-+=/]+)\]$")
if len(value) > cls.MAX_ENC_LENGTH:
    return False
```

于是 `PASSWORD="ENC[...]"`（`.env` 支持引号）与 PEM 证书等长密文（>1KB）都会被跳过；`rotate()` 仍会写入新密钥并返回 `status="success"`、`env_files_success=1`。这是 A1 的失败模式换了个入口。

**影响**：换钥报告成功，但旧密文仍用旧钥加密，字段永久不可解；`process_env_file` 产出的长 ENC 值同样中招。

**修法**：先剥离成对引号再判定；不要用长度上限判定"是否密文"（超长值也应尝试解密，失败再报错）；轮换前扫描"含 `ENC[` 却未匹配"的行并整体中止；与 `credentials.is_encrypted` 统一实现；默认扫描 `environments/*.yaml`、`.env*` 而不只处理显式 `env_files`（见 H9）。

### C4 `process_env_file()` 对带引号的 `ENC[...]` 二次加密并吞掉行内注释 **[实测]**

`src/security/env_encryptor.py:183-207`

```python
should_encrypt = (
    any(k in key_stripped for k in sensitive_keys)
    and not SecureEnvLoader.is_encrypted_value(value_stripped)   # 带引号 → False
    ...
)
clean_value = value_stripped.strip('"').strip("'")               # 得到密文本身
encrypted = encrypt_value(clean_value)                           # 再加密一次
output_lines.append(f"{key}={encrypted}\n")                      # 注释/格式丢失
```

**实测**：输入 `PASSWORD="ENC[...]"`、`API_KEY=plain # note`，输出含 **2 层 `ENC[`**，`# note` 被当作值的一部分加密后丢失。

**影响**：运行期 `decrypt_value` 只解出内层 `ENC[...]` 字符串，口令变成密文，登录必然失败；输出文件也失去审计信息。输出还是非原子 `write_text`，中断会留下截断的 `.env.encrypted`。

**修法**：先剥引号再判定；已有密文原样保留；用 `python-dotenv` 解析并保留行尾注释；输出走临时文件 + `os.replace` + 0600。

### C5 SQL 恒真式守卫仍可绕过，可全表 UPDATE/DELETE **[实测]**

`src/data/db_helper.py:103-155、186`

`_reject_tautology()` 是文本黑名单：

```python
_TAUTOLOGY_BOOL = re.compile(r"(?i)^\s*\(*\s*(?:true|1)\s*\)*\s*$")
_TAUTOLOGY_SELF_COMPARE = re.compile(r"(?i)\b([a-z_]\w*)\s*(?:=|==|<>|!=)\s*\1\b")
_TAUTOLOGY_LITERAL_COMPARE = re.compile(r"...")
```

本次实测被**接受**的条件：

```text
NOT FALSE          → 通过（布尔恒真）
NULL IS NULL       → 通过（恒真）
TRUE IS TRUE       → 通过（恒真）
```

另有独立复核（SQLite 内存库，3 行数据）确认可删/改全表：

```text
DELETE WHERE id >= id      → rowcount=3
DELETE WHERE 1 IN (1)      → rowcount=3
DELETE WHERE `id` = `id`   → rowcount=3
UPDATE ... WHERE id >= id  → 两行都被改
```

同时 `1 = 2`（恒假，应删 0 行）会被 `_TAUTOLOGY_LITERAL_COMPARE` 误拒，说明该启发式**既漏又误**。

**影响**：B6 声称的"恒真式拒绝"实际不成立；测试数据可被整表清空/污染，且现有单测只覆盖了已命中形式，无法发现绕过。

**修法**：停止堆正则。用 SQL 表达式解析（如 `sqlglot`）或白名单语法：仅允许 `column op :param` 与 `AND` 组合；显式拒绝 `>=/<=` 自比较、`NOT`、`IN (...)`、反引号、`CASE`、`BETWEEN`；把上述 6 种形式加进回归测试。

### C6 日志过滤器先脱敏格式串：记录被丢弃，原始参数泄露到 stderr **[实测]**

`src/logger/filters.py:70-72、88-112`

```python
if isinstance(record.msg, str):
    record.msg = mask_sensitive_data(record.msg)   # 改写的是"格式串"，不是渲染结果
```

`mask_sensitive_data` 的 `(password=)[^&\s]+` 规则会把格式串 `"password=%s"` 变成 `"password=******"`，但 `record.args` 仍是 `("hunter2",)`；随后 `LogRecord.getMessage()` 执行 `"password=******" % ("hunter2",)` → `TypeError`，该条日志在所有 handler 上都被丢弃。`logging.raiseExceptions` 默认为 True，`handleError` 会把原始记录打到 stderr：

```text
--- Logging error ---
TypeError: not all arguments converted during string formatting
Message: 'password=******'
Arguments: ('hunter2',)          ← 明文口令
```

**影响**：任何"敏感键 + `%s`"的日志写法（`logger.info("password=%s", pwd)`、`"token=%s"`、`"api_key=%s"`）都会丢日志并泄露参数，正面绕过 A5；`logger.info({"password": "hunter2"})`、数字/bytes/嵌套 dict 参数完全不脱敏，`args` 中的 CRLF 还能伪造日志行。

**修法**：filter 里先 `msg = record.getMessage()`，再 `record.msg = mask_sensitive_data(msg); record.args = ()`，让"渲染后的最终文本"成为唯一脱敏对象；对 bytes 先 decode、对 dict/list/tuple 递归；formatter 对最终字符串做 CRLF/ANSI 清洗；补 `logger.info("password=%s","hunter2")` 回归测试，断言无 `--- Logging error ---` 且 stderr 不含口令。

---

## 3. 高危缺陷（P1）

### H1 数据库异常日志把绑定参数（口令/PII）原样写入日志 **[已核对 + 复核实测]**

`src/data/db_helper.py:469-472、520-522、568-570、631-633、678-680、752-754`

```python
except SQLAlchemyError as e:
    logger.error(f"Database session error: {e}")
    raise
```

SQLAlchemy 的异常字符串默认包含 SQL 与 `[parameters: (...)]`：

```text
[SQL: INSERT INTO u (id, name, password) VALUES (?, ?, ?)]
[parameters: (2, 'alice', 'S3cret!Pass')]
```

`SensitiveDataFilter` 只覆盖 `password=`、JSON 键值、header 形态，`[parameters: (...)]` 没有键名，不会被遮住；`get_session` 记一次、写方法再记一次，重复泄露。

**修法**：只记录异常类型/`orig` 错误码/表名，不记录 `str(e)`；需要参数时按列名 `mask_dict_values`；禁止把 SQLAlchemy 异常原文直接写日志。

### H2 `@network_capture` 把原始请求头/请求体/响应体整体挂进 Allure **[已核对]**

`src/core/network_capture.py:688-689、274-289、291-307`

```python
self._requests[request] = {
    "headers": dict(request.headers),          # Authorization / Cookie / X-Api-Key
    "post_data": self._safe_get_post_data(request),
    ...
}
self._responses[request] = {
    "response_headers": dict(response.headers), # Set-Cookie
    "response_body": body,
}
...
attach_json(captured, name=f"Network_Capture_{func.__name__}")   # 无任何脱敏
```

`attach_json` 只是 `json.dumps`，不经过 `mask_sensitive_data`。一次带登录的 `@network_capture` 就会把凭据写进 Allure 报告/CI artifact，完全绕过 A5 的日志脱敏修复。

**修法**：挂附件前递归脱敏（或只挂 URL/状态码/耗时）；原始 body 附件改为显式 opt-in、默认关闭。

### H3 `SmartLogin` 装饰器把 `ENC[...]` 密文当密码，且硬编码 3s 超时 **[已核对]**

`src/auth/smart_login.py:244、358-359`、`:31`

```python
username = smart_login_kwargs.get("username") or getattr(settings, "username", None)
password = smart_login_kwargs.get("password") or getattr(settings, "password", None)
...
wait_for_login_success(self.page, timeout=DEFAULT_LOGIN_SUCCESS_TIMEOUT)   # 3000，忽略 login_timeout=10000
```

**影响**：配置层不解密，`settings.password` 可能是 `ENC[...]`；装饰器会把密文填进密码框，并被前端埋点/失败截图带进报告。登录链路超时口径也与 `login_page()` 的 `settings.login_timeout` 不一致；`.coverage` 显示 `smart_login.py:355-379` 全部未执行，装饰器零测试（测试还把 3s 写死为期望，改配置反而会红）。

**修法**：装饰器改用 `security.default_credentials()`；超时读 `settings.login_timeout`；补装饰器凭证/异常用例。

### H4 Token 缓存键不含环境、文件名校验缺失，跨账号/跨环境复用 **[已核对 + 实测]**

`src/core/cache_utils.py:133-142、638-706`、`tests/api/conftest.py:90-97`

```python
def _sanitize_key(key): return "".join(c for c in str(key) if c.isalnum() or c in "._-")
def _token_paths(key, ...): return directory / f"{_safe_key(key)}.json", ...
```

- 文件名是有损映射：`user@corp.com` → `usercorp.com`，与真实用户 `usercorp.com` 撞同一文件（实测）。
- key 只有用户名，没有 `settings.env` / API 域名；token payload 只有 `token`/`timestamp`，没有归属元数据。
- Windows 大小写不敏感，`Alice.json` 与 `alice.json` 也会合并。

**影响**：`pytest --env prod` 复用 beta 的 token（随后 401，但 `tests/api/conftest.py:62-63` 又把 401/403 转成 skip）；A 账号 token 可能被 B 账号取到。

**修法**：`sha256(f"{env}:{username}")[:16]` 或 `quote(username, safe="")`；payload 写入并校验 `username/env/api_base_url`；401/403 不应无条件 skip。

### H5 浏览器缓存的账号校验在真实调用链上未生效，`env` 未清洗可越出目录 **[已核对]**

`src/core/cache_utils.py:224-225、354-364、448-455`

```python
return cache_dir / f"{safe_username}_{env}.json"     # env 未清洗
...
if username is not None:                              # 调用方全部省略
    ...
is_storage_state_valid(cache_path)                    # smart_login.py:195
is_storage_state_valid(storage_path)                  # e2e conftest.py:294/364
```

- `env="..\\..\\x"` 会生成 `.browser_cache\alice_..\..\x.json`，可越出缓存目录（`env` 来自 `SmartLogin(env=...)` 等 API，非仅 CLI choices）。
- sidecar 的账号校验只在显式传 `username` 时比较，真实调用点都没传，B3 的"串号"保护形同虚设。
- 校验后释放锁、再 `new_context(storage_state=...)`，存在 TOCTOU。

**修法**：`username` 必传或从文件名推断后强制比较；`env` 清洗/哈希；校验与 `new_context` 同锁；storage/meta 成对原子提交。

### H6 A4 残留：离开 `/login` 仍被当作登录成功 **[已核对]**

`src/core/cache_utils.py:559-578`

```python
if current.startswith(("http://", "https://")) and not is_login_url(current, login_url):
    return
```

`settings.login_success_selector` 默认 `None`，因此 `/mfa`、`/verify`、`/error?code=401`、SSO 的 `/signin` 都会被判成功；`login_page_url()` 只是 `base_url + /login` 的猜测。`scripts/generate_login_state.py:85-90` 用环境专属登录地址登录后，又调用只读全局 `settings.login_url/base_url` 的 `wait_for_login_success(page)`。

**修法**：成功判定至少满足"认证 cookie 出现（`auth_cookie_names`）/ selector 命中 / `/api/me` 探针 200"；把调用方计算的 `login_url` 透传给所有等待点。

### H7 密钥文件权限、备份与并发 **[已核对]**

`src/security/key_rotator.py:188-236、112-128`

- `_atomic_write()` 用 `open(tmp, "wb")` 新建（0644）后 `os.replace`，**没有 chmod 0600**；POSIX 上轮换后 `environments/.secret_key` 可能对所有本地用户可读（`generate_key_file` 有 chmod，形成不一致）。
- 备份名精确到秒，`shutil.copy2` 直接覆盖同名备份；临时文件名只含 pid；`rotate()` 全程无进程锁。并发/重试可能得到"新钥 + 旧密文"或"旧钥 + 新密文"。
- 只重加密显式传入的 `env_files`，不扫描 `environments/*.yaml`、`.env.<env>`、`.env.encrypted`，与 README"重新加密所有已加密数据"不符。
- `.gitignore` 只忽略 `.secret_key` / `*.secret_key`，不覆盖 `environments/.secret_key.bak.*` 与 `key_backups/`；一次 `git add -A` 可能提交旧主密钥。

**修法**：replace 前 `chmod 0600`（env 文件保留原模式）；uuid 临时名 + `O_EXCL` 备份；`filelock` 独占锁；默认扫描所有含 `ENC[` 的配置并在报告中列出覆盖范围；补 `.gitignore` 规则。

### H8 `SecretsManager` 在"生产 + CI"下降级为读明文；`SecretStr` 短口令掩码几乎无效 **[已核对 + 实测]**

`src/security/secrets_manager.py:318-360`、`src/security/secret_str.py:36-42`

```python
except Exception as e:
    if not SecurityConfig.IS_PRODUCTION or SecurityConfig.IS_CI:
        logger.warning("Falling back to INSECURE DEVELOPMENT MODE: %s", e)
        class InsecureDevelopmentFallback:
            def get_secret(self, name, default=None, required=False):
                val = os.getenv(name, default)     # 明文/密文直接返回
```

`CI=true` + `--env prod` 且密钥缺失时静默进入不安全模式，与模块文档"生产环境零容忍"冲突。另 `SecretStr.mask()` 固定保留前 3 + 后 4 位，`SecretStr("12345678")` → `123*5678`（实测），任何 `logger.info("%s", secret)` 都会泄露 7/8 字符。

**修法**：生产环境无论 CI 都失败（或要求显式 `ALLOW_INSECURE_SECRETS=true` 并打高危告警）；`mask()` 默认 `visible_start=visible_end=0`，仅对长度 ≥16 的值允许首尾各 1 位；补 repr/str/format 泄露测试。

### H9 `load_secure_dotenv()` 默认是空操作，`ENC[...]` 不会被解密 **[已核对]**

`src/security/secure_env_loader.py:71-84、240-244`、`src/config/settings.py:46-48`

`config` 导入时已 `load_dotenv(override=False)`，`.env` 中每个键都进了 `os.environ`；随后 `load_secure_dotenv()` 用默认 `override=False`，`SecureEnvLoader.load()` 对每个键命中 `key in os.environ` 而 `continue`，解密结果被丢弃。函数返回 `True` 但什么都没改，`os.getenv("DB_PASSWORD")` 仍是 `ENC[...]`。

**修法**：对密文字段，若当前环境变量值仍是 `ENC[...]` 则无条件替换；`override` 只约束普通字段；默认路径改 `PROJECT_ROOT/".env"`，与配置层共用解析器。

### H10 YAML `<<` 合并被当作重复键拒绝 **[实测]**

`src/data/yaml_cases_loader.py:23-51`

`flatten_mapping(node)` 会把 `<<: *defaults` 的键前置到 `node.value`，随后把所有键都做重复检查。合法 YAML：

```yaml
defaults: &d
  a: 1
case:
  <<: *d
  a: 3
```

实测直接抛 `ConstructorError: found duplicate key 'a'`（外层被包装成"YAML 语法错误"）。这破坏了 YAML 的标准复用能力。

**修法**：展开前记录显式键集合，或区分"merge 来源键"与"显式键"：merge 键可被显式键覆盖，显式键之间才报重复；补 merge override / merge list 单测。

### H11 e2e 的 setup 失败被当作"通过"，trace/视频被删除 **[已核对]**

`tests/e2e/conftest.py:149-159、215-232`

```python
def _test_failed(item) -> bool:
    rep = getattr(item, "rep_call", None)       # 只看 call
    return bool(rep is not None and rep.failed)
...
if video_mode == "failed" and not failed:
    shutil.rmtree(video_dir, ignore_errors=True)
```

fixture（浏览器、登录）失败时只有 `rep_setup`，`rep_call` 不存在 → `failed=False`：trace 不落盘、失败视频被删。最需要现场的失败恰好没有现场。

**修法**：`failed = any(getattr(item, f"rep_{w}", None) and ... .failed for w in ("setup","call","teardown"))`；补一个仅有 `rep_setup` 的假 item 单测。

### H12 YAML 数据驱动缺文件/缺组/缺字段仍然 skip，整类用例可静默消失 **[已核对]**

`tests/conftest.py:314-386`

只有 `InvalidYamlFormatError` 会 `_raise_usage_error`；文件不存在、group 不存在、单条用例缺字段、过滤后无有效用例，全部 `logger.warning` + `pytest.mark.skip`。重命名数据文件、group 拼错、schema 漂移都会让整类用例消失且退出码 0。

**修法**：文件/组缺失改为 `UsageError`；缺字段默认 `UsageError`，提供 `--lenient-yaml` 才降级；为三种情况各写"收集期报错"用例。

### H13 `UNSAFE_BARE_NAMES` 把 CI 显式注入的 `PASSWORD` 也丢弃 **[已核对]**

`src/config/settings.py:371-393、534-541`

即使修好 C1，`PASSWORD`/`OAUTH_CLIENT_SECRET` 等并非操作系统内置变量，却被一并列入"只从 `.env` 读取"，CI 里 `PASSWORD=...` 仍被静默忽略；`.env.example:8` 与 README 声称"系统环境变量优先于本文件"，实现相反。且忽略时无任何告警。

**修法**：收窄到真正撞名的键（`username`/`home`/`path`/`lang` 等），Windows `USERNAME` 单独处理；`password`/`oauth_client_secret` 允许进程环境优先；每次忽略已设置的变量时 `warnings.warn`。

### H14 APIClient 脱敏/流式/重试/断言四处问题 **[已核对 + 实测]**

`src/api_client/client.py`

| 位置 | 问题 |
|---|---|
| `:347-353` | `_filter_sensitive_info` 只递归 dict/list，**tuple 原样返回**；`params=[("password","hunter2")]` 明文进日志/Allure |
| `:236-248` | 预脱敏把 `Authorization: Bearer <opaque>` 值只匹配到 `Bearer` 并替换成 `***`，随后 `Bearer <token>` 规则失效 → **token 原文保留**（实测 `'Authorization: *** opaque-token-xyz'`） |
| `:182、:211-224` | 白名单允许 `stream=True`，但 `_filter_response_content` 无条件读 `response.text/json()`，流式响应被消费；JSON 无大小上限，大响应每次请求都完整解析+序列化 |
| `:119-136` | 所有 `RequestException` 都重试，包括 `InvalidURL`/`MissingSchema`/`TooManyRedirects`/证书错误；429/5xx 反而不重试；重试日志 `logger.error(..., exc)` 未脱敏，异常文本常含 URL query token |

另 `:265-321` 的断言 helper 全部用裸 `assert`（`python -O` 下变 no-op），`assert_field_contains` 用 `str(actual)` 做弱匹配（`expected=1` 会命中 `actual=10`）。

**修法**：只重试 `Timeout`/`ConnectionError`（排除证书错误），429/5xx 可选并按 `Retry-After`；先 `mask_sensitive_data` 再按键名兜底；`stream=True` 跳过 body 解析/附件；响应限长；断言改显式 `raise AssertionError`；`tuple`/`set` 纳入脱敏。

### H15 Allure 附件路径限制可被"项目内敏感文件"绕过 **[已核对]**

`src/utils/allure_attachment.py:143-146、180-186`

`file()` 只校验"在 PROJECT_ROOT 内"，但 `.env`、`environments/.secret_key` 也在项目根内，`attach_file(".env")` 仍可把凭据写进报告；`image()` 对字符串路径完全不校验根目录/大小，可读取任意本地文件并作为图片附件写入报告。

**修法**：默认只允许 `output/`、`logs/` 等显式目录；对 `.env*`、`*secret_key*`、`*.pem` 等直接拒绝；`image()` 复用同一校验与大小上限。

### H16 配置热重载失败会永久污染进程；非 pydantic 错误丢失文件/YAML 细节 **[实测]**

`src/config/settings.py:963-970、792-818`

```python
with self._state_lock:
    self._yaml_loader.clear_cache()
    self._config = None
    self._initialized = False
    self.initialize()          # 失败则 _config 永久为 None
```

`apply_overrides("timeouts.page_load=oops")` 失败后，`_overrides` 仍保留坏值；之后任何 `settings.xxx` 访问都会再次触发同一错误（连 `import logger` 都会失败）。另外 `_summarize_validation_error` 对非 pydantic 异常只返回类名：

```text
FileNotFoundError('base.yaml missing at /x') -> 'FileNotFoundError'
```

`environments/base.yaml` 缺失、YAML 缩进错误时只看到 `配置加载失败: YAMLError`，没有文件名/行号。

**修法**：先在临时对象上构建并校验，成功后再原子替换 `_config`；失败保留旧配置并丢弃本次覆盖；非 pydantic 异常保留 `type: str(e)`（YAML/文件错误不含口令）。

### H17 登录缓存/Tokens 明文落盘且 `.browser_cache` 未 gitignore **[已核对]**

`src/core/cache_utils.py:180-199、582-634`、`.gitignore:7`

`storage_state` 把 cookies/localStorage 原样写入 `.browser_cache/*.json`；token 缓存用默认 `open(..., "w")`，没有 0600/ACL 收紧；`.gitignore` 只忽略 `.token_cache/`，没有 `.browser_cache/`。首次真实登录后 `git add .` 可把会话 cookie 提交。

**修法**：`.gitignore` 加 `.browser_cache/`（及可配置缓存目录）；写文件后 chmod 0600 / 收紧 ACL；token 缓存考虑 keyring/DPAPI 或加密；提供清理命令。

### H18 外部依赖测试"零执行也全绿" **[实测]**

`tests/api/test_example.py:34-40`、`.github/workflows/ci.yml:118-140`

`api_base_url` 在 alpha/beta/prod 三个环境都还是 `*.example.com` 模板域名，模块级 `skipif` 让 **17 条真实 HTTP 断言全部跳过**（本次 `pytest tests/api`：21 passed / 17 skipped）。e2e 只有 3 条，且有浏览器启动失败、TCP 探测失败、百度风控三条独立 skip 通道；CI 没有"至少执行 N 条"的守卫。

**影响**：API 契约与 e2e 链路坏了 CI 也不会红，"绿"不携带信息量。

**修法**：CI 增加一步解析 junitxml，`tests=0` 或 `skipped==tests` 直接 fail；或给外部依赖用例加 `--run-external` 开关，默认 deselected；API 套件用本地 `pytest-httpserver` 起假后端，至少让断言族每次真跑。

### H19 凭据/令牌缓存与日志的次要泄露面

- `pages/mixins/network.py:203、94、236`：`send_request`/`capture_requests`/`get_json` 的 URL 未脱敏（query 里的 token），`NetworkActionError(f"POST {url}...")` 也会进异常链。
- `src/api_client/client.py:128-131`：重试日志直接记录 `exc`。
- `src/core/network_capture.py:688-689`：见 H2。
- `src/logger/core.py:196-226`：`log_security_event` 只按 key 掩码 details，嵌套 dict、`user`/`resource` 原样记录。

**修法**：所有 URL 写日志前走 `mask_sensitive_data`；异常消息不要拼接原始 URL/响应体；details 递归脱敏。

### H20 `ErrorMonitor` 默认注册 dialog 监听却不处理，Playwright 不再自动 dismiss **[已核对]**

`src/monitoring/error_monitor.py:117-125、143-151、222-227`

```python
if not self.auto_accept_dialogs:
    return                      # 监听器已注册，但什么都不做
...
page.on("dialog", self._dialog_handler)   # __init__ 无条件注册
```

Playwright 的自动 dismiss 只在**完全没有 dialog 监听器**时生效；注册了监听器却不 accept/dismiss，弹窗会一直保持打开，后续点击/导航等到超时。`tests/unit/test_error_monitor.py:97-105` 甚至把"默认不 accept"固化成了期望，掩盖了挂起行为（只对"默认不抢 `expect_dialog`"这一半是真的）。

**修法**：默认不注册 dialog 监听器，新增 `monitor_dialogs: bool = False`；若开启监听则必须 accept/dismiss，并在 `expect_dialog` 场景用 `try: dialog.accept() except PlaywrightError: pass` 容忍重复处理。

### H21 `SmartLogin(env=...)` 写出的缓存在同一实例上永远无法复用 **[已核对]**

`src/auth/smart_login.py:61、182、195`、`src/core/cache_utils.py:369-381`

`SmartLogin.env` 只用于缓存路径和 `login_func`；`is_storage_state_valid(cache_path)` 内部比较的是**全局 `settings.env`**，不是实例 `env`。于是 `SmartLogin(env="prod")` 在 `settings.env=beta` 时写入 `u_prod.json`，下次 `load_state()` 立即判无效、备份删除、重新登录；`save_storage_state()` 的 domain/path 也来自全局配置，与实例 env 脱节。

**修法**：`is_storage_state_valid()` 接受显式 `env`/`expected_domain`/`expected_path`，`SmartLogin.load_state()` 传入 `self.env` 及该 env 的 base_url/login_url；或构造函数强制 `settings.env == env` 并明确报错。

### H22 `generate_login_state.py --env` 没有切换 `settings.env`，缓存归属错误环境 **[已核对]**

`scripts/generate_login_state.py:85-90、107、143`、`pages/components/login_page.py:44-48`

脚本只 `load_env_by_name(args.env)`，从不 `settings.apply_overrides(f"env={env}")`/`reload()`；而 `login_page()` 在没有 `login_config[env]`（仓库三个环境都没配）时读取全局 `settings.login_url/base_url`。结果：`settings.env=beta` 时执行 `--env prod` 实际登录 beta，却把 cookie 存成 `*_prod.json`，sidecar 的 env/domain 也来自 beta，脚本仍打印成功；后续 `pytest --env prod` 校验时必然判无效。

**修法**：登录前 `settings.apply_overrides(f"env={env}")`；`login_page()` 支持显式 `login_url`；`save_storage_state()` 后校验 sidecar 的 env 与文件存在再打印成功。

### H23 日志脱敏仍有 header/URL 形状绕过 **[实测]**

`src/logger/masking.py:30-35、46-47、66-73`、`src/logger/core.py:93-101`

本次实测三种常见形态原样保留：

```text
password: 12345678                 → 原样（只有 password= 规则，没有冒号形式）
curl -H 'X-Api-Key: k-12345' ...   → 原样（header 规则要求 key 在行首）
POST /reset/abc123def456/confirm   → 原样（只识别 eyJ... JWT）
```

对应规则：header 正则 `^(...)` 锚定行首；查询规则只有 `api_key=/apikey=`，没有 `x-api-key=`；只有 `token=`，没有 `token:`/`password:`；URL 只识别 JWT。`RequestLogger.log_request()` 还直接记录 `parsed.path`。

**修法**：header 规则去掉行首锚点（改为 `\b(x-api-key|...)`）；补 `key:` 冒号形式；URL path 增加高熵段识别；`RequestLogger` 对 path 先脱敏；把三种形态加入 `test_logger_masking` 的 6 种输入。

### H24 `verify_security_log.py` 在任何平台都无法通过 **[已核对]**

`scripts/verify_security_log.py:17-18、30-40、67-90、102-115`

1. 导入 `logger` 时已创建 `security.log` 的 `FileHandler`（`delay=False`），随后 `unlink()`：Windows 直接 `PermissionError` 返回 False；POSIX 上 handler 继续写已删除 inode，路径不再出现。
2. 即使文件可读，`security.log` 的 handler 用 `SecurityFormatter`，每行有 `时间 级别 [file:func:line]` 前缀，脚本却要求纯 JSON（`line.startswith("202"/"INFO")` 判非法）。
3. 校验的是 `event["password"]`，实际字段在 `event["details"]`。

**修法**：用独立临时 `log_dir`/独立 logger；或先 flush 后按前缀解析 message 再 `json.loads`；改字段路径；补 pytest。

### H25 `SmartLogin` 的无效缓存备份名精确到秒，并发时会直接失败 **[已核对]**

`src/auth/smart_login.py:197-202`

```python
bak_path = cache_path.with_suffix(f".json.bak.{timestamp}")
if bak_path.is_file():
    raise FileExistsError(...)
cache_path.rename(bak_path)
```

xdist 两个 worker 同秒判定同一缓存无效时，第二个进程 `FileExistsError`（或第一个已 rename 后 `FileNotFoundError`），`smart_login()` 捕获后 `stop_browser()`，整个 worker 登录失败；`tests/unit/test_smart_login.py:345-359` 把这个失败固化成期望，而不是修复。且"校验 → rename"没有持同一把锁，可能把另一进程刚写入的有效缓存备份掉。

**修法**：备份名用 `time.time_ns()`/`uuid4().hex`；在 `FileLock(_lock_path(cache_path))` 内完成校验+rename；目标存在时追加序号而不是 raise。

---

## 4. 中危缺陷（P2）

### 4.1 数据层

| 位置 | 问题 |
|---|---|
| `db_helper.py:284-286` | `_session_scope` 复用 `_active_session` 时忽略显式 `db_type/host/database/user`；事务块内写另一个库会静默写进事务库（A3 修复引入的回归）。建议记录连接摘要并校验不一致即抛错。 |
| `db_helper.py:736-751` | `batch_insert_data` 不分块，参数数 = 行数 × 列数；1.1 万行 × 3 列实测 `too many SQL variables`。建议按数据库上限分块，或用 `executemany`。 |
| `db_helper.py:418-430` | engine 缓存键不含 `**kwargs`（connect_timeout/ssl/charset），第二次调用静默复用；SQLite 把被忽略的 user/password 纳入 key，同一内存库可能分裂成两个；`:memory:` 默认每线程一个连接，跨线程表不存在。 |
| `db_helper.py:469-472` 等 | 见 H1；另外 `get_session` 与写方法重复记录同一条异常。 |
| `data_faker.py:34-74` | `random.seed(seed)` 修改全局 RNG，`random_*` 是静态方法；多实例/其他模块消费同一随机流时不可复现，构造器还会改全局随机序列。 |
| `data_faker.py:315-320` | `show_progress=True` 用 `as_completed`（完成序），`False` 用 `gather`（输入序），同一批数据返回顺序不同，按索引映射会错配。 |
| `yaml_cases_loader.py:89-91` | 不校验 group 名类型：YAML 的 `1:` / `true:` / `null:` 会变成 int/bool/None 键，与 `values` 比较时整组静默 skip；错误信息还 `repr` 原始值（可能含口令）。 |
| `data/__init__.py:21-31` | `__all__` 漏了 `batch_insert_data`，`from data import batch_insert_data` 失败。 |
| `yaml_cases_loader.py:185` | `__main__` 路径 `test_data/login_page.yaml` 不存在（实际在 `test_data/test_cases/`）。 |

### 4.2 页面层

| 位置 | 问题 |
|---|---|
| `table_helper.py:59-61` | 表头解析 `page.locator(f"{row_selector} th")`；`row_selector` 为 `#table tbody tr` 时匹配不到，回落到**全页** `th`，可能拿别的表的列号。 |
| `table_helper.py:96-110` | `label` 解析失败时静默回落整行过滤；条件键与表头文案不一致（`name` vs `姓名`）时会误命中备注列，点错按钮。 |
| `table_helper.py:238-246` | `verify_row_exists` 等 `visible`；行存在但隐藏（加载中/折叠）返回 `False`，"记录已删除"断言假通过。应用 `attached`，可见性单独断言。 |
| `interaction.py:60-83` + `:125-136` | `auto_accept_dialogs()` 与 `expect_dialog()` 同时注册时都会 `accept()`，第二次处理抛错；`accept_dialog`/`dismiss_dialog` 的 once handler 不保存不移除，可能串联到下一个弹窗。 |
| `interaction.py:212-217` | `save_storage_state()` 返回 `target`（可能相对路径），docstring 说"绝对路径"。 |
| `navigation.py:81-90` | `wait_for_url` 仍把字符串直接交给 Playwright（glob 全匹配），与 `wait_for_response` 的子串语义不一致；见 4.2 下一行的 `?` 问题。 |
| `pages/support.py:102-104` | `_to_url_predicate` 只要字符串含 `?` 就走 `fnmatch` 全匹配；`"/api/login?x=1"` 匹配真实 URL 返回 **False**（实测）。`fnmatch` 在 Windows 还会做大小写规范化。 |
| `navigation.py:104-124` | `wait_for_response()` 本身不触发动作，先 click 后等待会漏掉已到达的响应；公开 API 没有强制"先监听、后动作"。 |
| `media.py:33-47` | `screenshot_on_failure()` 没有 `_require_page`；`frame_context` 内 `self.page` 是 `Frame`（无 `screenshot`），异常被 `save_failure_screenshot` 吞掉并返回 None，失败现场静默丢失。 |
| `elements.py:467-479` | `is_disabled()` 缺元素返回 `False`（`is_checked` 已抛 `ElementNotFoundError`）；`assert not is_disabled(...)` 在元素缺失时假通过。 |
| `pages/host.py:28-132` | `PageHost` 只是注解 + 具体 fallback 方法，不是 ABC/Protocol；只组合部分 Mixin 的页面对象仍会在运行期 `AttributeError`/`NotImplementedError`，与 README"能被静态检查发现"不符。 |
| `navigation.py:141-143`、`elements.py:244-247` | `scroll_to()`/`focus()` 没有共享查找+动作的总预算（与 README 的"总预算"口径不一致）。 |
| `errors.py:10-13` | `FrameNotFoundError` 不继承 `PageActionError`，与其余异常层级不一致。 |

### 4.3 core / 截图 / 视觉

| 位置 | 问题 |
|---|---|
| `screenshot.py:837-853` | `cleanup_screenshots(keep_latest=0)` 走 `files[:-0]` = 空列表，**一个都不删**（作者在 `cleanup_directory` 修过同一 bug，这里没修）；默认参数会删除目录内全部 png/jpg。 |
| `screenshot.py:66-83、212-222` | 截图格式/质量/超时读顶层 `screenshot_format`/`screenshot_quality`，但 `VisualConfig` 只有 `screenshot_dir`；`AUTOTEST_VISUAL__SCREENSHOT_FORMAT=jpeg` 被接受却无效（实测 `settings.get("screenshot_format") is None`）。 |
| `screenshot.py:578-580、613` | 自动文件名时间戳只到毫秒，`add_timestamp=False` 用固定名，`write_bytes` 普通覆盖；xdist 下同毫秒/同名会互相覆盖；`_sanitize_filename` 不处理 Windows 保留名（CON/PRN/…）。 |
| `visual_validator.py:129-131` | `threshold or settings.visual_threshold` 把 `threshold=0.0` 吞成 0.92；`algorithm` 参数从读配置（`settings.visual.algorithm` 零消费）。 |
| `visual_validator.py:508-515` | `pass_rate` 用 `passed/(total-skipped)`；1 通过 + 99 skip 仍是 100%，缺基线越多报告越好看。建议另给 `coverage_rate=passed/total`。 |
| `network_capture.py:455-571` | 只等待 `expect_response` 匹配到的第一个响应，`final_delay=0` 后立即 detach；action 返回后才到的慢响应仍会丢，"没有 5xx"断言继续假通过。 |
| `network_capture.py:375-418` | 显式响应按 `(url, method)` 顺序回填 body，轮询/重复提交时可能把 B 的 body 挂到 A 的条目；`_build_entry_from_response` 用当前时间做 `timestamp` 也会打乱排序。 |
| `cache_utils.py:483、607、684、705` | `FileLock` 未传 timeout（默认 -1 无限等待）；持锁进程卡住时所有 worker 一起挂死。 |
| `browser_launcher.py:140-145` | `except Exception` 把所有启动异常都当"二进制缺失"，最后统一报"请执行 playwright install"；参数拼错/协议错误被误诊。`BrowserConfig` 也没有 `executable_path`。 |

### 4.4 日志 / 监控

| 位置 | 问题 |
|---|---|
| `formatters.py:30-75` | `SecurityFormatter.format` 原地修改 `record.msg/args/module/filename`，恢复只在正常路径（`super().format` 抛错时 module/filename 不恢复）；所有 handler 共享同一 record 时副作用外溢。 |
| `formatters.py:150-188` | `JSONFormatter` 不输出 `record.extra`/自定义字段，结构化日志丢失业务上下文；`makeLogRecord` 浅拷贝后对 `safe_record` 的处理不会清理原 record。 |
| `logger/core.py:196-226` | `log_security_event` 只按 key 掩码 details，嵌套值、`user`/`resource` 不脱敏；`log_step` 记录异常原文。 |
| `logger/handlers.py:226-250` | `cleanup(force=False)` 只递减引用计数，但 `_configure()` 关闭旧 handler 时不调用 cleanup，`_handlers` 会保留已关闭对象；生产路径 `_refcount` 恒为 1，"引用计数"名不副实。 |
| `logger/lazy.py:140-142、157-165` | `_configure()` 无条件 `addFilter` 且从不清空 `logger.filters`；每次 `reconfigure()` 过滤链翻倍，`total_logs`/审计指标按 filter 数重复计数。 |
| `logger/lazy.py:73-82` | `_configure()` 先关旧 handler、最后才加 filter；`create_handler` 失败时 logger 可能"有 handler 但无脱敏"或被 `suppress` 吞成无 handler，故障不可见。 |
| `logger/handlers.py:72-98` | 轮转失败只 warning：`TimedRotatingFileHandler.doRollover()` 已 close stream 后 rename 失败，`stream=None`/`rolloverAt` 未推进，冲突期间每条日志都被丢弃（docstring 说"只丢当前记录"）。 |
| `logger/masking.py:176-199` | `mask_dict_values` 只按 key 脱敏，非敏感 key 的 string value 原样返回；`Referer: ...?sessionid=abc`、`Location`、list 里的 `password=...` 都不遮（`pages/mixins/network.py:88` 正用它处理请求头）。 |
| `logger/helpers.py:29-33`、`logger/core.py:64-89` | 调用者位置缓存被 `contextlib.__enter__` 的行号污染，多个 `log_duration` 都指向首个调用点；`RequestLogger` 的 skip 集合不含 `logger` 包，业务位置恒为 `core.py`。 |
| `logger/core.py` | 公开导出 `RequestLogger`/`log_step`/`log_performance` 等，仓内除 `log_security_event` 外无消费方，覆盖率 23%，属于"文档化但未验证"的 API。 |

### 4.5 测试 / 工程

| 位置 | 问题 |
|---|---|
| `tests/unit/test_base_page.py:245` | `assert "closed" in repr(x) or "BasePage" in repr(x)`：后半句恒真（`<BasePage url=<closed>>` 含类名），closed 分支没测。 |
| `tests/unit/test_credentials.py:39-52` | 声称锁住 P0，但没测 `default_credentials()`，且 `decrypt_value` 被 mock；该函数在整套测试中从未真正执行。 |
| `tests/unit/test_cache_utils.py:30-41` | autouse fixture 直接 `os.environ.pop` 所有 `BETA_*/PROD_*/TEST_*`，前后各删一次，不保存不恢复；本地跑完单测凭据就没了。 |
| `tests/api/conftest.py:62-63` | 登录 401/403 转 `pytest.skip`：凭据过期/权限错误不会红。 |
| `tests/api/conftest.py:109-112` | `authenticated_client` 全仓零引用；`db` fixture 也零引用，A3 的事务装配从未被真实用例验证。 |
| `tests/api/conftest.py:90-97` | token 缓存 key 只有用户名，见 H4。 |
| `tests/unit/test_smart_login.py:345-359` | 把"备份名冲突就 `FileExistsError`"固化成期望，等于把 H25 的并发缺陷写进契约。 |
| `tests/unit/test_error_monitor.py:97-105` | 断言默认不 accept dialog，掩盖了 H20 的挂起问题（未覆盖"监听器存在时 Playwright 不自动 dismiss"）。 |
| `tests/unit/test_logger_masking.py` | 只测行首 header 与 JWT；非行首 `X-Api-Key`、`password:`、URL path token、`logger.info("password=%s", ...)` 均无覆盖（C6/H23 因此未被拦住）。 |
| `tests/unit/test_logger_handlers.py:200-226` | 轮转失败测试直接 monkeypatch `doRollover` 抛异常，没有复现"stream 已关闭"的真实状态（4.4）。 |
| `scripts/log_monitor.py`、`scripts/verify_security_log.py` | 两个脚本零测试引用；`verify_security_log.py` 在任何平台都无法通过（H24）。 |
| `.github/workflows/ci.yml:96-100` | 覆盖率无 `--cov-fail-under`，下降 10 个点也绿；CI 只跑 `-m "not ... db"`，而全仓没有 `mark.db`。 |
| `pyproject.toml:132-133` | `"tests/**" = ["S101","B011"]` 但 `S` 规则集未启用，S101 无效；`[[tool.mypy.overrides]]` 的 `tests.*` 是 unused section。 |
| `git status` | `.github/`、`.pre-commit-config.yaml`、`requirements.lock`、`pages/mixins/`、`pages/host.py`、`pages/errors.py`、`pages/support.py`、`docs/code-review-2026-12-03.md` 仍是未跟踪状态；不提交则 CI/门禁根本不存在。 |
| `README.md:53` | 教 `pip install -r requirements.lock`，而 lock 文件头明写"用 `-c` 不是 `-r`"；README 的 CI 示例仍是 `checkout@v3`/`upload-artifact@v3`，与真实 workflow 不一致。 |
| `README.md:416` | 与 C1 矛盾：排障表说 `.env` 的 `PASSWORD` 有效（"只从 `.env` 原始值读取"），实际被清空。 |

---

## 5. 上一轮修复复核

| 项 | 结论 | 依据 |
|---|---|---|
| A1 密钥轮换原子化 | **主流程已修**：旧钥先固化、内存重加密、逐字段自校验、失败恢复；但残留 C3/H7（引号/超长、权限、并发、扫描范围） | `key_rotator.py:99-148` |
| A2 `generate_key_file` 覆盖保护 | **已修**：存在性检查 + `force` 备份 + `os.replace` | `secrets_manager.py:395-422` |
| A3 `transaction()` 回滚 | **核心已修**：同一 `_active_session` + 真回滚；但连接参数被忽略（4.1），fixture 零引用 | `db_helper.py:234-286`、`tests/unit/test_db_helper.py:537-592` |
| A4 登录成功判定 | **部分修复**：恒真 glob 已移除；仍以"离开登录页"为成功（H6） | `cache_utils.py:531-578` |
| A5 脱敏（含堆栈） | **部分修复，且有回归**：Bearer/sessionid/X-Api-Key/JSON 裸值/堆栈等行首形态已覆盖；但 C6 使 `password=%s` 记录丢失并泄露 args，H23 仍有冒号/行中 header/URL path 绕过，`mask_dict_values` 不遮 value | `logger/masking.py`、`filters.py:58-113` |
| A6 SIGINT 劫持 | **已修**：只留 `atexit` | `logger/handlers.py:259-265` |
| A7 env 类型感知 | **本体已修**：`str` 字段保留原文、子配置守卫、校验错误不拼 `input_value`；但同批改动引入 C1/H16 | `settings.py:517-524、563-628` |
| A8 `json=` 双传 | **已修**：别名映射 + 未知参数拒绝；`json=None` 时仍会误抛"只能传一个" | `client.py:98-104`、`test_api_client_offline.py:121-154` |
| A9 `--env` 默认 None | **已修**；但 restrictions 门禁让 `--env prod` 不可用（C2） | `tests/conftest.py:100` |
| B1 登录封装 | **已修**：校验结果、透传 env、`login_config` 生效、无登录地址报错 | `login_page.py` |
| B2 smart_login | **部分修复**：env 透传、load_state 先校验；装饰器 ENC/3s 超时（H3）、实例 env 与全局 env 不一致导致缓存永不命中（H21）、备份并发失败（H25）仍在 | `smart_login.py:64、244、355-374` |
| B3 缓存串号 | **未修复**：`_sanitize_key` 仍是有损清洗；`SmartLogin.load_state()` 调 `is_storage_state_valid(cache_path)` 未传 `username`，调用方省略 username 时 sidecar 校验不生效 | `cache_utils.py:133、354`、`smart_login.py:195` |
| B4 token 配置/环境 | **未完全修复**：key 仍无 env；`token_cache_dir`/`token_max_age` 仍非模型字段（`settings.get` 返回 None，实测） | `cache_utils.py:110-124`、`settings.py` |
| B5 ScopeMismatch | **已修**：function scope + AST 测试 | `tests/api/conftest.py:74`、`test_fixture_scopes.py` |
| B6 SQL 条件 | **只修了一半**：SET/WHERE 参数隔离已修；恒真式仍可绕过（C5） | `db_helper.py:611-625、143-155` |
| B7 table_helper | **部分修复**：重试范围、click 不重试、异常传播；列解析/隐藏行仍有问题（4.2） | `table_helper.py` |
| B8 中文路径 | **已修**：`np.fromfile + cv2.imdecode` 实测可读；写盘用 `tofile` | `visual_validator.py:48-85` |
| B9 视觉判定 | **已修**：缺基线 skipped、尺寸不一致 failed、`data_range=255` | `visual_validator.py:220-268、328` |
| B10 网络捕获 | **部分修复**：窗口起点/auto_attach/binary_mime/异常路径；慢响应仍会丢（4.3） | `network_capture.py:455-571` |
| B11 截图链路 | **主问题已修**：WEBP 移除、元数据前置、运行期读目录；配置键错位/命名冲突仍在 | `screenshot.py` |
| B12 strict mode | **已修**：`text()/text_content()/attribute()` 取 `.first` | `elements.py:350-407` |
| base_page 拆分 | **结构成立，契约未闭环**：1716 → 182 行、API 兼容、无循环导入；但 `PageHost` 只是注解+具体 fallback，不是 ABC/Protocol，frame 内 `screenshot_on_failure`/`current_url` 未守卫（4.2） | `base_page.py`、`host.py` |
| B13 pathspec 依赖 | **已修**：声明 + 惰性导入 + 子进程测试 | `pyproject.toml:44` |
| B14 死配置 | **大部分已接线**：structured/colors/restrictions/EnvLoader.load；`visual.algorithm`、`resource_cleanup.timeout`、`token_cache_dir` 等仍无消费 | 见 4.3/4.5 |
| B15 日志轮转 | **已修**：按 max_bytes 选 handler、error.log 读 backupCount、去掉 `%(exc_info)s`、worker 后缀 | `lazy.py`、`handlers.py` |

---

## 6. 架构与工程观察

1. **体量与边界**：`core/screenshot.py`（1148 行）、`data/db_helper.py`（981 行）、`config/settings.py`（1039 行）、`core/cache_utils.py`（950 行）仍是巨型文件；`pages` 已按 Mixin 拆分，`base_page.py` 缩到 182 行且 API 兼容，这一步有效，但 `PageHost` 契约仍是"文档约定"（见 4.2）。
2. **隐式契约**：`PageHost` 未声明 `fill/type/select_option/check/press` 等 ElementActions 方法，且 fallback 是具体方法而非抽象方法，"宿主需组合哪些 Mixin"仍靠约定；只组合部分 Mixin 的页面对象在运行期才会暴露。建议把 `PageHost` 改为 `Protocol`/ABC，或在 `__init_subclass__` 校验必需 Mixin。
3. **命名空间**：`src/` 下 `config/logger/core/data/security/monitoring/auth/api_client/utils` 是极通用的顶层包名，安装到 site-packages 后与第三方同名即冲突；`from config import settings` 且 `config/__init__.py:15` 把 `settings` 实例绑定为包属性，导致 `import config.settings as m` 得到实例而不是模块（本次探针实际踩到）。
4. **重复实现**：两套登录缓存已收敛到 `cache_utils`（`login_cache` 是薄层），三套失败截图已收敛；但 `APIClient._mask_sensitive_strings`、`pages.support._mask_payload`、`network_capture` 各自实现脱敏，规则口径已经出现分叉（H14）。
5. **死代码/无消费 API**：`utils/file_utils.py` 的 `compute_file_hash`/`find_files`/`parse_gitignore` 无外部调用（仅测试）；`core/network_capture.py` 的装饰器 API、`RequestLogger`/`log_step` 等无仓内消费；`table_helper` 多数方法只经 `BasePage.table_helper` 间接可达。它们扩大维护面，也让"文档承诺"与"实际使用"继续漂移。
6. **依赖与锁**：第三方 import 已全部在 `pyproject.toml` 声明（本次复核未发现遗漏）；但 `requirements.lock` 只作 `-c` 约束，README 仍教 `-r`；`pytest` 在 pyproject 是 `>=7.4`，lock 是 9.0.2，本地与 CI 可能不是同一版本。
7. **仓库卫生**：`.claude/CLAUDE.md`、`docs/superpowers/`、`browser-extension/`、`src/logger/.trae/specs/` 仍在版本库；`test_data/visual/diff/diff_quick_shot.png` 是生成产物；`.claude/CLAUDE.md.bak` 这类备份文件被跟踪。

---

## 7. 修复路线建议

### 批次 A：止血（半天内，都是小改动）

1. 删除 `settings.py:62`；补 `.env` 裸名回归测试（C1）。
2. restrictions 检查改 `pytest_collection_finish` 或 `trylast`；补 `--env prod -m "not e2e"` 用例（C2）。
3. `key_rotator` 剥引号判定 + 拒绝"含 `ENC[` 却未匹配"的行；`_atomic_write` 加 `chmod 0600`；备份名加 uuid；`.gitignore` 补 `*.secret_key.bak.*`/`key_backups/`（C3/H7）。
4. `process_env_file` 先剥引号再判密文；保留注释；原子写（C4）。
5. `_validate_condition` 增加 `NOT FALSE`/`NULL IS NULL`/`>=` 自比较/`IN`/反引号/括号列名的拒绝；把这些形式写入测试（C5）。
6. 日志 filter 改为"先 `getMessage()` 再脱敏 `msg`，并清空 `args`"；补 `password=%s` 回归（C6）。
7. APIClient：tuple 脱敏、Bearer 预脱敏顺序、`stream=True` 跳过 body、重试日志脱敏（H14）。
8. `@network_capture` 挂附件前脱敏（H2）。
9. `@smart_login_decorator` 改用 `default_credentials()`；超时读 `settings.login_timeout`；`SmartLogin.load_state()` 传 username/env（H3/H21）。
10. `ErrorMonitor` 默认不注册 dialog 监听（或注册即处理），避免弹窗挂死（H20）；`generate_login_state.py` 登录前切 `settings.env`（H22）。

### 批次 B：本周期内

- DB 异常日志脱敏；`batch_insert_data` 分块；事务连接参数校验（H1/4.1）。
- token 缓存 key 哈希 + 元数据校验；浏览器缓存 username 必传、env 清洗；FileLock 超时（H4/H5）。
- 登录成功判定改为"认证 cookie / selector / 探针"（H6）。
- `SecretsManager` 生产 CI 不再降级；`SecretStr` 默认全掩码（H8）。
- `load_secure_dotenv` 对密文字段强制覆盖（H9）。
- YAML merge 语义修复；数据驱动缺文件/组改 UsageError（H10/H12）。
- e2e `_test_failed` 覆盖 setup/teardown（H11）。
- Allure 附件目录白名单 + 敏感文件拒绝（H15）。
- `config.reload` 原子替换；错误摘要保留文件/YAML 细节（H16）。
- `.browser_cache` gitignore + 缓存文件 0600（H17）。
- 脱敏补冒号/行中 header/URL path；`mask_dict_values` 递归字符串；`RequestLogger` 路径脱敏（H23/4.4）。
- `verify_security_log.py` 改用独立临时日志目录并解析前缀；`log_monitor` 扫描轮转文件（H24/4.4）。
- `SmartLogin` 备份名 uuid + 持锁 rename；`PageHost` 改 Protocol 或显式校验宿主组合（H25/4.2）。

### 批次 C：结构性

- 按 AST/白名单重写 SQL 条件校验（不再堆正则）。
- 统一脱敏实现（去掉 APIClient/network_capture 各自的副本）。
- 拆分 `screenshot.py`/`db_helper.py`/`settings.py`；`PageHost` 补全或改 Protocol。
- 顶层包加 `autotest.` 前缀（按用户意见可暂缓）。
- 清理死代码与仓库工具目录；CI 覆盖率阈值 + 外部用例执行守卫；把 CI/pre-commit/lock 纳入提交。

---

## 8. 附录：复现命令

```powershell
# C1：.env 裸凭据
python -c "import sys; sys.path.insert(0,'src'); from config import settings; import sys as s; \
print('username', settings.get('username')); print('password', bool(settings.get('password')))"

# C2：prod restrictions 误杀
python -m pytest --env prod --collect-only -q -m "not e2e"

# C3/C4：带引号 ENC
python -c "import sys; sys.path.insert(0,'src'); from security.env_encryptor import process_env_file; \
open('t.env','w').write('PASSWORD=\"ENC[AAAA]\"'); process_env_file('t.env','out.env')"

# C5：恒真式
python -c "import sys; sys.path.insert(0,'src'); from data.db_helper import DatabaseHelper; \
[DatabaseHelper._validate_condition(c, {'id':1}) for c in ['NOT FALSE','NULL IS NULL','TRUE IS TRUE']]"

# H14：Bearer 预脱敏
python -c "import sys; sys.path.insert(0,'src'); from api_client.client import APIClient; \
print(APIClient._mask_sensitive_strings('Request failed: Authorization: Bearer opaque-token'))"

# H10：YAML merge
python -c "import sys,tempfile; sys.path.insert(0,'src'); from data.yaml_cases_loader import load_yaml_file; \
p=tempfile.mktemp(suffix='.yaml'); open(p,'w').write('d: &d {a: 1}\nc: {<<: *d, a: 2}'); load_yaml_file(__import__('pathlib').Path(p))"
```

---

## 9. 说明与限制

- 本报告基于当前工作区（含未提交改动）；`HEAD` 的代码与测试结果可能不同。
- 涉及真实浏览器时序（登录跳转、dialog 双处理、慢响应 detach）、POSIX 权限（0644）、Windows 保留名的结论已标注"待验证/已核对"，建议在 Linux CI 与真实浏览器上各补一次回归。
- 上一轮报告 `docs/code-review-2026-12-03.md` 的"已完成"结论仍可参考，但其中 B3/B4/B6/B7/B10 应视为"部分完成"。

---

## 10. 修复记录（2026-12-04 晚）

已按批次完成以下修复，并补了对应回归测试（新增 `tests/unit/test_e2e_conftest.py` 与各文件内新用例）：

### P0 / 安全 / 正确性

| 项 | 修复内容 | 位置 |
|---|---|---|
| C1 | 删除 `_DOTENV_VALUES = {}`；`USERNAME` 回读 `.env`，`PASSWORD` 等按 `os.environ` 优先级读取 | `config/settings.py` |
| C2 | restrictions 检查改 `trylast`，在 `-m/-k/--deselect` 之后执行；`--env prod -m "not e2e"` 收集 exit 0 | `tests/conftest.py` |
| C3 | 轮换支持引号包裹的 `ENC[...]`、去掉 1024 字节误判；无法解析的 `ENC[` 行整体中止；跨进程 FileLock；备份名加随机后缀；POSIX 保持 0600 | `security/key_rotator.py` |
| C4 | `process_env_file` 先剥引号再判密文，保留行内注释，输出原子写 + 0600 | `security/env_encryptor.py` |
| C5 | 恒真式补 `NOT FALSE`/`NULL IS NULL`/`TRUE IS TRUE`/`id >= id`/`1 IN (1)`/反引号/括号列名；`1=2` 仍拒绝；事务内连接参数不一致直接报错 | `data/db_helper.py` |
| C6 | 日志 filter 改为「先 `getMessage()` 渲染，再整串脱敏，清空 args」，`password=%s` 不再丢日志/泄露 args | `logger/filters.py` |

### 高危

- **H1**：DB 异常只记录异常类型/错误码，不再把 SQL 与 `[parameters: (...)]` 写日志。
- **H2**：`@network_capture` 附件先 `mask_structure()` 递归脱敏。
- **H3/H21/H25**：装饰器改用 `default_credentials()`；`SmartLogin` 超时读配置；`load_state` 传 username/env；备份名 uuid；关闭旧 page/context；`stop_browser` 清除密码。
- **H4/H5**：token payload 写入并校验 username/env（旧缓存失效）；缓存 env 参与文件名清洗；`is_storage_state_valid(..., env=...)`；`SmartLogin` 不再用全局 env 校验实例缓存。
- **H6**：登录成功排除 `/mfa`、`/verify`、`/captcha`、`/error`、`/403` 等认证挑战/错误页。
- **H7**：轮换全程 FileLock；`_atomic_write` 保持权限；备份默认落到已忽略的 `backups/key_backups`；`.gitignore` 补 `*.secret_key.bak.*`、`.secret_key.lock`、`.browser_cache/`。
- **H8**：`SecretsManager` 生产环境不再因 `CI=true` 降级；`SecretStr.mask()` 默认全掩码。
- **H9**：`load_secure_dotenv()` 在当前值仍是 `ENC[...]` 时用解密值替换，默认路径改项目根。
- **H10**：YAML `<<` 合并语义修复（显式键可覆盖 merge，多 merge 先出现者优先）。
- **H11**：e2e `_test_failed` 覆盖 setup/call/teardown。
- **H12**：YAML 文件/组缺失、字段缺失、过滤后无有效用例改为收集期 `UsageError`。
- **H13**：`UNSAFE_BARE_NAMES` 拆出 `OS_COLLIDING_BARE_NAMES`，CI 注入的 `PASSWORD`/`OAUTH_*` 生效；系统撞名仍只认 `.env`。
- **H14**：APIClient tuple/set/字符串递归脱敏；Bearer 预脱敏顺序修正；`stream=True` 不消费 body；只重试 Timeout/ConnectionError（证书错误不重试）；断言改显式 `raise`；响应限长；`json=`/`json_data` 只传一个的边界修正；base_url 拼接。
- **H15**：Allure 附件拒绝项目内 `.env`/`secret_key`/证书类文件；`image()` 复用路径与大小校验。
- **H16**：配置 reload 先在局部构建、成功才替换；失败回滚覆盖；非 pydantic 错误保留文件/YAML 信息。
- **H17**：缓存文件 POSIX 0600；`.browser_cache/` 加入 `.gitignore`。
- **H18**：CI 新增 `scripts/check_junit.py`，全 skip/0 用例时失败。
- **H20**：`ErrorMonitor` 默认不注册 dialog 监听（`monitor_dialogs=False`）；开启监听时必定 accept/dismiss，避免弹窗挂死。
- **H22**：`generate_login_state.py` 登录前 `settings.apply_overrides(f"env=...")`。
- **H23/H24**：脱敏补冒号/行中 header/URL path token；`verify_security_log.py` 改为读新增日志、解析前缀 JSON，不再删除被 handler 占用的文件。
- **H25**：见 H3/H21。

### 中危（本次一并修）

`_to_url_predicate` 不再把查询串 `?` 当通配符且用 `fncasecase`；`is_disabled` 缺元素抛 `ElementNotFoundError`；e2e 失败判定；截图 `cleanup_screenshots(keep_latest=0)`；`visual.algorithm`/`threshold=0`/截图格式配置接线；DB 批量插入分块、engine 缓存键纳入连接选项；`mask_dict_values` 递归字符串；`log_security_event` details 递归脱敏；`RequestLogger` URL path 脱敏；`config.reload` 异常包装。

### 第二轮修复（继续修复）

| 项 | 修复内容 | 位置 |
|---|---|---|
| 类型门禁 | 清零 `tests/scripts` 的 23 个 mypy 错误（fake Page 用 `cast`、`lastindex` 判空、`Literal[False]`、`_closed` 走 `cast(Any, ...)`），CI 的 mypy 门禁扩大到 `src pages tests scripts` | `tests/**`、`scripts/log_monitor.py`、`ci.yml` |
| 日志轮转 | 轮转失败后 stream 可能已被 `doRollover()` 关闭；新增 `_recover_stream()` 重开并补写当前记录，避免一次 rename 失败后日志永久静默；同一错误仍去重 | `logger/handlers.py` |
| 截图命名 | 时间戳后追加 6 位随机后缀，解决同毫秒/xdist 并发覆盖；清洗 Windows 保留名（CON/NUL/COM1…）与尾部点 | `core/screenshot.py` |
| data_faker | `random_*` 改为实例方法并走 `random.Random(seed)`，不再污染全局 RNG；新增 `reseed()`；`batch_generate_async` 用下标回填，`as_completed` 完成顺序不再打乱结果顺序 | `data/data_faker.py` |
| 网络捕获 | `capture()` 新增 `settle_timeout`（默认 1000ms）在动作后 drain 在途响应；显式响应优先按 `response.request` 对象身份配对，同 URL+Method 多次调用不再串 body | `core/network_capture.py` |
| 覆盖率 | CI 增加 `--cov-fail-under=60`；`pyproject.toml` 增加 coverage 配置，本地与 CI 同口径（当前 67%） | `ci.yml`、`pyproject.toml` |
| 宿主契约 | 未改 ABC/Protocol（会破坏只组合部分 Mixin 的子类与测试）；新增回归测试锁定“缺 Mixin 时抛 `NotImplementedError("宿主未组合 FrameMixin…")`”而非 `AttributeError` | `tests/unit/test_page_support.py` |
| 浏览器启动 | 参数/协议类错误（`Unknown argument`、`Protocol error`、`TypeError` 等）不再当作“二进制缺失”静默回退，直接报明确错误；新增 `browser.channel` / `browser.executable_path` 配置，显式二进制优先且不再猜 channel | `core/browser_launcher.py`、`config/settings.py`、`environments/base.yaml` |
| URL 等待 | `wait_for_url()` 改用 `_to_url_predicate`：字符串默认子串、含 `*` 时 glob，与 `wait_for_response` 语义统一 | `pages/mixins/navigation.py` |
| 动作预算 | `focus()` / `scroll_to()` 的 Playwright 调用改为使用“查找后的剩余预算”，不再额外叠加默认 30s | `pages/mixins/elements.py`、`pages/mixins/navigation.py` |
| 日志格式化 | `SecurityFormatter` 改为在 `LogRecord` 副本上格式化，不再原地改共享 record；`JSONFormatter` 输出 `extra` 业务字段并按 key/值脱敏 | `logger/formatters.py` |
| 调用点定位 | `_get_caller_info` 缓存键改用业务帧（原先用 `contextlib.__enter__` 行号，所有 `log_duration` 都指向第一次调用点）；`RequestLogger` 的跳过集合改为精确模块前缀匹配（原用子串，`test_logger_helpers` 也被当成 `logger` 包跳过） | `logger/helpers.py`、`logger/core.py` |
| 日志监控脚本 | `log_monitor.py` 扫描轮转文件（`.log.1` / `.log.2026-12-04`）；安全模式改为“剔除已脱敏字段”而不是整行跳过，同一行的裸 token 不再漏报；补 3 个回归测试 | `scripts/log_monitor.py` |
| 测试/文档 | 环境已显式启用时，登录 401/403 从 `skip` 改为 `fail`；`test_cache_utils` 的环境变量清理改用 `monkeypatch` 自动恢复；README 的 lock 安装改 `-c`、CI 示例升级到 v4/v5；`src/data/README.md` 的 `utils.data` 导入改为实际存在的 `data` 包 | `tests/api/conftest.py`、`tests/unit/test_cache_utils.py`、`README.md`、`src/data/README.md` |
| 工程清理 | 删除无效的 `S101` 忽略；新增 `scripts/__init__.py`，修复 `log_monitor` 被同时当作 `log_monitor` / `scripts.log_monitor` 的 mypy 重复模块错误 | `pyproject.toml`、`scripts/__init__.py` |
| handler 注册表 | `LazyLogger._configure/cleanup` close 旧 handler 后调用 `HandlerFactory.forget()`，注册表不再持有已关闭对象 | `logger/handlers.py`、`logger/lazy.py` |
| 视觉汇总 | `validate_directory()` 新增 `coverage_rate = passed/total`，缺基线不再把通过率刷成 100%，日志同时打印两个比率 | `core/visual_validator.py` |
| 缓存锁 | `FileLock` 统一 `timeout=30`（原来默认 -1 无限等待），持锁进程卡死时不再拖死全部 worker | `core/cache_utils.py` |
| 表头解析 | `#table tbody tr` 这类行选择器不再回落到全页 `th`：先沿首行向上找最近 table，全页仅一个 table 时才用它，多 table 直接放弃列名解析并告警 | `core/table_helper.py` |
| 行存在语义 | `verify_row_exists()`/`count_matching_rows()` 改用 `state="attached"`：行隐藏（加载中/折叠）不再被误判为不存在 | `core/table_helper.py` |
| 弹窗 / 登录态 | `expect_dialog()` 期间临时摘掉 `auto_accept_dialogs()` 常驻 handler，结束恢复，避免同一 dialog 被 accept 两次；一次性 handler 改为可清理/覆盖；`save_storage_state()` 返回绝对路径 | `pages/mixins/interaction.py` |

### 仍未完成 / 保留

- `PageHost` 仍是注解 + fallback，没有改成 ABC/Protocol：13 个 Mixin 的依赖集合不同，一刀切抽象方法会让 `_Host(ElementActionsMixin)` 这类部分组合不可实例化；当前用 fallback 明确报错，并已加回归测试。见 4.2。
- `wait_for_response` 不传 `trigger_action` 时仍是“调用方必须先监听后动作”；这是 API 语义而非实现 bug，文档已注明，推荐统一用 `trigger_action`。
- `config.settings` 以包属性遮蔽同名子模块的问题未动（改动会破坏 `from config import settings` 的现有习惯）。
- CI/pre-commit/lock/`pages/mixins` 等文件仍未纳入 git，需要提交后才生效。
- `pytest --env prod` 执行单测仍会失败于“生产禁止生成密钥”和 `--env` 默认值断言，属于策略冲突，不是收集期门禁问题。

### 验证结果（当前工作区）

```text
ruff check .                  → All checks passed
ruff format --check .         → 116 files already formatted
mypy src pages tests scripts  → Success: no issues found in 116 source files
pytest                        → 514 passed, 18 skipped
coverage（CI 同口径）          → TOTAL 68%，--cov-fail-under=60 通过
pytest --env prod --collect-only -m "not e2e" → 529/532 collected (3 deselected), exit 0
python scripts/verify_security_log.py → SUCCESS（JSON、password/token 均掩码）
```


