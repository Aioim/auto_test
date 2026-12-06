# 全量代码审视报告

> 审视对象：`E:\Code\auto_test`（Playwright + pytest 自动化框架）
> 审视时间：2026-12-03
> 范围：`src/`、`pages/`、`tests/`、`scripts/`、`environments/`、工程配置与文档，共 75 个 Python 文件 / 16,808 行
> 状态标记：**[实测]** = 本次实际运行复现；**[已核对]** = 逐行读码或核对第三方库签名确认；**[推断]** = 由代码结构推导、未单独复现

---

## 0. 摘要

### 0.1 一句话结论

框架骨架完整、注释密度罕见地高，但存在一种**系统性偏差：注释与文档承诺的能力，实现里并没有兑现**。本次共定位 **9 条阻断级**、**13 条高危**、**18 条中危**问题，其中 5 条会导致"测试假通过"、3 条会导致"数据不可逆损坏"、4 条会导致"凭据泄露或框架起不来"。

### 0.2 现状面板

| 指标 | 数值 | 判断 |
|---|---|---|
| `ruff check` | 0 issues | 优秀 |
| `ruff format --check` | 69 个文件待格式化 | 未刷基线，且 pre-commit 会一次性重排 |
| `mypy src pages` | **241 errors / 20 files**（base_page 149） | 未清理 |
| 测试 | **159 passed / 18 skipped / 25.6s** | 绿，但 18 个 skip 里藏着一个必挂的 fixture |
| 覆盖率（src+pages） | **43%**（5,958 行 / 3,402 行未覆盖） | 关键路径多处 0–20% |
| 宽泛异常捕获 | `except Exception` 出现 **120 次** | 防御过度，掩盖真实错误 |
| 公共定义无外部调用 | screenshot 29/34、data_faker 31/34、table_helper 8/9 | 大块死代码 |

### 0.3 最该先修的 8 条

| ID | 问题 | 后果 |
|---|---|---|
| A1 | 密钥轮换先覆盖新密钥、再"用旧密钥"解密 | 换钥后所有 `ENC[...]` 永久不可解，且报告"成功" |
| A3 | `transaction()` 回滚不到真实写入 | 测试数据永久落库 |
| A4 | 登录成功判定是恒真式 | 未登录状态被写入缓存，后续用例在假登录态下跑 |
| A5 | 脱敏正则漏 `Bearer`/`sessionid`/`X-Api-Key`/数字/null，异常堆栈完全不脱敏 | token、会话 cookie 进日志与 Allure 报告 |
| A6 | logger 劫持 SIGINT | Ctrl+C 无法中断测试，且顺手 close 掉日志 handler |
| A7 | 环境变量把纯数字强转 int | 数字口令/数字选择器直接让框架启动失败，报错还带 `input_value` |
| A8 | `APIClient.post(..., json=...)` 双传关键字 | `TypeError`，且被 `except Exception` 转成 skip |
| A9 | `--env` 的 argparse 默认值压过 `AUTOTEST_ENV` | README 宣传的环境变量切换实际无效 |

### 0.4 分项评分

| 维度 | 分数 | 依据 |
|---|---|---|
| 架构组织 | 6/10 | Mixin 拆分思路对，但 1586 行单文件 + 隐式契约 |
| 内部一致性 | 5/10 | 三套失败截图、两套登录缓存、两套 URL 匹配语义 |
| 安全边界 | 4/10 | 有密钥管理、脱敏、SecretStr，但边界处全部漏 |
| 测试有效性 | 5/10 | 用例数够，假通过模式多，高风险模块近零覆盖 |
| 工程化 | 6/10 | CI/pre-commit/lock 都有，但半数门禁是 `|| true` 或阻塞不可用 |
| 文档准确度 | 5/10 | 文档量 2.9k 行 > 代码注释，但多处与实现脱节 |

---

## 1. 审视方法与证据

### 1.1 执行过的检查

```
pytest -q --cov=src --cov=pages --cov-report=term-missing   → 159 passed, 18 skipped, 43%
ruff check . --statistics                                   → All checks passed
ruff format --check .                                       → 69 files would be reformatted
mypy src pages                                              → 241 errors / 20 files
pip check                                                   → No broken requirements
```

### 1.2 本次实际复现的实验

| # | 实验 | 结果 |
|---|---|---|
| 1 | `glob_to_regex_pattern("https://dev.example.com**")` vs `https://dev.example.com/login` | **匹配**（A4 的直接证据） |
| 2 | `APIClient.post("/login", json={...})`（假 session） | `TypeError: got multiple values for keyword argument 'json'` |
| 3 | `Download.save_as` 签名 | `-> None`（`pages/base_page.py:948` 却标注 `-> str`） |
| 4 | `cv2.imwrite("视觉_基线.png")` | 返回 `True`，实际写出的文件名是 `瑙嗚_鍩虹嚎.png`（GBK 误解码）；`cv2.imread` 读 Python 原生写入的中文名文件返回 `None` |
| 5 | `AUTOTEST_DATABASE__PASSWORD=12345678` + `AUTOTEST_BROWSER=chromium` | `RuntimeError: 配置加载失败: 3 validation errors` |
| 6 | `mask_sensitive_data` 对 6 种常见凭据格式 | `Bearer` / `sessionid=` / `X-Api-Key:` / 数字口令 / URL 路径 token 全部 **LEAKED** |
| 7 | `AUTOTEST_ENV=prod` 下跑 pytest，断言 `settings.env` | 实际为 **`beta`** |

---

## 2. 阻断级缺陷（P0）

### A1 密钥轮换顺序错误：换钥后旧密文永久不可解 **[已核对]**

`src/security/key_rotator.py:85-99` → `:143-158` → `:256-262`

```python
new_key = self._generate_new_key(dry_run)     # 90：已经把新密钥写进 .secret_key
env_results = self._reencrypt_env_files(...)  # 95：此刻才去"用旧密钥解密"
...
if self._old_fernet is None:
    with open(self.current_key_path, 'rb') as f:   # 260：读到的是刚写入的新密钥
```

后果链条：
1. `_decrypt_with_old_key()` 对每个字段抛 `InvalidToken`；
2. `:233-235` 捕获后只 `warning`，把**旧密文原样保留**；
3. `_verify_new_key()`（`:280-291`）只验证"新密钥能自加解密"，因此照样打印成功；
4. `_rollback_on_failure()`（`:319-324`）是 `TODO: 实现回滚逻辑`。

最终状态：密钥已换、密文仍是旧密钥 → `.env` 里所有 `ENC[...]` 永久不可解，且备份密钥 `backup_path` 从未被接回 `_old_fernet`。

**修法**：`备份 → Fernet(old) 加载 → 生成新密钥 → 逐文件重加密(tmpx + os.replace) → 逐字段用新钥验证 → 全成才落盘`；任一步失败整体中止并回滚。在回滚实现前，`rotate()` 应直接 `raise NotImplementedError`。

### A2 密钥生成无条件覆盖已有密钥 **[已核对]**

`src/security/secrets_manager.py:378-391`

```python
key = Fernet.generate_key()
key_path = Path(filepath) if filepath else SecurityConfig.KEY_FILE
...
temp_path.rename(key_path)     # 直接覆盖，无 exists 检查、无备份
```

任何一次"修复密钥"的误操作 = 全部历史密文作废，且输出只有一行 `✓ Encryption key generated`。

**修法**：`if key_path.exists() and not force: raise FileExistsError`；`--force` 时先写 `.bak.<ts>`；生成前做一次"现有密钥能否解开示例密文"的健康检查并打印影响面。

### A3 `transaction()` 的回滚保护是假的 **[已核对]**

`src/data/db_helper.py:225-244` 与 `:470`

`transaction()` 自己 `sessionmaker(bind=engine)()` 生成一个 session 并 `yield`；但 `insert_data/update_data/delete_data/batch_insert_data` 内部各自 `with self.get_session(...)`（另一条连接）且 `get_session` 在 `yield` 后**立即 commit**（`:389-391`）。

于是 `tests/api/conftest.py:136` 的 `with db_helper.transaction(): yield db_helper` 回滚的是一个空 session —— 测试写入的数据真实落库，与 docstring"测试默认不污染数据库"相反。该 fixture 目前零个用例引用，所以从未被验证。

**修法**：把 session 显式传给所有写方法（`insert_data(..., session=session)`），或 `transaction()` 改为 `engine.connect()` + 外层事务并让 helper 复用同一 connection；做不到就删掉 `transaction()`，不要保留假保证。

### A4 登录成功判定是恒真式，未认证状态会被写入缓存 **[已核对 + 实测]**

`src/core/cache_utils.py:150-153`

```python
base_url = getattr(settings, "base_url", "")
page.wait_for_url(f"{base_url}**", timeout=timeout)
```

`settings.login_success_selector` 默认为 `None`（`src/config/settings.py:338`），所以永远走这一支。Playwright 的 glob 里 `**` 匹配任意字符（含 `/`），实测 `https://dev.example.com**` 命中 `https://dev.example.com/login`；`base_url` 为空时表达式退化为 `**`，匹配一切。

因此 `wait_for_login_success()` **立即返回**：密码错误、验证码页、跳转未完成都算"登录成功"。上游 `pages/components/login_page.py:53` 也只 `click()` 后直接 `return`，不校验结果。`smart_login.py:229` / `scripts/generate_login_state.py:85` 随后 `save_state()` 把未认证 cookie 写进缓存。

**修法**：selector 为空时等待"离开登录页"的可判条件（`wait_for_url(predicate)` 且断言 `login` 不在 URL，或等认证 cookie 出现，或调 `/api/me` 探针）；宁可超时失败，也不要直接返回。

### A5 脱敏边界大面积失效 **[已核对 + 实测]**

`src/logger/masking.py:23-63`、`src/logger/filters.py:35-52`

实测 6 种输入，4 种原样输出：

```
LEAKED  'Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc.def'
LEAKED  'GET /api?sessionid=abc123&jsessionid=zzz'
LEAKED  'X-Api-Key: k-12345'
LEAKED  '{"password": 12345678}'
LEAKED  'POST /reset/eyJhbGciOiJIUzI1NiJ9/confirm'
MASKED  'Cookie: sessionid=abc123; csrftoken=******'   ← 只遮了 csrftoken，sessionid 仍明文
```

原因：`_PATTERNS` 只覆盖"JSON 引号值"和 `key=value` 两种形态；header 风格、裸数字、URL 路径段全不在射程内。

更严重的是 **异常堆栈完全不脱敏**：`SensitiveDataFilter` 只改 `record.msg/args`，而 `exc_text` 是 `Formatter.format()` 内部 `formatException()` 生成、晚于所有 filter。`raise ValueError(f"login failed: {password}")` 会原样落到 `logs/error.log`。

**修法**：补 `Bearer <token>`、`(?i)(sessionid|jsessionid|phpsessid)=...`、`(?i)(x-api-key|cookie):.*`、允许裸数字的 JSON 规则；在 filter 里预先 `record.exc_text = mask(formatException(...))`。

### A6 logger 劫持 SIGINT/SIGTERM **[已核对]**

`src/logger/handlers.py:141-146`

```python
atexit.register(lambda: HandlerFactory.cleanup(force=True))
signal.signal(signal.SIGTERM, lambda s, f: HandlerFactory.cleanup(force=True))
signal.signal(signal.SIGINT,  lambda s, f: HandlerFactory.cleanup(force=True))
```

`import logger` 即生效（所有进程默认中招）。Ctrl+C 不再抛 `KeyboardInterrupt`（pytest 无法中断），而且 handler 里把**正在被 logger 引用**的文件 handler 全部 `close()`，之后任何 `logger.info` 都写向已关闭流 → `--- Logging error --- I/O operation on closed file`，日志从此刻起全丢。

**修法**：删掉两个 `signal` 注册，只留 `atexit`；必须处理 SIGTERM 时用 `raise SystemExit(128+signum)`，清理只 flush 不 close。

### A7 环境变量把纯数字强转 int，打进 `str` 字段直接启动崩溃 **[实测]**

`src/config/settings.py:491-499`

```python
try: return int(text)
except ValueError: pass
try: return float(text)
```

pydantic v2 不再把 `int` 宽松转 `str`，于是：

```
AUTOTEST_DATABASE__PASSWORD=12345678  → ValidationError: database.password Input should be a valid string
AUTOTEST_LOG__LOG_LEVEL=10            → ValidationError: log.log_level Input should be a valid string
AUTOTEST_BROWSER=chromium             → ValidationError: browser Input should be a valid dictionary
```

最后一条是另一个洞：`from_env()` 的**前缀分支没有子配置守卫**（`settings.py:438-441`），而裸名分支有（`:462`），两条路径行为不一致。

叠加 `settings.py:647` 的 `raise RuntimeError(f"配置加载失败: {e}")`，pydantic 的 `input_value=...` 会把**口令原文**打进 traceback/CI 日志。

**修法**：按目标字段类型解码（`str` 字段一律保留原文），或先 `yaml.safe_load` 再按 `field.annotation` 决定；前缀分支同样判 `_is_sub_config`；`RuntimeError` 不拼接原始校验消息，细节写脱敏日志。

### A8 `APIClient` 的 `json=` 双传关键字 **[实测]**

`src/api_client/client.py:89` 与 `:156`

`request()` 的形参叫 `json_data`，调用方按 requests 习惯写 `post(url, json={...})` 时 `json` 落进 `**kwargs` → `call_kwargs` → `_request_impl(**kwargs)` → `self.session.request(..., json=json_data, **kwargs)` → `TypeError`。该异常不是 `RequestException`，重试与错误处理全部绕过。

`tests/api/conftest.py:57` 正是这种写法，只是整模块被 skip 掩盖。

**修法**：`if "json" in kwargs: json_data = kwargs.pop("json")`；并对剩余未知 kwarg 做白名单校验，避免静默双传。

### A9 `--env` 的默认值压过 `AUTOTEST_ENV` **[实测]**

`tests/conftest.py:62` 与 `:133-136`

```python
default=os.getenv("ENV", "beta"),          # argparse 默认 "beta"
...
env = config.getoption("--env", default=None)
if env: settings.apply_overrides(f"env={env}")   # 非 None → 永远执行
```

`apply_overrides` 的优先级高于 `AUTOTEST_ENV`（`settings.py:597`）。实测：`AUTOTEST_ENV=prod pytest` 内部 `settings.env == "beta"`。README 里宣传的环境变量切换在 pytest 下完全无效。

**修法**：`--env` 默认给 `None`，只有用户显式传参时才 `apply_overrides`。

---

## 3. 高危（P1）

### B1 登录封装层四处失效

| 位置 | 问题 |
|---|---|
| `pages/components/login_page.py:53-54` | `click()` 后直接返回，不校验结果，成功与否都 `return None` |
| `pages/components/login_page.py:19` | `login_config` 在任何 `environments/*.yaml` 里都不存在 → `env` 参数是装饰品（`settings.login_url` 也无人读） |
| `pages/components/login_page.py:12` | `**kwargs` 收下后完全丢弃，调用方传的 timeout/remember_me 静默无效 |
| `pages/components/login_page.py:20` | `settings.base_url` 默认空串 → `goto("/login")` 抛 `Cannot navigate to invalid URL`；`startswith` 前缀判断会把 `/login-help` 误判为登录页 |

### B2 `smart_login` 的环境与凭据链路 **[已核对]**

- `:227` `self.login_func(self.page, self.username, self._password)` —— 不传 `env`，`login_page` 的默认值恒为 `"beta"`；`SmartLogin(env="prod")` 只在缓存文件名上生效，登录选择器仍用 beta。
- `:337-338` 装饰器直接 `getattr(settings, "username"/"password")`，绕过 `security.credentials.default_credentials()` 的 `ENC[...]` 解密 → **把密文填进密码框**，且密文可能被前端埋点/失败截图带进报告。
- `:229` 硬编码 `DEFAULT_LOGIN_SUCCESS_TIMEOUT = 3000`，覆盖了可配置的 `login_timeout`（默认 10000）。
- `:202-206` 无效缓存备份名精确到秒，`FileExistsError` 被 `smart_login()` 包成 `RuntimeError` 并 `stop_browser()` —— 同秒并发登录会把整次登录搞挂（xdist 下可复现）。

### B3 缓存文件名「删字符」式清洗 → 账号串号 **[已核对]**

`src/core/cache_utils.py:76-77`

```python
safe_username = "".join(c for c in username if c.isalnum() or c in "._-")
filename = f"{safe_username}_{env}.json"
```

有损映射：`user@corp.com` → `usercorp.com`，与真实用户 `usercorp.com` 撞同一文件；`user+1` 与 `user1` 同理；空用户名退化为 `_beta.json`。A 账号的 cookie 会被 B 账号当成自己的登录态加载。

**修法**：`sha256(username)[:16]` 或 `urllib.parse.quote(username, safe="")`，空 key 显式抛错。

### B4 token 缓存与环境、TTL 配置全脱钩 **[已核对]**

`src/core/login_cache.py:23-25`、`:55-97`

`token_cache_dir` / `token_max_age` **不是 `AppConfig` 字段**，`getattr` 永远拿到默认值 —— `AUTOTEST_TOKEN_CACHE_DIR`、`--override token_max_age=...` 全部无效，TTL 恒为 3600。缓存键只有用户名、没有 env，`pytest --env prod` 会复用 beta 的 token（随后 401，再被 A8/B10 的 skip 掩盖）。

### B5 `auth_token_session` 的 ScopeMismatch **[已核对]**

`tests/api/conftest.py:73-77`：`scope="session"` 依赖 `api_client`（`function`）与 `user_credentials`（`function`）→ pytest 直接抛 `ScopeMismatch`，所有用 `auth_token` 的用例在 setup 就 error。目前被模块级 skipif 掩盖。

### B6 SQL 条件校验可被常量绕过 + 更新参数互相覆盖 **[已核对]**

`src/data/db_helper.py:151-188`：`condition="1 = 1"` / `"TRUE"` / `"id = id"` 全部通过"禁止无条件 DELETE"的校验 —— 而 `tests/unit/test_db_helper.py:338-344` 正是靠 `1 = 1` 删全表，等于把绕过固化成了测试。

`:510-511`：`params = {**data, **(condition_params or {})}` —— 同名键时条件参数覆盖 SET 值，`update_data(..., {"id": 9}, "id = :id", {"id": 1})` 实际执行 `SET id = 1 ... WHERE id = 1`。

### B7 `table_helper` 既假通过又重复点击 **[已核对]**

- `:200-205` `verify_row_exists` 用 `except Exception` 把页面已关闭、选择器非法、strict 冲突全部折叠成 `False` → "记录已删除"类断言在页面没加载时也通过。
- `:21` `RETRYABLE_EXCEPTIONS = (PlaywrightTimeoutError, PlaywrightError)`，后者是基类；`click_row_action` 对 click 超时也重试，删除/提交按钮会被点两次。
- `:72-74` 多条件过滤只用 `value`，`label` 仅参与日志 → `{"name": "张三", "dept": "测试部"}` 退化成整行 AND，备注列含"测试部"的无关行会被命中并点错按钮。

### B8 OpenCV 中文路径：视觉用例在 Windows 上必挂 **[实测]**

`src/core/visual_validator.py:164`、`:368`

```
imwrite(cn_path) → 返回 True，实际写出 "瑙嗚_鍩虹嚎.png"
imread(中文名文件) → None（WARN: can't open/read file）
```

而截图文件名默认**保留中文**（`pages/base_page.py:92` 的 `_safe_filename`、`tests/unit/test_base_page.py:206-212` 明确断言保留中日韩字符）。所以中文命名的视觉断言会稳定得到"无法读取测试图像"。

**修法**：统一 `cv2.imdecode(np.fromfile(path, np.uint8), ...)` / `cv2.imencode(...)[1].tofile(path)`，并检查返回值。

### B9 视觉判定三处系统性偏差 **[已核对]**

| 位置 | 问题 |
|---|---|
| `visual_validator.py:161` | 缺基线返回 `similarity=0.0`，与"真的不一致"结构相同 → 首次运行/新用例必红，排查方向被误导 |
| `visual_validator.py:176-179` | 尺寸不一致时 `cv2.resize` 拉伸后再比对，**把"尺寸回归"这种最该抓的差异抹平** |
| `visual_validator.py:232/255/286` | `data_range` 取自图像自身极值而非固定 255，同一阈值在不同截图上含义不同，深色小图恒假失败 |

### B10 网络捕获：窗口起点清空、监听器泄漏、死参数 **[已核对]**

- `network_capture.py:432` `capture()` 第一行 `_clear_data()`，把 attach 期间已记录的请求抹掉；随后到达的响应因 `request not in self._requests` 被整条丢弃 → 慢接口既无请求也无响应，"没有 5xx"断言假通过。
- `pages/base_page.py:892-907` 每次 `network_capture()` 都新建实例（`auto_attach=True`）且无调用方 `detach()` → 每用一次多两个监听器、`_requests` 无界增长。
- `network_capture.py:93-96` 构造函数存了 `self.binary_mime_types`，`:158-163` 却读类常量 → 传参完全无效。
- `network_capture.py:493-499` 手动 `cm.__exit__(None, None, None)`：Playwright 的 sync context manager 在 `exc_val` 为空时**阻塞等事件**，异常路径不会取消 future，失败用例会先卡满超时再抛原异常。

### B11 截图链路 **[已核对]**

- `:47` `ScreenshotFormat.WEBP` —— Playwright 只支持 `png/jpeg`，选 webp 必被 driver 拒绝；连带 quality 分支、`.webp` 附件分支全是死代码。
- `:527-543` 文件已 `write_bytes` 之后才构造元数据（`page.title()`、`page.viewport_size["width"]`）→ `no_viewport` 上下文或页面已关闭时抛错，进入外层 `except` 把**刚写好的失败现场删掉**。
- `:148` `DEFAULT_SCREENSHOT_DIR = getattr(settings, ...)` 是导入期快照，`--env` 切换后不跟随（正是 `cache_utils` 当年修过的同一个坑）。

### B12 `get_first_result_title()` 必挂 **[已核对]**

`pages/baidu_page.py:70-72` → `pages/base_page.py:423-430`

`text()` 用 `find()`，而 `find()` 只对 `locator.first` 等待、**返回全量 Locator**（`:211`），随后 `locator.inner_text()` 在命中多个元素时抛 `strict mode violation`。`first_result_title` 是「所有结果标题」的组合选择器，真实结果页必有多条 → 方法稳定失败。e2e 因百度风控 skip，从未暴露。

### B13 `pathspec` 是未声明的运行时硬依赖 **[已核对]**

`src/utils/file_utils.py:8` `import pathspec`，而 `pyproject.toml` 的 `dependencies` 里没有它（仅 `requirements.lock` 有，且是 mypy 的传递依赖）。链路：`core/__init__` → `network_capture` → `from utils import attach_json` → `utils/__init__` → `file_utils`。裸 `pip install -e .` 的环境里 `import core` 直接 `ModuleNotFoundError`，而 `attach_*` 根本用不到 pathspec。

### B14 死配置：写了、文档承诺了，但无人读 **[已核对：逐个 grep]**

| 配置 | 声称的能力 | 实际 |
|---|---|---|
| `log.structured` | JSON 结构化日志 | `JSONFormatter` 全仓无引用 |
| `log.enable_colors` | 彩色控制台 | `ColoredFormatter` 无引用 |
| `log.perf_max_bytes` / `enable_emergency_response` | 性能日志轮转 / 应急响应 | 只有定义 |
| `resource_cleanup.timeout` | 清理超时 | 无消费 |
| `visual.algorithm` | 切换比较算法 | 只认构造参数 |
| `environments/prod.yaml` `restrictions.*` | "禁止 UI 测试" | **零消费**，`pytest --env prod tests/e2e` 照跑 |
| `EnvLoader.load()` | CI/容器自动 headless、自动 allure 目录 | 只在自己的 `__main__` 和单测里调用 |
| `appConfig.login_url` | 登录地址 | `login_page` 拼的是 `base_url + /login` |

### B15 日志多进程与格式 **[已核对]**

- `lazy.py:87-98`：主日志用 `TimedRotatingFileHandler`（`max_bytes` 对它无效，与 `base.yaml` 的注释不符）；`error.log` 的 `backupCount` 写死 5，忽略配置里的 7。
- `error.log` 的 fmt 含 `%(exc_info)s`，无异常时输出 `EXCEPTION: None`，有异常时先打元组 repr 再打堆栈（`logs/error.log` 里可见）。
- 仓库装了 `pytest-xdist`，多 worker 同写三个文件、Windows 上 rename 轮转会 `WinError 32`；全仓无 `QueueHandler`/`concurrent-log-handler`。

---

## 4. 中危（P2）

### 4.1 页面对象层

| 位置 | 问题 |
|---|---|
| `base_page.py:205-212` | `find()` 的"指数退避重试"是死代码：首次尝试吃满全部预算，超时后 `remaining_ms<=0` 直接 break，`retries`/`backoff_factor` 全无效，异常消息却写"尝试 N 次" |
| `base_page.py:280-291` | `find` 用完整 timeout 后 `click` 再拿一份完整 timeout，单次点击最坏 2× 预算；`fill/type/check/select_option` 等十余处同写 |
| `base_page.py:948-950` | `download_file_to()` 标注 `-> str`，实际 `save_as()` 返回 `None`；日志打印 `File saved to: None` |
| `base_page.py:963` | `send_request` 把请求体原样写 debug 日志（同文件 `capture_requests` 已对 headers 脱敏，这里没有） |
| `base_page.py:866-868` | `capture_requests` 的 `post_data` 未脱敏，密码/token 常在这里 |
| `base_page.py:481-486` | `is_checked()` 元素不存在返回 `False` —— 与刚修好的 `is_disabled` 同一类假通过，未同步修 |
| `base_page.py:750` vs `:829` | 同一个 `str` URL 匹配器：`wait_for_response` 是子串匹配，`get_api_response` 透传给 Playwright 是 glob 全匹配 |
| `base_page.py:781-791` | 嵌套 `frame_context` 时 `self.page` 已是 `Frame`，`.frame()`/`.frames` 不存在 → `AttributeError` 而非承诺的 `FrameContextUnsupportedError`；`title/wait_for_url/stop_auto_dialogs` 也没 `_require_page` |
| `base_page.py:1526-1531` | `__init__` 无条件用 YAML 覆盖实例的 `DEFAULT_TIMEOUT`，子类自定义值静默失效 |
| `base_page.py:1460-1467` | `local_storage()` docstring 说"写入返回原值"，实现返回 `None` |
| `base_page.py:1083` | `expect_dialog` 用裸 `assert` 做框架校验（`python -O` 下失效） |
| `pages/components/__init__.py:12` | `from ...login_page import login_page` 把包属性从模块重绑成函数，`import pages.components.login_page as m` 拿到函数 |

### 4.2 核心模块

| 位置 | 问题 |
|---|---|
| `cache_utils.py:170-175` | 写缓存持锁、读缓存完全不持锁；Windows 上并发读者会让 `os.replace` 报 `PermissionError`；写完未 fsync |
| `cache_utils.py:113-124` | 校验只看"cookie 名 + 是否过期"：不看 domain/path/账号，`.browser_cache` 无 TTL 兜底；session cookie（`expires=-1`）永远有效 |
| `table_helper.py:72-74` | 多条件过滤忽略 `label`（见 B7） |
| `data_faker.py:32-58` | 无 seed 入口，`random` 与 `Faker` 两套 RNG 并存 → 数据不可复现 |
| `data_faker.py:68-90` | 不做唯一性约束，批量造数必撞唯一键 |
| `data_faker.py:240-249` | `batch_generate_async` 的"并发"是假的：任务体内唯一 await 是 `sleep(0)` |
| `yaml_cases_loader.py:55-59` | PyYAML 静默覆盖重复 group 键，整组用例无声消失 |
| `db_helper.py:295-298` | sqlite 缺 `database` 时静默退化成 `:memory:`，与缓存键 `default` 不一致 → 两个不同的内存库 |
| `db_helper.py:351` | engine 缓存键不含 user/password → 换账号/轮换密码后仍用旧凭据 |
| `db_helper.py:637-709` | `get_connection` 是死代码，`sqlite3.connect` 默认 `check_same_thread=True` 与 engine 路径语义相反 |
| `db_helper.py:857-877` | 模块级 `get_session` 声明返回 `Session`，实际是 `@contextmanager` 的上下文管理器 |
| `error_monitor.py:128/142/197` | 无条件注册 dialog 监听并**全部 accept**，会先于 `BasePage.expect_dialog` 处理，`confirm()` 恒 true、`prompt()` 恒空 |
| `error_monitor.py:266-318` | `check_errors` 无消费游标，旧错误每轮都让 `has_any_error=True`；每次重置标志都重新截图，目录无上限 |
| `allure_attachment.py:42-44` | 兜底里再调 `allure.attach`，二次失败会把"挂附件失败"升级成用例失败 |
| `allure_attachment.py:117-141` | 接受任意路径、无根目录约束、无大小上限 → `attach_file("../../.env")` 可把凭据塞进 CI 报告 |
| `file_utils.py:131-156` | 整个模块无调用方；`find_files` 先递归 `.venv` 再过滤 |

### 4.3 配置与日志

| 位置 | 问题 |
|---|---|
| `settings.py:396-406` | `_assign` 遇路径冲突静默丢值（`AUTOTEST_BROWSER` 与 `AUTOTEST_BROWSER__HEADLESS` 并存时丢一半） |
| `settings.py:697` | `apply_overrides` 每次清空历史覆盖，第二次调用把 `--env` 悄悄回滚 |
| `settings.py:268-281` + `:619-621` | 两处"兼容别名"条件恒假：写 `level:` / `logging:` 会被静默吞掉且不告警 |
| `settings.py:447/452-458` | `API_SECRET_KEY` 等别名绕过 `UNSAFE_BARE_NAMES`；而 `USERNAME` 反而优先取 `.env` 而非真实环境变量，与 `.env.example` 的说明矛盾 |
| `settings.py:647` | `RuntimeError(f"...: {e}")` 带上 pydantic 的 `input_value`，口令进 traceback |
| `logger/diagnose.py:12` | 又写了一处 `LogConfig = settings.log` 快照；`verify_api_logging()` 检查的 `api.log` 从不被写入 |
| `logger/handlers.py:111` | `_refcount` 只增不减，`cleanup(force=False)` 永远清不掉 |
| `logger/filters.py` + `metrics.py` | `filtered_logs` 对每条日志 +1（并未真过滤）；审计 filter 用子串匹配，`shipping`/`passed` 都算密码泄露尝试 |

---

## 5. 架构与工程

### 5.1 布局与体量

- **混合布局**：`src/` 下 9 个扁平顶层包（`config`/`logger`/`core`/…）由 `pythonpath` 拼进来，`pages/` 又在根目录。装到 site-packages 后 `config`、`core` 是极通用的名字，与任何第三方包同名即冲突。
- **巨型文件**：`pages/base_page.py` 1586、`core/screenshot.py` 1041、`data/db_helper.py` 903、`config/settings.py` 849、`core/network_capture.py` 635。
- **Mixin 隐式契约**：13 个 Mixin 互相依赖未声明的属性（`resolve`/`click`/`evaluate`/`_frame_depth`/`DEFAULT_TIMEOUT`），只在 `BasePage.__init__` 里赋值；任何页面对象只组合 2–3 个 Mixin 就会运行期 `AttributeError`，静态检查抓不到。

### 5.2 重复实现（同一件事写了 2–3 遍）

| 能力 | 实现 | 差异 |
|---|---|---|
| 失败截图 | `core/screenshot.py:972`、`base_page.py:1187`、`screenshot.py:556` | 目录、文件名规则、是否挂 Allure 各不相同 |
| 登录缓存 | `cache_utils.py`、`login_cache.py` | 两套锁、两套目录、两套 TTL 语义 |
| 网络捕获 | `core/network_capture.py`、`base_page.capture_requests` | 一套完整一套轻量，URL 匹配语义还不同 |
| 断言 | `AssertionMixin`、`ExpectMixin` | 四个方法近乎逐字重复 |
| 附件类型映射 | `utils/allure_attachment.py:16-31`、`screenshot.py:831-861` | 后者把前者抄了一遍 |

### 5.3 死代码（脚本统计，仅计"外部零引用"）

```
core/screenshot.py      34 个公共定义中 29 个无外部调用
core/table_helper.py     9 个中 8 个（整个模块只有 BasePage.table_helper 懒加载）
data/data_faker.py      34 个中 31 个（模块只在 __main__ 里用）
utils/file_utils.py      6 个中 2 个，且整模块无调用方
```

另有 `db_helper.get_connection`、`settings._DOTENV_KEYS`、`HandlerFactory.__logger_initialized__`、`DatabaseHelper._sessions`、`network_capture` 装饰器整段等确认无消费方。

### 5.4 依赖与锁

- `pathspec` 未声明（见 B13）。
- `requirements.lock` 头部自称"只锁运行期、不含 dev 工具链"，实际含 `ruff`/`mypy`/`loguru`/`win32_setctime`，却**缺** `scikit-image`、`pytest-html`；CI 也从不 `pip install -r` 它。
- extras 与 CI 不一致：CI 装 `.[dev,db]`，本地视觉栈在 `.[visual]`。

### 5.5 CI 与 pre-commit

| 问题 | 证据 |
|---|---|
| 三个门禁里两个永远放行 | `ci.yml:57` `ruff format --check . \|\| true`（实测 69 个文件不过）、`:63` `mypy src pages \|\| true`（241 errors） |
| e2e job 恒绿 | `base.yaml headless: false` + ubuntu 无 display + `pytest.skip` → 0 个用例执行，退出码 0 |
| pre-commit 的 mypy 是阻塞式 | 241 个既有错误，改任何 `src/pages` 文件都无法提交，只能 `--no-verify`（连带跳过 ruff） |
| pre-commit 版 Python 不存在 | `default_language_version: python3.11`，本机 `where python3.11` 为空 |
| ruff 版本三处不一致 | `pyproject:76` `ruff>=0.4.0`、pre-commit `v0.17.6`、CI 装最新 |
| 无效 per-file-ignore | `tests/** = ["S101","B011"]`，但 `S` 规则集根本没启用 |

### 5.6 文档漂移

- README 排障命令写 `cat output/logs/*.log`，实际在 `logs/`（`LogConfig.log_dir = PROJECT_ROOT/"logs"`）。
- README 链接 `LICENSE`，仓库无此文件。
- README 说 `AUTOTEST_ENABLE_NETWORK_TRACING` 默认 `false`，`base.yaml:73` 是 `true`。
- `env_loader.py` 里 `AUTOTEST_WORKER_COUNT`、`PRESERVE_CONTEXT_ON_FAILURE`、`CUSTOM_CA_BUNDLE`、`CI_ENVIRONMENT` 均无人读。
- 各包 README 合计约 2.9k 行（`src/data/README.md` 564 行、`src/security/README.md` 474 行…），描述的多为未接线能力。

### 5.7 仓库卫生

`browser-extension/`（独立 MV3 项目，~2.5k 行规划文档）、`docs/superpowers/`（7 份计划/规格）、`.claude/`、`.gstack/`、`.workbuddy/`、`src/logger/.trae/specs/`、根目录 `__pycache__/` 与 `.idea/` 混在仓库里；`.gitignore` 已忽略 `.gstack/.workbuddy/.trae*`，但 `.claude/CLAUDE.md`、`docs/superpowers/` 是 tracked。

---

## 6. 测试体系

### 6.1 覆盖分布（低覆盖 + 高风险 = 优先补）

| 模块 | 覆盖率 | 风险 |
|---|---|---|
| `core/table_helper.py` | **0%** | 4 个假通过缺陷全无拦截 |
| `security/env_encryptor.py` | **9%** | 加解密真实路径从未执行（测试里 mock 掉了） |
| `core/network_capture.py` | **13%** | 捕获窗口/监听器问题 |
| `logger/helpers.py` | 13% | — |
| `core/visual_validator.py` | **19%** | 中文路径/尺寸/阈值三类误判 |
| `core/screenshot.py` | **21%** | webp、元数据回滚 |
| `logger/core.py` | 23% | — |
| `api_client/client.py` | **27%** | 重试/脱敏/断言全未验证 |
| `security/*` | 9–36% | 密钥轮换、轮换回滚、`.env` 解析 |
| `auth/smart_login.py` | **30%** | 真 bug 最密集的模块 |
| `pages/base_page.py` | 48% | 700 行未覆盖 |
| `data/db_helper.py` | 65% | 事务语义未被验证 |

13 个文件因完整覆盖被跳过（含 `pages/components/login_page.py` 100%），但那是因为测试用 `FakeSettings`/`FakePage` 把真实装配绕开了。

### 6.2 假通过模式（比"没测"更危险）

| 位置 | 模式 |
|---|---|
| `tests/unit/test_base_page.py:238` | `assert "closed" in repr(x) or "BasePage" in repr(x)` —— 后半句恒真，closed 分支等于没测 |
| `tests/api/test_example.py:144/151/189/216` | `if expected_fields:` / `if schema_validation:` —— YAML 不填断言就整段跳过，`api_user_cases.yaml` 里 8/11 条没填 |
| `tests/unit/test_credentials.py:48` | mock 掉 `decrypt_value`，恰好绕过"解密失败不得把密文当明文"这个最危险的分支 |
| `tests/unit/test_lazy_logger.py:101-120` | 预填缓存再断言能读到缓存，`get()` 的创建路径没测 |
| `tests/unit/test_db_helper.py:338-344` | 用 `1 = 1` 删全表，把 B6 的绕过固化成期望 |
| `tests/unit/test_cache_utils.py:266-278` | monkeypatch 出一个"有 `token_cache_dir` 属性"的假 settings，掩盖了真实 `AppConfig` 没有该字段 |

### 6.3 skip 掩盖

- `tests/api/conftest.py:61-62`：登录 401/403 转 `pytest.skip` → 凭据过期/权限错误不会红。
- `tests/conftest.py:278-305`：YAML 文件/分组/字段缺失只 warning + skip → 数据驱动类整体消失仍全绿。
- `tests/api/conftest.py:73-77`：ScopeMismatch 被 skip 掩盖（B5）。

### 6.4 测试自身副作用

`tests/unit/test_cache_utils.py:24-36` 的 autouse fixture 直接 `os.environ.pop` 所有 `BETA_*/PROD_*/TEST_*`，**不保存不恢复** → 本地用这些变量跑 e2e 的人，跑完单测凭据就没了。

---

## 7. 修复路线

### 批次 A：止血（约 0.5–1 天，都是小改动、收益最高）

| # | 动作 | 位置 |
|---|---|---|
| 1 | 删掉 SIGINT/SIGTERM 注册 | `logger/handlers.py:141-146`（-4 行） |
| 2 | 登录判定改为"离开登录页 + 可选 selector"，无信号时抛错 | `core/cache_utils.py:150-153` |
| 3 | `login_page` 提交后校验 + 透传 `env` + 删 `**kwargs` + `base_url` 空时报错 | `pages/components/login_page.py` |
| 4 | 轮换顺序修正，回滚未实现前 `raise NotImplementedError` | `security/key_rotator.py:85-99` |
| 5 | `generate_key_file` 加存在性检查与备份 | `security/secrets_manager.py:378-391` |
| 6 | 脱敏补 `Bearer`/`sessionid`/`x-api-key`/裸数字；filter 里预置 `exc_text` | `logger/masking.py`、`logger/filters.py` |
| 7 | `_parse_env_value` 类型感知 + 前缀分支子配置守卫 + 不在异常里拼 `input_value` | `config/settings.py:438-441/491-499/647` |
| 8 | `--env` 默认 `None` | `tests/conftest.py:62` |
| 9 | `json` → `json_data` 映射 + 未知 kwarg 校验 | `api_client/client.py:89` |
| 10 | `auth_token_session` 改 `function` scope | `tests/api/conftest.py:73` |

### 批次 B：本功能周期内（约 2–3 天）

- `cv2.imdecode/imencode` 替代 `imread/imwrite`（B8）
- `download_file_to` 返回真实路径；`find` 预算/重试修复；`send_request`/`post_data` 脱敏
- `table_helper`：只捕 `PlaywrightTimeoutError`、可重试范围收窄、`label` 真正参与列过滤
- `network_capture`：窗口起点不清空、`auto_attach` 默认 False、`binary_mime_types` 接线、异常路径取消 future
- `visual_validator`：缺基线 → skip、尺寸不一致 → fail、`data_range` 固定 255
- `db_helper`：`transaction()` 要么真回滚要么删除；`update_data` 参数前缀隔离；`1 = 1` 拒绝
- 死配置：接线 or 删除（`structured`/`enable_colors`/`restrictions.*`/`EnvLoader.load()`）
- 工程门禁：mypy 钩子改 manual、`python3` 版本、一次 `ruff format` 提交后打开阻塞、lock 重新生成并在 CI 使用

### 批次 C：结构性（按季度规划）

- 拆 `base_page.py`：13 个 Mixin → 4–5 个模块，Mixin 依赖收敛到一个显式 host 协议
- 合并 `cache_utils` / `login_cache`；统一三套失败截图；`AssertionMixin` 委托 `ExpectMixin`
- 扁平顶层包 → `autotest.*` 命名空间（或至少加前缀避免与第三方冲突）
- 补齐高风险模块单测：`smart_login.login/load_state`、`env_encryptor` 加解密往返、`APIClient` 用 `responses` 做离线单测、`table_helper`
- 清理死代码与仓库工具目录

---

## 8. 已核实"无问题"，不必再改

以下是本次专门核对过、确认正确的点，避免后续重复投入：

1. `model_fields` 全部在类上访问，无 pydantic v2 deprecation。
2. `exclude=True` 对 `model_dump()` / `model_dump(mode="json")` / `to_yaml()` / `to_json` 均生效，凭据不会被导出；泄露只发生在 `repr` 与校验错误消息。
3. 端口/布尔/字符串标量从 env、YAML 注入均能被 pydantic lax 模式正确接受（除 A7 的数字进 str 字段）。
4. `config` ↔ `logger` 无循环导入，导入顺序无关。
5. `LogConfig.SENSITIVE_KEYS` 经 `LiveLogConfig` 代理访问正常，热重载后自动跟随。
6. `video_recording` / `enable_network_tracing` 不是死配置，e2e conftest 真实消费。
7. `allure.attach` 在无 listener 时是静默 no-op，不会因"没装 allure"抛错。
8. 无 `pandas` 依赖，`db_helper` 只用 sqlalchemy，不会 ImportError。
9. 表名/列名注入面已封住（f-string 只拼已校验标识符，值走绑定参数）。
10. `browser_launcher.py` 整体质量最好，只有"把所有启动异常都当成二进制缺失"一处需要收紧。
11. `base_page` 的 `is_disabled` 三态、`expect` 超时透传、`_to_url_predicate` 文档都是正确且有用的设计。
12. 百度对自动化浏览器的风控是站点侧行为，e2e 的 skip 策略本身合理（问题在 CI 全 skip 仍绿）。

---

## 9. 附录：复现命令

```powershell
# A4 登录判定恒真
python -c "from playwright._impl._glob import glob_to_regex_pattern as g; import re; \
print(bool(re.fullmatch(g('https://dev.example.com**'), 'https://dev.example.com/login')))"

# A5 脱敏缺口
python -c "import sys; sys.path.insert(0,'src'); from logger.masking import mask_sensitive_data as m; \
print(m('Authorization: Bearer eyJ...'))"

# A7 配置解析崩溃
$env:AUTOTEST_DATABASE__PASSWORD='12345678'; python -c "from config import settings; print(settings.database.password)"

# A8 json 重复关键字
python -c "import sys; sys.path.insert(0,'src'); from api_client.client import APIClient; \
c=APIClient('https://x'); c.session=type('S',(),{'request':lambda self,**k: k})(); c.post('/l', json={'a':1})"

# A9 --env 覆盖 AUTOTEST_ENV
$env:AUTOTEST_ENV='prod'; pytest --collect-only -q    # 内部 settings.env 仍为 beta

# B8 cv2 中文路径
python -c "import cv2,numpy as np,os,tempfile; d=tempfile.mkdtemp(); \
cv2.imwrite(os.path.join(d,'视觉.png'), np.zeros((4,4,3),np.uint8)); print(os.listdir(d))"
```

---

## 10. 修复进度（滚动更新）

### 批次 A：已完成（2026-12-04）

A1 密钥轮换原子化、A2 `generate_key_file` 覆盖保护、A4 登录判定、A5 脱敏补全（含堆栈）、
A6 移除 SIGINT 劫持、A7 env 类型感知 + 校验错误脱敏、A8 `json=` 兼容、A9 `--env` 默认 `None`、
B5 `auth_token_session` scope 修正。验证：`206 passed / 18 skipped`，覆盖率 43% → 47%。

### 批次 B：已完成（2026-12-04）

- **B8** `visual_validator` 改用 `np.fromfile + cv2.imdecode` / `cv2.imencode + tofile`，中文路径可读写
- **B9** 视觉判定：缺基线 `status=skipped`、尺寸不一致直接 `failed`、`data_range` 固定 255
- **B6** `db_helper`：`transaction()` 真正回滚 helper 写入（事务内复用同一 session）；`update_data` 的 SET 参数加 `__set_` 前缀隔离；`1 = 1` / `TRUE` / `id = id` 等恒真式拒绝
- **B7** `table_helper`：只捕 `PlaywrightTimeoutError`、click 超时不重试、`label` 按表头解析为列过滤（可显式 `column_map`）
- **B10** `network_capture`：捕获窗口不 `_clear_data()`、`auto_attach` 默认 False 且 `capture()` 自动注销、`binary_mime_types` 生效、异常路径向 `expect_response.__exit__` 传 exc_info 以取消 future
- **B14** 死配置接线：`log.structured` → `JSONFormatter`、`log.enable_colors` → `ColoredFormatter`、`restrictions.allow_ui_tests/allow_api_tests` → 收集期 `UsageError`、`EnvLoader.load()` → `import config` 时自动执行
- **P2 补丁**：`find()` 按剩余预算均分（重试真正生效）、`download_file_to` 返回实际路径、`send_request`/`capture_requests` 请求体脱敏
- **工程门禁**：`ruff format` 全量基线（95 文件已格式化）、CI 打开 format 阻塞、pre-commit mypy 改 manual、`python` 解释器修正、ruff/mypy 版本三处统一、`requirements.lock` 改为 CI `-c` 约束并补齐可选栈下限

验证：`268 passed / 18 skipped`，`mypy 214 errors`（较审视时 241 下降），
`ruff check` 0 issue、`ruff format --check` 0 待格式化。

### 批次 C：已完成（2026-12-05）

**结构类**

- 拆分 `pages/base_page.py`（1716 行 → 约 250 行）：实现移入 `pages/mixins/{navigation,elements,assertions,interaction,network,media}.py`，共享类型/工具移到 `pages/support.py`，异常移到 `pages/errors.py`；新增 `pages/host.py` 的 `PageHost` 显式契约（`page`/`base_url`/`DEFAULT_*`/跨 Mixin 方法），Mixin 不再互相隐式依赖。`from pages.base_page import ...` 兼容。
- `core.cache_utils` 成为登录缓存的唯一实现，`core.login_cache` 退化为薄兼容层（动态常量 + 委托）：统一文件锁、`fsync`、`os.replace` 的 `PermissionError` 重试、读缓存也持锁；校验纳入 domain/path/账号/环境、`.browser_cache` TTL、`expires=-1` 的 12h 上限。
- 三套失败截图收敛：`BasePage.screenshot_on_failure` 委托 `core.screenshot.save_failure_screenshot`（新增 `attach_to_allure` 参数），页面层不再有第二套命名/目录/附件逻辑。
- `AssertionMixin` 改为纯委托 `ExpectMixin`（新增 `expect_attached`），两套断言不再各自演化。
- `pages/components/__init__.py`、`data/__init__.py` 不再用实例/函数遮蔽同名子模块。

**遗留缺陷**

- **B11** 截图：移除 Playwright 不支持的 `WEBP`（配置写 webp 时告警回退 png）；元数据改到写文件**之前**并用 `suppress` 兜底，页面已关闭/no_viewport 时不再回滚刚写好的失败现场；`screenshot_dir`/`screenshot_format` 运行期读配置，不再导入期快照。
- **B12** `text()`/`text_content()`/`attribute()` 取 `locator.first`，多结果页不再触发 strict mode violation。
- **B13** `pathspec` 改为惰性导入并在 `pyproject.toml` 声明；`import core` 不再依赖它。
- **B15** 日志：`max_bytes>0` 时用 `RotatingFileHandler`（否则 `TimedRotating`），`error.log` 的 `backupCount` 读配置；去掉 fmt 里的 `%(exc_info)s`，改由 `ExceptionFormatter` 只在有异常时追加脱敏堆栈；xdist worker 日志文件名加 worker 后缀；`_refcount` 真正递减。

**其余 P2**

- 页面层：`click/fill/...` 的 timeout 改为"查找 + 动作"共享总预算；`is_checked` 缺元素抛 `ElementNotFoundError`；`frame_context` 拒绝嵌套、`title/wait_for_url/stop_auto_dialogs` 补 `_require_page`；`local_storage` 写入返回写入值；`expect_dialog` 用显式 `raise`（`-O` 下仍生效）；URL 匹配统一（子串 / 含通配符时 glob / 正则 / callable）。
- 核心/数据/监控/工具：`data_faker` 加 seed 与唯一性约束、异步批量改真线程；YAML 重复 group 键报错；`db_helper` 统一 sqlite 内存库键、engine 缓存键纳入凭据摘要、删除 `get_connection`/`_sessions` 等死代码；`ErrorMonitor` 默认不再自动 accept dialog、`check_errors` 加消费游标并限制截图数量；`attach_file` 限制项目根目录 + 10MB；`file_utils` 惰性 pathspec。
- 配置/日志：`apply_overrides` 改为累加并新增 `clear_overrides()`；`_assign` 路径冲突显式告警；旧 `logging:` 段与 `log:` 合并并告警；`diagnose` 去掉导入期快照与不存在的 `api.log` 检查；审计 filter 改词边界匹配、`filtered_logs` 只在真丢弃时 +1。

**测试与验证**

- 新增/扩充：`test_smart_login.py`(24)、`test_env_encryptor.py`(27)、`test_api_client_offline.py`(21)、`test_cache_utils.py`(39)、`test_logger_handlers.py`/`test_logger_filters.py`、`test_screenshot_helper.py`、`test_page_support.py`、`test_data_faker.py`、`test_yaml_cases_loader.py`、`test_db_helper_p2.py`、`test_allure_attachment.py`、`test_pathspec_optional.py` 等。
- 验证：`424 passed / 18 skipped`；覆盖率 54% → **64%**（`smart_login` 75%、`db_helper` 79%、`cache_utils` 74%、`api_client` 73%）；`mypy src pages` 214 → **57 errors**（`pages` 0 error）；`ruff check` 0 issue、`ruff format --check` 0 待格式化。

**测试暴露并顺带修复**

APIClient 请求异常文本/Allure 错误附件脱敏；`process_env_file` 加密失败时拒绝输出明文并修正默认 `.env.encrypted` 文件名；`KeyRotator.rotate` 在无 `env_files` 时默认拒绝换钥（避免存量密文永久不可解，需显式 `allow_orphan_ciphers=True`）；`SmartLogin.load_state` 先校验/清理缓存再启动浏览器；`data/__init__` 属性遮蔽。

### 未做与后续

- 按用户确认跳过：`autotest.*` 命名空间迁移、仓库工具目录（`.claude/`、`docs/superpowers/` 等）删除。
- 仍留后续：`core.network_capture` 的装饰器 API（公共文档化但仓内零引用）、`APIClient` 4xx/5xx 不自动抛（保留 `assert_status` 契约）、`data_faker` 异步批量即使传 seed 也不保证跨运行可复现（真并发 + 共享 Faker）、`base_page.py` 约 250 行可接受。

### 批次 C 收尾（2026-12-05）

- **mypy 清零**：`mypy src pages` 从 57 → **0 error / 61 个模块**。修复方式全部为类型注解、Optional 收窄、`cast` 与 3 处运行期前提 `assert`；未新增 `# type: ignore`，未改变正常路径行为。
- **门禁升级**：CI 的 mypy 从 `|| true` 改为阻塞；`.pre-commit-config.yaml` 的 mypy 保留 manual（避免本机全局 mypy 版本漂移），注释同步说明"CI 阻塞、本地手动"。
- **补测低覆盖高风险模块**：`network_capture` 装饰器（6 例）、`ScreenshotHelper` 公共 API（9 例：历史/导出/错误截图/清理/base64/Allure 降级/locator 缓存）、`env_encryptor` CLI 与兼容别名（5 例）、`logger.helpers`（6 例）。
- **顺带修复**：`core/__init__.py` 不再把 `network_capture` 函数导出为包属性（与 `pages.components`、`data` 同类的子模块遮蔽）；`env_encryptor.main` 不再调用已弃用的 `encrypt_env_file`；`src/core/README.md` 删除不存在的 `SelectorHelper` API 文档、修正 `utils.core` 错误导入；README 修正日志路径、LICENSE 链接、`enable_network_tracing` 默认值，并补充批次 C 的行为变更。
- 验证：`450 passed / 18 skipped`（427 unit + 23 api/e2e）；覆盖率 64% → **67%**（`screenshot` 57%、`network_capture` 64%、`env_encryptor` 76%、`logger/helpers` 74%）；`ruff check` 0 issue、`ruff format --check` 0 待格式化、`mypy` 0 error。
