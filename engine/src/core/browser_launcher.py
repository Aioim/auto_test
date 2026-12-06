"""
浏览器启动助手。

解决的问题：``playwright`` 的 Python 包版本与本地浏览器二进制版本是分开升级的。
升级包之后如果没有执行 ``playwright install``，``browser_type.launch()`` 会直接抛
"Executable doesn't exist ... please run the following command to download new
browsers"，此时本地明明装着 Edge / Chrome 却用不了，e2e 与脚本一启动就失败。

本模块统一按「配置通道 → playwright 自带 chromium → 本机 Edge → 本机 Chrome」
的顺序尝试，第一个成功的即返回；全部失败时抛 ``BrowserLaunchError``，
由调用方决定是 ``pytest.exit`` 还是 ``pytest.skip``。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from playwright.sync_api import Browser, Playwright

from config import settings
from logger import logger

# chromium 家族可回退的本机通道，按优先级排列（也都是 playwright 官方支持的 channel）
FALLBACK_CHANNELS: tuple[str, ...] = ("msedge", "chrome")

# 仅 chromium 家族支持 channel 参数，firefox/webkit 传了会直接 TypeError
_CHANNEL_SUPPORTED_TYPES = frozenset({"chromium"})


class BrowserLaunchError(RuntimeError):
    """所有启动尝试均失败（通常意味着需要执行 playwright install）"""


def _conf_value(conf: Any, name: str, default: Any) -> Any:
    """从配置对象/字典中取值，兼容 BaseModel 与 plain dict 两种形态"""
    if conf is None:
        return default
    if isinstance(conf, Mapping):
        return conf.get(name, default)
    return getattr(conf, name, default)


def _first_line(exc: BaseException) -> str:
    """Playwright 的启动错误是多行堆栈提示，只取首行写日志/拼异常信息"""
    text = str(exc).strip().splitlines()
    return f"{type(exc).__name__}: {text[0].strip() if text else ''}"


# 这些错误说明启动参数/协议本身有问题，换 channel 也不可能成功；
# 继续回退只会把真正的配置错误掩盖成"请执行 playwright install"。
_FATAL_LAUNCH_MARKERS = (
    "unknown argument",
    "invalid argument",
    "protocol error",
    "cannot parse",
    "unexpected keyword",
    "unsupported option",
    "is not a valid",
)


def _is_fatal_launch_error(exc: BaseException) -> bool:
    """参数/协议类错误不能当作"浏览器二进制缺失"静默回退。"""
    if isinstance(exc, (TypeError, ValueError)):
        return True
    text = str(exc).lower()
    return any(marker in text for marker in _FATAL_LAUNCH_MARKERS)


def to_plain(value: Any) -> Any:
    """
    把 pydantic 模型（含嵌套结构）转成 Playwright 能 JSON 序列化的原生对象。

    Playwright 的所有 API 参数都要经由 JSON 序列化传给 driver，
    直接传 ``ViewportConfig`` / ``GeolocationConfig`` 这类配置模型会抛
    ``Object of type ViewportConfig is not JSON serializable``。
    """
    if hasattr(value, "model_dump"):
        return to_plain(value.model_dump(exclude_none=True))
    if isinstance(value, Mapping):
        return {k: to_plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_plain(v) for v in value]
    return value


def channel_candidates(browser_type_name: str, configured_channel: str | None = None) -> list[str | None]:
    """
    生成启动候选通道（None 表示不指定 channel，即 playwright 自带浏览器）。

    Args:
        browser_type_name: chromium / firefox / webkit
        configured_channel: 配置中显式指定的 channel（browser.channel），优先尝试
    """
    candidates: list[str | None] = []
    if configured_channel:
        candidates.append(configured_channel)
    candidates.append(None)
    if browser_type_name in _CHANNEL_SUPPORTED_TYPES:
        candidates.extend(FALLBACK_CHANNELS)

    unique: list[str | None] = []
    for item in candidates:
        if item not in unique:
            unique.append(item)
    return unique


def launch_browser(
    playwright: Playwright,
    headless: bool | None = None,
    extra_args: Sequence[str] | None = None,
) -> Browser:
    """
    按配置启动浏览器，浏览器二进制缺失时自动回退到本机通道。

    Args:
        playwright: ``sync_playwright()`` 实例
        headless: 显式指定无头模式；None 时取 ``settings.browser.headless``
        extra_args: 额外的启动参数，会与 ``settings.browser.args`` 合并去重
                    （供调用方补充 ``--no-sandbox`` 这类环境相关参数）

    Returns:
        已启动的 Browser

    Raises:
        BrowserLaunchError: 所有候选通道都启动失败
    """
    browser_conf = getattr(settings, "browser", None)
    if browser_conf is None:
        browser_conf = settings.get("browser")

    type_name = _conf_value(browser_conf, "type", "chromium") or "chromium"
    if headless is None:
        headless = bool(_conf_value(browser_conf, "headless", True))

    browser_type = getattr(playwright, type_name, None)
    if browser_type is None:
        raise BrowserLaunchError(f"不支持的浏览器类型: {type_name}")

    base_kwargs: dict[str, Any] = {"headless": headless}
    slow_mo = _conf_value(browser_conf, "slow_mo", 0) or 0
    if slow_mo:
        base_kwargs["slow_mo"] = slow_mo

    args = [str(a) for a in (_conf_value(browser_conf, "args", None) or [])]
    for arg in extra_args or ():
        if arg not in args:
            args.append(arg)
    if args:
        base_kwargs["args"] = args

    executable_path = _conf_value(browser_conf, "executable_path", None)
    if executable_path:
        # 显式指定二进制时不再猜测 channel，用户意图优先
        base_kwargs["executable_path"] = str(executable_path)

    failures: list[str] = []
    candidates = (
        [None] if executable_path else channel_candidates(type_name, _conf_value(browser_conf, "channel", None))
    )
    for channel in candidates:
        kwargs = dict(base_kwargs)
        if channel:
            kwargs["channel"] = channel

        label = channel or (f"executable_path={executable_path}" if executable_path else "playwright 自带")
        try:
            browser = browser_type.launch(**kwargs)
        except Exception as e:  # 二进制缺失 / 通道未安装 / 版本不匹配
            if _is_fatal_launch_error(e):
                raise BrowserLaunchError(
                    f"启动 {type_name} 浏览器失败（{label}）：{_first_line(e)}；"
                    "这是启动参数/协议错误，已停止回退以免误诊为二进制缺失"
                ) from e
            failures.append(f"{label} -> {_first_line(e)}")
            logger.warning("浏览器启动失败（%s），尝试下一个候选: %s", label, _first_line(e))
            continue

        if channel:
            logger.warning(
                "%s 自带浏览器不可用，已回退到本机通道 '%s'。如需使用原版浏览器请执行: playwright install %s",
                type_name,
                channel,
                type_name,
            )
        else:
            logger.debug("已使用 %s 自带浏览器启动（headless=%s）", type_name, headless)
        return browser

    raise BrowserLaunchError(
        f"无法启动 {type_name} 浏览器，已尝试全部候选：\n  "
        + "\n  ".join(failures)
        + f"\n请执行 `playwright install {type_name}`，"
        f"或在本机安装 Edge/Chrome 后在配置中指定 browser.channel"
    )
