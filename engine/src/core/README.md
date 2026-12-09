# Core 模块文档

## 模块概述

Core 模块是一个功能强大的通用工具集合，为自动化测试提供了多种实用功能：

- **网络捕获**：提供网络请求和响应的捕获功能
- **截图辅助**：提供丰富的截图功能，支持页面截图、元素截图等
- **选择器辅助**：提供智能元素定位和操作功能，支持多种定位策略
- **视觉验证**：提供图像比较和视觉回归测试功能
- **Allure 附件**：提供将各种类型的附件添加到 Allure 报告的功能

## 安装依赖

```bash
# 安装基础依赖
pip install playwright allure-pytest opencv-python numpy

# 安装可选依赖
pip install tqdm
```

## 核心功能

### 1. 网络捕获 (`network_capture`)

**功能**：
- **请求捕获**：捕获浏览器的网络请求和响应
- **过滤功能**：支持按 URL、方法、状态码等过滤请求
- **响应分析**：解析和分析 HTTP 响应
- **性能分析**：记录请求时间和响应时间
- **窗口语义**：以 `capture()` 调用时刻为起点，窗口内返回的慢接口响应也会保留；窗口外数据自动修剪
- **监听器生命周期**：`auto_attach` 默认 `False`，`capture()` 临时注册、结束注销，不会每用一次多两个监听器
- **传输层失败可见**：同时监听 `requestfailed`（abort / DNS 失败 / 连接重置 / TLS 失败）。
  这些请求没有 `response` 事件，旧实现下"没有 5xx"断言会在漏掉它们的情况下通过；
  失败条目带 `failed=True` / `failure_text` / `status=None`，用
  `NetworkCapture.failed_requests(entries)` 取出
- **默认不显式等待**：`capture(wait_for_responses=None)`（旧默认 `"*"` 会在动作不发请求时空等满 `timeout`）

**使用场景**：
- 调试 API 调用
- 验证网络请求参数
- 分析页面加载性能
- 监控第三方服务调用

### 2. 截图辅助 (`ScreenshotHelper`)

**功能**：
- **多种截图类型**：完整页面、可视区域、单个元素等
- **元素高亮**：支持高亮显示元素
- **截图管理**：自动清理旧截图
- **原子写**：临时文件 + `fsync` + `os.replace` 落盘；写一半失败不会留下截断的 PNG
  （失败抛 `ScreenshotWriteError`，且**不会**删除同名旧截图）
- **句柄释放**：由定位器临时创建的 `ElementHandle` 用完即 `dispose()`，长跑用例不泄漏 JS 对象
- **Allure 集成**：直接复用已抓到的字节，不再二次读盘

**主要方法**：
- `take_screenshot()`：截取屏幕截图
- `take_element_screenshot()`：截取元素截图
- `take_full_page_screenshot()`：截取完整页面截图
- `take_viewport_screenshot()`：截取可视区域截图
- `highlight_element()`：高亮显示元素
- `cleanup_screenshots()`：清理截图文件

### 3. 选择器辅助（已合并到 `BasePage`）

`core` 里不再有独立的 `SelectorHelper`：选择器解析、等待、重试与脱敏日志已并入
`pages.base_page`（`ElementActionsMixin` / `WaitMixin`）。页面对象里直接用
`page.resolve/find/exists/click/fill/text` 等方法，不要在 `core` 下找。

### 4. 视觉验证 (`VisualValidator`)

**功能**：
- **多种比较算法**：均方误差 (MSE)、结构相似性 (SSIM)、峰值信噪比 (PSNR)
- **差异分析**：生成差异图像，高亮显示不同之处
- **目录验证**：支持验证整个目录中的图像
- **基准更新**：支持将测试图像更新为基准图像
- **阈值配置**：可配置相似度阈值
- **中文路径**：统一走 `imdecode` / `imencode`，Windows 中文文件名可用
- **状态区分**：缺基线返回 `skipped`；尺寸不一致直接 `failed`，不做 resize 抹平
- **缺依赖必须失败**：`algorithm: ssim` 但未装 `scikit-image` 时会抛
  `AlgorithmUnavailable`，`validate()` 返回 `status="error"`。**不再静默降级成 MSE** ——
  MSE 在 0-255 量纲下对局部改动几乎无感（1080p 上 200×20 区域整体改变，相似度仍 >0.99），
  降级等于让视觉回归永久"绿"。确实要用 MSE 请在环境 YAML 里显式改成 `algorithm: mse`

**主要方法**：
- `validate()`：验证测试图像与基准图像的相似度
- `update_baseline()`：将测试图像更新为基准图像
- `validate_directory()`：验证整个目录中的图像
- `get_baseline_images()`：获取所有基准图像
- `get_test_images()`：获取所有测试图像

### 5. Allure 附件 (`allure_attachment`)

**功能**：
- **多种附件类型**：支持 JSON、文件、图像、文本、XML 等
- **自动集成**：自动将附件添加到 Allure 报告
- **便捷方法**：提供简洁的方法添加各种类型的附件

**主要方法**：
- `attach_json()`：添加 JSON 附件
- `attach_file()`：添加文件附件
- `attach_image()`：添加图像附件
- `attach_jpg()`：添加 JPG 图像附件
- `attach_png()`：添加 PNG 图像附件
- `attach_text()`：添加文本附件
- `attach_xml()`：添加 XML 附件

### 6. 登录缓存 (`cache_utils` / `login_cache`)

**功能**：
- **单一实现**：浏览器 storage_state 与 API Token 缓存共用同一套 filelock、目录解析、TTL 与原子写；
  `core/login_cache.py` 只是薄兼容层
- **并发安全**：读写删除全程持锁；写临时文件 `flush` + `fsync` 后用 `os.replace` 原子替换，
  Windows 下 `PermissionError` 有限重试（3 次、20ms 递增），最终失败抛 `CacheWriteError`
- **严格校验**：认证 cookie 需匹配 domain/path、账号与 sidecar 元数据；`.browser_cache` 有总 TTL
  兜底（默认 24h），`expires=-1` 的 session cookie 超过上限（默认 12h）判过期
- **文件名带账号摘要**：`{可读前缀}_{sha256(账号)[:8]}_{env}.json`。只清洗可读字符会把
  `qa+admin@corp.com` 与 `qaadmin@corp.com` 映射到同一个文件，导致跨账号复用登录态；
  历史命名（无摘要）仍可读，靠 meta 与摘要双重印证
- **三态校验**：`check_storage_state()` 返回 `VALID` / `INVALID` / `UNKNOWN`。锁超时、IO 异常是
  `UNKNOWN` —— 不能当成"缓存坏了"去归档删除（并发首测时各 worker 会互相废掉有效缓存）
- **序列化在锁外**：`save_storage_state()` 先在锁外跑 `page.context.storage_state()`
  （大 SPA 可达数秒），锁内只做原子替换与 meta 写入
- **配置实时生效**：缓存目录/TTL/cookie 名单通过模块级 `__getattr__` 或函数在访问时读取 `settings`

**主要方法**：
- `get_storage_state_path()` / `save_storage_state()` / `check_storage_state()`：浏览器登录态缓存
  （`is_storage_state_valid()` 是"仅 VALID 为 True"的兼容包装）
- `get_token()` / `save_token()` / `clear_token()` / `TokenCache`：Token 缓存
- `clear_all_browser_caches()`：持锁清理浏览器缓存（含 sidecar 元数据）

## 使用示例

### 1. 网络捕获示例

```python
from playwright.sync_api import sync_playwright
from core.network_capture import network_capture

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()
    
    # 开始捕获网络请求
    with network_capture(page) as capture:
        page.goto("https://example.com")
        
        # 获取所有请求
        requests = capture.get_requests()
        print(f"捕获到 {len(requests)} 个请求")
        
        # 过滤请求
        api_requests = capture.get_requests(filter_by={"url": "/api"})
        print(f"API 请求: {len(api_requests)}")
        
        # 获取响应
        for req in api_requests:
            response = capture.get_response(req)
            if response:
                print(f"URL: {req.url}, 状态码: {response.status}")
    
    browser.close()
```

### 2. 截图辅助示例

```python
from playwright.sync_api import sync_playwright
from core.screenshot import ScreenshotHelper

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()
    page.goto("https://example.com")

    # 创建截图辅助实例
    helper = ScreenshotHelper(page)

    # 截取可视区域
    helper.take_viewport_screenshot(name="homepage")

    # 截取完整页面
    helper.take_full_page_screenshot(name="full_page")

    # 截取元素并高亮
    helper.take_element_screenshot(selector="h1", name="header", highlight=True)

    # 高亮元素
    helper.highlight_element(selector="p")

    # 清理截图
    helper.cleanup_screenshots(keep_latest=10)

    browser.close()
```

### 3. 选择器辅助示例（页面对象层）

```python
from playwright.sync_api import sync_playwright
from pages.base_page import BasePage

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = BasePage(browser.new_page())
    page.goto("https://example.com")

    print(page.text("h1"))
    page.click("button")
    page.fill("input[type='text']", "test value")
    print(page.exists("div.result"))
    print(page.is_visible("div.result"))

    browser.close()
```

### 4. 视觉验证示例

```python
from core.visual_validator import VisualValidator

# 创建视觉验证实例
validator = VisualValidator(
    baseline_dir="test_data/visual/baseline",
    test_dir="screenshots",
    diff_dir="test_data/visual/diff",
    threshold=0.92,
    algorithm="ssim",
)

# 验证单个图像
result = validator.validate("homepage.png")
print(f"验证结果: {'通过' if result['success'] else '失败'}")
print(f"相似度: {result['similarity']:.4f}")

# 验证整个目录
directory_result = validator.validate_directory()
print(
    f"目录验证结果: 总计 {directory_result['total']}, 通过 {directory_result['passed']}, 失败 {directory_result['failed']}"
)

# 更新基准图像
validator.update_baseline("new_homepage.png")
```

### 5. Allure 附件示例

```python
from utils import attach_file, attach_image, attach_json, attach_text
import json

# 添加 JSON 附件
data = {"name": "test", "value": 123}
attach_json(data, name="test_data")

# 添加文件附件
attach_file("path/to/file.txt", name="log_file")

# 添加图像附件
attach_image("path/to/image.png", name="screenshot")

# 添加文本附件
attach_text("Test message", name="test_message")
```

## API 参考

### 1. 网络捕获 (`network_capture`)

#### 用法

```python
from core.network_capture import NetworkCapture

capture = NetworkCapture(page, url_filters="**/api/**")
data = capture.capture(lambda: page.click("#save"))  # 捕获窗口在执行 action 期间
assert any(item["status"] == 200 for item in data)
```

#### 主要方法

- `capture(action, timeout=None, wait_for_responses="*", additional_wait=None, ensure_response_body=True, debug=False) -> List[Dict[str, Any]]`
  - 执行 `action` 并返回窗口内捕获的请求/响应（按时间排序）

- `attach()` / `detach()`：手动管理监听器（默认由 `capture()` 自动管理）

- `reset()` / `cleanup()`：清空数据 / 注销监听并清空

- `get_captured_data() -> List[Dict[str, Any]]`
  - 返回当前已累积的请求/响应（不按窗口过滤）

### 2. ScreenshotHelper

#### 初始化

```python
def __init__(
    self,
    page: Page,
    screenshot_dir: Optional[str] = None,
    auto_cleanup: bool = False,
    max_screenshots: int = 100,
    enable_allure: bool = True
)
```

#### 主要方法

- `take_screenshot(name=None, screenshot_type=ScreenshotType.VIEWPORT, selector=None, format=None, quality=None, timeout=None, **kwargs) -> ScreenshotMetadata`
  - 截取屏幕截图；`format` 运行期读 `settings.screenshot_format`（仅 png/jpeg，webp 会告警回退 png），`quality` 仅对 jpeg 生效

- `take_element_screenshot(selector, name=None, highlight=False, **kwargs) -> ScreenshotMetadata`
  - 截取元素截图

- `take_full_page_screenshot(name=None, **kwargs) -> ScreenshotMetadata`
  - 截取完整页面截图

- `take_viewport_screenshot(name=None, **kwargs) -> ScreenshotMetadata`
  - 截取可视区域截图

- `highlight_element(selector, color="red", thickness=3, style="solid", timeout=None) -> bool`
  - 高亮显示元素

- `cleanup_screenshots(keep_latest=None, older_than=None, pattern=None) -> int`
  - 清理截图文件

### 3. 选择器/元素操作

`SelectorHelper` 已删除，能力合并进页面对象层：

- 解析/等待/重试：`pages.base_page.BasePage.find / wait_for / exists`
- 操作：`click / fill / press / select_option / check / uncheck`
- 断言：`assert_* / expect_*`

详见 [pages/README.md](../../pages/README.md)。

### 4. VisualValidator

#### 初始化

```python
def __init__(
    self,
    baseline_dir: Optional[str] = None,
    test_dir: Optional[str] = None,
    diff_dir: Optional[str] = None,
    threshold: float = 0.92,
    algorithm: ComparisonAlgorithm = ComparisonAlgorithm.SSIM
)
```

#### 主要方法

- `validate(test_image_name: str, baseline_image_name: Optional[str] = None, threshold: Optional[float] = None, generate_diff: bool = True) -> Dict[str, Any]`
  - 验证测试图像与基准图像的相似度；返回 `status`（passed / failed / skipped / error），`success` 仅在 passed 时为 True

- `update_baseline(test_image_name: str, baseline_image_name: Optional[str] = None) -> bool`
  - 将测试图像更新为基准图像

- `validate_directory(threshold: Optional[float] = None) -> Dict[str, Any]`
  - 验证整个目录中的图像

- `get_baseline_images() -> List[str]`
  - 获取所有基准图像

- `get_test_images() -> List[str]`
  - 获取所有测试图像

### 5. Allure 附件

#### 主要方法

- `attach_json(data: Any, name: str, attachment_type: AttachmentType = AttachmentType.JSON) -> None`
  - 添加 JSON 附件

- `attach_file(source: Union[str, Path], name: str, attachment_type: Optional[AttachmentType] = None) -> None`
  - 添加文件附件

- `attach_image(source: Union[str, Path, bytes], name: str, attachment_type: AttachmentType = AttachmentType.PNG) -> None`
  - 添加图像附件

- `attach_jpg(source: Union[str, Path, bytes], name: str) -> None`
  - 添加 JPG 图像附件

- `attach_png(source: Union[str, Path, bytes], name: str) -> None`
  - 添加 PNG 图像附件

- `attach_text(content: str, name: str, attachment_type: AttachmentType = AttachmentType.TEXT) -> None`
  - 添加文本附件

- `attach_xml(content: str, name: str) -> None`
  - 添加 XML 附件

## 最佳实践

### 1. 网络捕获最佳实践

- **使用上下文管理器**：`capture()` 会临时注册并注销监听器；需要预热时显式 `attach()`
- **合理过滤**：使用过滤功能减少需要处理的请求数量
- **及时分析**：在捕获块内及时分析请求和响应，避免内存占用过高
- **结合断言**：将网络捕获与断言结合，验证 API 响应的正确性
- **注意窗口**：慢接口的请求可能早于窗口起点，响应落在窗口内仍会被返回

### 2. 截图辅助最佳实践

- **合理命名**：为截图提供有意义的名称，便于后续分析
- **设置自动清理**：对于长时间运行的测试，启用自动清理功能
- **使用 Allure 集成**：启用 Allure 集成，自动将截图附加到报告
- **选择合适的截图类型**：根据需要选择合适的截图类型（完整页面、可视区域、元素）

### 3. 元素操作最佳实践（页面对象层）

- **使用语义化包装**：在页面对象里封装 `find/click/fill`，不要在用例里散落选择器
- **合理设置超时**：`timeout` 是整次调用总预算，重试次数由 `retries` 控制
- **优先显式状态等待**：用 `wait_for(..., state=...)` 或 `expect_*`，少用硬等待
- **敏感输入自动打码**：选择器命中 password/token 等关键词时日志自动掩码

详见 [pages/README.md](../../pages/README.md)。

### 4. 视觉验证最佳实践

- **选择合适的算法**：对于不同类型的页面，选择合适的比较算法
- **设置合理的阈值**：根据页面特性设置合理的相似度阈值
- **定期更新基准**：当页面有意改变时，及时更新基准图像
- **分析差异图像**：当验证失败时，分析差异图像找出原因
- **验证关键页面**：只验证对视觉要求高的关键页面

### 5. Allure 附件最佳实践

- **添加有意义的名称**：为附件提供有意义的名称，便于在报告中查找
- **选择合适的附件类型**：根据内容类型选择合适的附件类型
- **控制附件大小**：避免添加过大的附件，影响报告加载速度
- **结合测试步骤**：在关键测试步骤添加附件，提高报告的可读性

## 依赖

- **playwright**：用于浏览器自动化和截图
- **allure-pytest**：用于测试报告集成
- **opencv-python**：用于图像处理和比较
- **numpy**：用于数值计算
- **tqdm**：用于显示进度（可选）

## 安装

```bash
pip install playwright allure-pytest opencv-python numpy tqdm
```

## 总结

Core 模块是一个功能强大、易于使用的通用工具集合，为自动化测试提供了全面的支持：

- **网络捕获**：捕获和分析网络请求，帮助调试和验证 API 调用
- **截图辅助**：提供丰富的截图功能，支持各种场景的截图需求
- **元素操作**：页面对象层（`pages.base_page`）提供定位、等待、点击与断言
- **视觉验证**：检测视觉回归，确保页面外观符合预期
- **Allure 附件**：丰富测试报告，提供更多测试上下文信息

通过使用 Core 模块，您可以：
- 更有效地调试和分析网络请求
- 提高元素定位的成功率
- 及时发现视觉回归问题
- 生成更丰富、更专业的测试报告
- 提高测试的可靠性和稳定性

---

**注意**：使用前请确保已安装所有必要的依赖，并根据实际需求配置相关选项。