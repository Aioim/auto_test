# BasePage 文档

## 模块概述

`BasePage` 是基于 Page Object Pattern 的页面对象基类，通过 Mixin 组合把「导航 / 元素操作 / 断言 / 等待 / Frame / 网络 / 弹窗 / 多窗口 / 存储态 / 滚动 / 截图 / JS / expect」拆成独立模块，所有页面对象类继承它即可获得统一接口。

**设计约束（改代码前请先读）**

| 约束 | 说明 |
|---|---|
| 元素选择器类型 | `str`（CSS/文本）或 `playwright.Locator`，没有自研 `Selector` 类 |
| 超时口径 | 元素 `timeouts.element_wait`、导航 `timeouts.navigation`，全部来自 `environments/*.yaml` |
| 重试口径 | `retries` 是**总尝试次数**；`timeout` 是**整次调用的总预算**，不是单次尝试的超时 |
| 断言口径 | `assert_*` 与 `expect_*` 共用 Playwright `expect`（自带轮询），失败抛 `AssertionError` |
| 日志脱敏 | 选择器命中 password/token/secret 等关键词时自动打码；请求头统一走 `logger.mask_dict_values` |

## 类结构与默认值

```python
class BasePage(
    NavigationMixin, ElementActionsMixin, AssertionMixin, WaitMixin,
    FrameMixin, NetworkMixin, DialogMixin, PopupMixin, StorageMixin,
    ScrollMixin, ScreenshotMixin, JavaScriptMixin, ExpectMixin,
):
    DEFAULT_TIMEOUT = 5000        # 元素等待，__init__ 用 timeouts.element_wait 覆盖
    DEFAULT_NAV_TIMEOUT = 30000   # 导航，__init__ 用 timeouts.navigation 覆盖
    DEFAULT_RETRIES = 3           # 总尝试次数
    CONSOLE_LOG_LIMIT = 1000      # 控制台日志保留上限

    def __init__(self, page: Page, base_url: str | None = None): ...
```

`base_url` 优先取构造参数，其次取配置项 `base_url`（小写）；`goto('/path')` 与 `send_request` 的相对路径都基于它拼接。

## 1. NavigationMixin

- `goto(url, timeout=None, wait_until="load")` → `Response | None`：相对路径自动拼 `base_url`，记录 `_load_time`
- `reload(timeout=None, wait_until="load")` / `go_back()` / `go_forward()`
- `current_url()` / `title()` / `get_page_load_time()` / `get_page_name()`

以上方法在 `frame_context` 内调用会抛 `FrameContextUnsupportedError`（Frame 不支持导航）。

## 2. ElementActionsMixin

**定位与等待**

- `resolve(selector)` → `Locator`（不等待）
- `find(selector, wait_for="visible", timeout=None, retries=None, initial_delay=0.2, backoff_factor=2.0)` → `Locator`

  总预算制：`timeout` 用尽即抛 `ElementNotFoundError`，不会出现 `3 × timeout` 的累加。等待基于 `locator.first`，命中多个元素不会因 strict 校验直接崩，但返回的仍是原始 Locator，后续动作仍受 strict 保护。

- `exists(selector, timeout=None, retries=None)` → `bool`：默认 100ms 快速失败，非法选择器/页面已关闭返回 `False`（不抛异常）
- `wait_for(selector, state=None, timeout=None)` → `Locator`：单次等待，不重试

**点击 / 交互**

- `click(selector, wait_for="visible", timeout=None, retries=None, force=False, position=None, modifiers=None, trial=False)`
- `double_click(...)` / `right_click(..., force=False)` / `hover(..., force=False)`
- `drag_to(source, target, timeout=None, retries=None, force=False)`
- `focus(selector, timeout=None)`

**输入**

- `fill(selector, value, wait_for="visible", timeout=None, retries=None, sensitive=None)`：`sensitive=None` 时按选择器自动判断是否打码
- `type(...)`：兼容保留，内部改用 `press_sequentially`（Playwright 已弃用 `locator.type`）
- `press_sequentially(selector, text, delay=100, ...)` / `press(selector, key)` / `clear(selector)`

**取值**

- `text(selector)` → `inner_text`（可见文本）
- `text_content(selector)` → `textContent`（含隐藏文本）
- `all_texts(selector)` / `attribute(selector, name)` / `all_attributes(selector, name)`
- `input_value(selector)` / `count(selector)`

**状态查询**（快速判定，不抛异常）

- `is_visible(selector, timeout=None)`：`timeout` 为空=立即返回；传正整数则最多等这么久（Playwright 原生 `is_visible` 会忽略 timeout）
- `is_checked` / `is_enabled` / `is_disabled`

**表单**

- `select_option(selector, value=None, ..., *, label=None, index=None)` → 选中值列表，三者互斥
- `check(...)` / `uncheck(...)` / `set_checked(selector, checked=True, ...)`
- `upload_file(selector, file_path, wait_for="attached", ...)`：默认 `attached`，兼容隐藏的 file input
- `clear_file(selector)` / `expect_file_chooser(trigger_action, *args)`

## 3. AssertionMixin

全部基于 Playwright `expect`，会真正轮询到超时，失败抛 `AssertionError`，`message` 会作为错误前缀输出。

- `assert_exists(selector, message=None, timeout=None)`
- `assert_not_exists(selector, message=None, timeout=None)`（内部 `to_have_count(0)`）
- `assert_visible` / `assert_hidden`
- `assert_text(selector, expected, exact=False, message=None, timeout=None)`
- `assert_attribute(selector, name, expected, message=None, timeout=None)`

> 历史坑：旧实现用 `locator.is_visible(timeout=...)` 判断可见性，而 Playwright 对该参数是显式忽略的，等于所有断言都是瞬时判定 —— 元素晚 200ms 渲染就假失败，`assert_hidden` 还会在页面未渲染时假通过。

## 4. WaitMixin

- `wait_for_url(url, timeout=None)`：字符串或正则
- `wait_for_load_state(state="networkidle", timeout=None)`
- `wait_for_function(expression, timeout=None, polling="raf")`
- `wait_for_response(url_matcher, timeout=None)` → `Response`：本身不触发动作，**边操作边等**请用 `get_api_response`
- `wait_for_timeout(ms)`：硬等待，仅作兜底

## 5. FrameMixin

```python
with page.frame_context(frame_name="payment") as frame:
    page.fill("#card", "4111")     # 上下文内 self.page 已被替换为 Frame
    assert frame is not None       # 也可以直接用 yield 出来的 Frame
```

- `frame_context(frame_name=None, frame_url=None)`：**yield Frame 对象**，退出自动恢复
- 上下文内的 `goto` / `reload` / `wait_for_load_state` / `wait_for_function` / `screenshot`(整页) / `send_request` / `expect_url` / `expect_title` / dialog / popup 相关方法会抛 `FrameContextUnsupportedError`
- `FrameNotFoundError`：`frame_name` / `frame_url` 都找不到时抛出

## 6. NetworkMixin

- `get_api_response(url_matcher, trigger_action, *args, timeout=None, description="...")` → `Response`：用 `expect_response` 包住触发动作，无竞态
- `capture_requests(urls)`：轻量捕获，`with` 块内列表实时累积，每条含 `url / method / headers(已脱敏) / post_data(超 1KB 截断) / status / timestamp`
- `network_capture(url_filters=None, **kwargs)`：返回 `core.network_capture.NetworkCapture`，具备响应体读取、JSON 解析、二进制跳过、重复调用统计等完整能力
- `download_file(selector)` / `download_file_to(selector, target_path)`
- `send_request(method, url, data=None, headers=None, timeout=None)` / `post_json(...)` / `get_json(...)`

  `post_json` / `get_json` 返回解析后的 JSON（可能是 `dict` 也可能是 `list`），非 2xx 抛 `NetworkActionError`

## 7. DialogMixin

```python
with page.expect_dialog() as dialog:      # 默认 accept
    page.click("#delete")
assert "确认删除" in dialog["message"]
assert dialog["type"] == "confirm"
```

- `expect_dialog(accept=True, prompt_text=None)` → `dict`（`message` / `type` / `default_value`）

  实现是「先注册一次性 handler、再触发动作」。**不要用 `expect_event("dialog")` 包 click**：alert 会阻塞渲染进程，sync API 下 click 自己会卡到超时。

- `accept_dialog()` / `dismiss_dialog()` / `handle_dialog(accept=True)`：一次性注册，**必须在触发动作之前**调用
- `auto_accept_dialogs(accept=True)` / `stop_auto_dialogs()`：常驻自动处理后续所有弹窗

## 8. PopupMixin（多窗口 / 新标签页）

- `expect_popup(trigger_action, *args, timeout=None)` → `Page`

  ```python
  popup = page.expect_popup(page.click, "#open-new-tab")
  popup.wait_for_load_state()
  ```

- `open_url_in_new_page(url)` → `Page`（不通过点击，直接新开页并导航）
- `pages()` → `list[Page]`（当前 context 所有页面）
- `close_extra_pages()` → `int`（用例收尾清理多余窗口）

## 9. StorageMixin（登录态）

- `storage_state(path=None)` → `dict`：导出 cookies + localStorage
- `save_storage_state(path)` → `Path`：落盘，配合 `core.cache_utils` 的登录缓存复用
- `add_cookies(cookies)` / `clear_cookies()`
- `local_storage(key, value=None)`：读/写 localStorage

## 10. ScrollMixin

- `scroll_to(selector, ...)` / `scroll_by(x=0, y=0)` / `scroll_to_top()` / `scroll_to_bottom()`

## 11. ScreenshotMixin

- `screenshot(path=None, full_page=False, selector=None, **kwargs)` → `bytes`
- `screenshot_dir()` → `Path`：读 `visual.screenshot_dir`，相对路径按项目根解析
- `screenshot_on_failure(name="failure", full_page=True)` → `str | None`：文件名「清洗后的 name_时间戳_随机串.png」，自动 `attach_file` 到 Allure；截图自身失败返回 `None`，不掩盖原始异常
- `assert_screenshot(name, full_page=False, threshold=None, selector=None)` → `dict`：与基线比对（复用 `core.visual_validator`），不一致抛 `AssertionError`
- `auto_screenshot_on_error(name="operation")`：上下文管理器
- `debug_info(selector)` → `dict`：`exists / count / visible / enabled / locator`，永不抛异常

## 12. JavaScriptMixin

- `evaluate(expression, *args)`
- `evaluate_on_selector(selector, expression, *args)`

## 13. ExpectMixin

```python
page.expect("#tip").to_be_visible(timeout=2000)
page.expect_visible("#tip", message="提示应可见")
page.expect_count(".row", 3)
```

- `expect(selector, message=None)` → Playwright 断言对象（`message` 必须放在这里，断言方法本身不接受 `message`）
- 快捷方法：`expect_visible / expect_hidden / expect_enabled / expect_disabled / expect_checked / expect_text / expect_value / expect_count / expect_attribute / expect_url / expect_title`

  全部支持 `message` 与 `timeout`，`timeout` 默认 `DEFAULT_TIMEOUT`（Playwright 原生默认是固定 5s，与配置无关）

## 附：BasePage 自身方法

- `start_console_listener()` / `stop_console_listener()` / `console_logs()`（`deque(maxlen=CONSOLE_LOG_LIMIT)`，重复启动不会重复注册）
- `table_helper(row_selector="tr")` → `core.table_helper.TableHelper`
- `get_page_load_time()` / `get_page_name()` / `__repr__`（page 已关闭也不抛异常）

## 使用示例

### 1. 继承创建页面对象

```python
from pages.base_page import BasePage

class LoginPage(BasePage):
    USERNAME = "#username"
    PASSWORD = "#password"
    SUBMIT = "button[type=submit]"
    ERROR = ".error-message"

    def login(self, username: str, password: str) -> None:
        self.fill(self.USERNAME, username)
        self.fill(self.PASSWORD, password)   # 选择器含 password，日志自动打码
        self.click(self.SUBMIT)

    def assert_login_failed(self) -> None:
        self.assert_visible(self.ERROR, message="登录失败应给出错误提示")
        self.assert_text(self.ERROR, "用户名或密码错误")
```

### 2. 网络断言

```python
def test_save(page):
    with page.capture_requests("/api/save") as requests:
        page.click("#save")
    assert requests and requests[0]["status"] == 200
    assert "authorization" in requests[0]["headers"]      # 值已脱敏为 ******

    response = page.get_api_response("/api/user", page.click, "#load")
    assert response.json()["name"] == "admin"
```

### 3. 弹窗 + 多窗口

```python
def test_confirm_and_popup(page):
    with page.expect_dialog(accept=True) as dialog:
        page.click("#delete")
    assert dialog["type"] == "confirm"

    popup = page.expect_popup(page.click, "#open-tab")
    popup.wait_for_load_state()
    page.close_extra_pages()
```

### 4. 视觉回归

```python
def test_home_visual(page):
    page.goto("/")
    result = page.assert_screenshot("home", full_page=True, threshold=0.95)
    print(result["similarity"])
```

## 最佳实践

1. **不要用 `is_visible()` 做断言**：单点查询会受渲染时序影响，用 `assert_visible` / `expect_visible`。
2. **超时按需传**：负向用例显式传小 timeout（如 `assert_not_exists(sel, timeout=300)`），别让默认 10s 拖慢套件。
3. **`retries` 是总次数**：`find(sel, timeout=1000, retries=3)` 的整体上界约 1s，不会变成 3s。
4. **参数拼错要报错**：元素方法已移除 `**kwargs`，`click(sel, strict=True)` 会直接 `TypeError`（这是刻意设计）。
5. **Frame 内不要调 Page 级 API**：会抛 `FrameContextUnsupportedError`，请改用 locator 级操作。
6. **失败现场三件套**：`screenshot_on_failure()` + `debug_info(selector)` + `console_logs()`。
7. **多匹配先确认**：`count(selector)` 大于 1 时，后续 click/fill 会触发 strict 报错，这是提醒你选择器不够精准。

## 依赖

- `playwright`：页面操作与断言
- `config`：`settings`（超时、`visual.screenshot_dir`、`base_url`）
- `logger`：日志与 `mask_dict_values` 脱敏
- `core.network_capture` / `core.table_helper` / `core.visual_validator`：按需懒加载（`network_capture()` / `table_helper()` / `assert_screenshot()`）

## 测试

`tests/unit/test_base_page.py` 用真实浏览器覆盖了上述关键语义（断言是否真等待、find 预算、exists 不崩、expect 超时透传、截图目录、frame 守卫、dialog 处理）。浏览器未安装时自动跳过，不会让 CI 变红。

```bash
pytest tests/unit/test_base_page.py -q
```
