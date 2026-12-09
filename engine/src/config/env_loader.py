"""
环境变量自适应加载器（可选前置步骤）

职责：检测 CI / 容器 / 操作系统，把优化建议写进 ``os.environ``。

命名约定（重要）：
    * 凡是给 ``AppConfig`` 消费的变量，一律使用 ``AUTOTEST_`` 前缀，
      嵌套字段用双下划线，例如 ``AUTOTEST_BROWSER__HEADLESS``。
      旧的裸名写法（``BROWSER_HEADLESS`` / ``LOG_LEVEL`` / ``ALLURE_RESULTS_DIR`` …）
      会被 ``AppConfig.from_env()`` 直接忽略，写了等于没写。
    * 只有给外部库或工具读取的变量才保留原名：
      ``HTTP_PROXY`` / ``PLAYWRIGHT_BROWSERS_PATH`` / ``CUSTOM_CA_BUNDLE``，
      以及 ``CI_ENVIRONMENT`` / ``CONTAINER_ENVIRONMENT`` 这类诊断标记。

调用时机：``config`` 包导入时会自动调用一次 :func:`load_default`（早于首次访问
``settings``，因为 ConfigManager 首次属性访问时就会完成配置加载）。也可以手动
调用 ``EnvLoader().load()``；重复调用是幂等的。

``.env`` 的加载时机（重要）：``config`` 包导入时会先调用本模块的
:func:`load_default`，再导入 ``config.settings``；而 CI/容器检测用
``os.environ.setdefault`` 写默认值。如果 ``.env`` 此时还没进 ``os.environ``，
setdefault 就会把用户显式写的 ``AUTOTEST_BROWSER__HEADLESS=false`` 抢掉
（CI 里永远无法关掉 headless）。因此这里先用 ``override=False`` 把默认
``.env`` 加载进来，再写默认值：**真实环境变量 > .env > 本类的自适应默认值**。
"""

from __future__ import annotations

import logging
import os
import platform

from dotenv import load_dotenv

from config.path import PROJECT_ROOT

logger = logging.getLogger(__name__)


class EnvLoader:
    """环境变量加载器 - 自动优化 CI/容器/操作系统环境"""

    def __init__(self, enable_auto_optimize: bool = True):
        self.enable_auto_optimize = enable_auto_optimize
        self._loaded = False
        self._detected_ci: str | None = None
        self._is_container: bool = False
        self._system_info: dict = {}

    def load(self) -> None:
        """加载并优化环境变量（只设置 os.environ，不返回配置字典）"""
        if self._loaded:
            return

        # 1. 先把默认 .env 装进 os.environ（override=False：不盖住真实环境变量）。
        #    必须早于下面的 setdefault：否则 CI 默认值会抢在 .env 前面生效。
        default_env_file = PROJECT_ROOT / ".env"
        if default_env_file.exists():
            load_dotenv(default_env_file, override=False)
            logger.debug("Loaded default .env from %s", default_env_file)

        # 1b. 只有用户显式指定 ENV_FILE 才额外加载（同样 override=False）
        env_file = os.getenv("ENV_FILE")
        if env_file and os.path.exists(env_file):
            load_dotenv(env_file, override=False)
            logger.debug("Loaded extra .env file from %s", env_file)

        # 2. 自动优化（可禁用）。所有写入都用 setdefault，用户显式设置的值优先。
        if self.enable_auto_optimize:
            self._detect_ci_environment()
            self._detect_container_environment()
            self._detect_os_and_optimize()
            self._detect_debug_mode()
            self._normalize_proxy_settings()
            self._detect_ca_certificates()
            self._optimize_by_cpu_cores()
            self._apply_restricted_mode()
            self._log_diagnostics_if_debug()

        self._loaded = True

    # ---------- 环境检测与优化方法 ----------
    def _detect_ci_environment(self) -> None:
        """检测 CI/CD 环境并设置优化变量"""
        ci_env_vars = {
            "GITHUB_ACTIONS": "github_actions",
            "GITLAB_CI": "gitlab_ci",
            "JENKINS_HOME": "jenkins",
            "TRAVIS": "travis_ci",
            "CIRCLECI": "circleci",
            "BITBUCKET_PIPELINES": "bitbucket",
            "TEAMCITY_VERSION": "teamcity",
            "AZURE_PIPELINES": "azure_pipelines",
            "CI": "generic_ci",
        }

        for var, name in ci_env_vars.items():
            if os.getenv(var):
                self._detected_ci = name
                break

        if self._detected_ci:
            # 诊断标记：不进配置系统
            os.environ.setdefault("CI_ENVIRONMENT", self._detected_ci)
            # 以下全是 AUTOTEST_ 前缀，AppConfig.from_env() 才会采纳
            # （只写模型里真实存在的字段：无消费者的键会让 .env.example 与
            #  README 说的"配了就生效"变成空话）
            os.environ.setdefault("AUTOTEST_BROWSER__HEADLESS", "true")
            os.environ.setdefault("AUTOTEST_VIDEO_RECORDING", "failed")
            os.environ.setdefault("AUTOTEST_ENABLE_NETWORK_TRACING", "false")

            # CI 特定路径优化
            if self._detected_ci == "github_actions":
                os.environ.setdefault(
                    "AUTOTEST_ALLURE__RESULTS_DIR",
                    "/github/workspace/reports/allure-results",
                )
            elif self._detected_ci == "gitlab_ci":
                os.environ.setdefault(
                    "AUTOTEST_ALLURE__RESULTS_DIR",
                    os.path.expandvars("${CI_PROJECT_DIR}/reports/allure-results"),
                )
                # PLAYWRIGHT_BROWSERS_PATH 给 Playwright 自己读，保持原名
                os.environ.setdefault(
                    "PLAYWRIGHT_BROWSERS_PATH",
                    os.path.expandvars("${CI_PROJECT_DIR}/.cache/ms-playwright"),
                )

    def _detect_container_environment(self) -> None:
        """检测容器环境并设置优化变量"""
        container_vars = ["DOCKER_CONTAINER", "KUBERNETES_SERVICE_HOST", "CONTAINERIZED"]
        if any(os.getenv(var) for var in container_vars):
            self._is_container = True
        else:
            # 文件标记检测（仅非 Windows）
            if platform.system().lower() != "windows":
                container_markers = ["/.dockerenv", "/run/.containerenv"]
                for marker in container_markers:
                    try:
                        if os.path.exists(marker):
                            self._is_container = True
                            break
                    except OSError:
                        pass

        if self._is_container:
            os.environ.setdefault("CONTAINER_ENVIRONMENT", "true")
            os.environ.setdefault("AUTOTEST_BROWSER__HEADLESS", "true")
            os.environ.setdefault("AUTOTEST_BROWSER__ENABLE_JS", "true")

            # 内存限制优化
            try:
                import psutil

                mem_limit = psutil.virtual_memory().total
                if mem_limit < 2 * 1024 * 1024 * 1024:  # < 2GB
                    os.environ.setdefault("AUTOTEST_RESOURCE_CLEANUP__TIMEOUT", "3")
                    os.environ.setdefault("AUTOTEST_RESOURCE_CLEANUP__MAX_MEMORY_MB", "1500")
            except ImportError:
                pass  # psutil 可选，跳过

    def _detect_os_and_optimize(self) -> None:
        """检测操作系统并设置优化变量"""
        system = platform.system().lower()
        machine = platform.machine().lower()
        self._system_info = {
            "platform": system,
            "machine": machine,
            "python_version": platform.python_version(),
            "processor": platform.processor(),
        }

        if system == "windows":
            default_browsers_path = os.path.join(
                os.environ.get("LOCALAPPDATA", "C:\\Users\\Default\\AppData\\Local"),
                "ms-playwright",
            )
            # 给 Playwright 读的路径变量，保持原名
            os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", default_browsers_path)

            # BASE_URL / API_BASE_URL 是配置系统白名单内的裸名，只规范化反斜杠
            for key in ("BASE_URL", "API_BASE_URL"):
                if value := os.getenv(key):
                    os.environ[key] = value.replace("\\", "/")

        # 刻意不按 OS 覆盖 browser.type：项目统一走 chromium / msedge 通道，
        # 早先的 BROWSER_TYPE=webkit 既被配置系统忽略，也与 browser_launcher 冲突。

    @staticmethod
    def _detect_debug_mode() -> None:
        """检测调试模式并设置相关变量"""
        debug_vars = ["DEBUG", "PYTEST_DEBUG", "TEST_DEBUG"]
        is_debug = any(os.getenv(var, "").lower() in ("true", "1", "yes") for var in debug_vars)

        if is_debug:
            os.environ.setdefault("AUTOTEST_LOG__LOG_LEVEL", "debug")
            os.environ.setdefault("AUTOTEST_BROWSER__HEADLESS", "false")
            os.environ.setdefault("AUTOTEST_VIDEO_RECORDING", "always")

    @staticmethod
    def _normalize_proxy_settings() -> None:
        """标准化代理设置（代理变量由 requests / Playwright 直接读取，保持原名）"""
        for proxy_var in ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"]:
            if proxy_url := os.getenv(proxy_var):
                if not proxy_url.startswith(("http://", "https://", "socks://")):
                    proxy_url = f"http://{proxy_url}"
                os.environ[proxy_var] = proxy_url
                break  # 只处理第一个找到的代理

    @staticmethod
    def _detect_ca_certificates() -> None:
        """检测企业 CA 证书（外部库读取，保持原名）"""
        ca_paths = [
            os.getenv("REQUESTS_CA_BUNDLE"),
            os.getenv("SSL_CERT_FILE"),
        ]
        if platform.system().lower() != "windows":
            ca_paths.extend(
                [
                    "/etc/ssl/certs/ca-certificates.crt",
                    "/etc/pki/tls/certs/ca-bundle.crt",
                ]
            )

        for ca_path in ca_paths:
            if ca_path and os.path.exists(ca_path):
                os.environ.setdefault("CUSTOM_CA_BUNDLE", ca_path)
                break

    @staticmethod
    def _optimize_by_cpu_cores() -> None:
        """按 CPU 核心数给出并行度建议（只记日志，不写无人消费的环境变量）

        旧实现会 ``setdefault("AUTOTEST_WORKER_COUNT", ...)``，但没有任何代码
        读取它——更不会据此给 xdist 加 ``-n``。并发度请显式用 ``pytest -n``。
        """
        try:
            import psutil

            cpu_count = psutil.cpu_count(logical=False) or psutil.cpu_count()
            if cpu_count:
                logger.debug("CPU 核心数=%s，建议 pytest 并行度 -n %s", cpu_count, min(cpu_count, 4))
        except ImportError:
            pass

    @staticmethod
    def _apply_restricted_mode() -> None:
        """应用受限环境（无网络/离线）优化"""
        restricted_vars = ["NO_INTERNET", "AIRGAPPED", "OFFLINE_MODE"]
        if any(os.getenv(var) for var in restricted_vars):
            os.environ.setdefault("AUTOTEST_ENABLE_NETWORK_TRACING", "false")
            os.environ.setdefault("AUTOTEST_VIDEO_RECORDING", "off")

    def _log_diagnostics_if_debug(self) -> None:
        """调试模式下输出诊断信息（使用 logging）"""
        debug_flag = os.getenv("CONFIG_DEBUG", "").lower() in ("true", "1")
        if not debug_flag:
            return

        diag_info = {
            "ci_environment": self._detected_ci,
            "container_environment": self._is_container,
            "platform": self._system_info.get("platform"),
            "machine": self._system_info.get("machine"),
            "debug_mode": bool(os.getenv("DEBUG")),
            "restricted_environment": bool(os.getenv("AIRGAPPED")),
        }
        logger.info("Environment diagnostics:\n" + "\n".join(f"  {k:20}: {v}" for k, v in diag_info.items()))


# 进程内只执行一次；__init__ 负责检测与 setdefault，不覆盖显式环境变量
_auto_loader: EnvLoader | None = None


def load_default() -> EnvLoader:
    """幂等地执行一次 CI/容器/操作系统自适应。

    ``config`` 包导入时调用，确保 ``AUTOTEST_BROWSER__HEADLESS`` 等
    ``setdefault`` 在 ``AppConfig.from_env()`` 之前写入。
    """
    global _auto_loader
    if _auto_loader is None:
        _auto_loader = EnvLoader()
    _auto_loader.load()
    return _auto_loader


if __name__ == "__main__":
    EnvLoader().load()
