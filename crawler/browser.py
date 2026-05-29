"""Playwright 浏览器管理：启动、关闭、上下文创建、session 复用。"""

import logging
import os
from pathlib import Path

from playwright.sync_api import sync_playwright, Browser, BrowserContext, Page

logger = logging.getLogger("xhs_analyzer.crawler.browser")

SESSION_DIR = Path(__file__).parent.parent / "playwright_session"
SESSION_FILE = SESSION_DIR / "session.json"

# Playwright 安装目录
PLAYWRIGHT_DIR = Path.home() / "AppData" / "Local" / "ms-playwright"


def _find_chromium_path() -> str | None:
    """查找可用的 Chromium 可执行文件路径。

    优先查找完整 Chromium（支持 headless=new 模式），
    如果 headless shell 存在则使用它。
    """
    # 查找最新版本的 Chromium
    chromium_dirs = sorted(PLAYWRIGHT_DIR.glob("chromium-*"), reverse=True)
    for d in chromium_dirs:
        chrome_exe = d / "chrome-win64" / "chrome.exe"
        if chrome_exe.exists():
            return str(chrome_exe)
    return None


class BrowserManager:
    """管理 Playwright 浏览器实例和上下文。"""

    def __init__(self, headless: bool = True):
        self.headless = headless
        self._playwright = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None

    def start(self) -> BrowserContext:
        """启动浏览器并返回一个已配置的上下文。"""
        self._playwright = sync_playwright().start()

        launch_args = [
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
            "--disable-infobars",
            "--disable-setuid-sandbox",
        ]

        launch_opts = {"args": launch_args}

        if self.headless:
            # 优先使用 headless shell，否则用完整 Chromium + headless=new
            chromium_path = _find_chromium_path()
            if chromium_path:
                logger.info("使用完整 Chromium + headless=new 模式")
                launch_opts["executable_path"] = chromium_path
                launch_opts["headless"] = True
                launch_args.insert(0, "--headless=new")
            else:
                launch_opts["headless"] = True
        else:
            launch_opts["headless"] = False

        self._browser = self._playwright.chromium.launch(**launch_opts)
        self._context = self._create_context()
        return self._context

    def _create_context(self) -> BrowserContext:
        """创建浏览器上下文，如果有保存的 session 则加载。"""
        if SESSION_FILE.exists():
            logger.info("加载已保存的 session: %s", SESSION_FILE)
            context = self._browser.new_context(
                storage_state=str(SESSION_FILE),
                viewport={"width": 1440, "height": 900},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
                locale="zh-CN",
            )
        else:
            logger.info("未找到已保存的 session，创建新上下文")
            context = self._browser.new_context(
                viewport={"width": 1440, "height": 900},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
                locale="zh-CN",
            )
        # 注入反自动化检测脚本
        context.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
            Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
            Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh', 'en']});
            window.chrome = {runtime: {}, loadTimes: function() {}, csi: function() {}};
        """)
        return context

    def save_session(self) -> None:
        """保存当前浏览器上下文的登录状态。"""
        if self._context:
            SESSION_DIR.mkdir(parents=True, exist_ok=True)
            self._context.storage_state(path=str(SESSION_FILE))
            logger.info("登录状态已保存至: %s", SESSION_FILE)

    def has_session(self) -> bool:
        return SESSION_FILE.exists()

    @property
    def context(self) -> BrowserContext:
        if not self._context:
            raise RuntimeError("浏览器未启动，请先调用 start()")
        return self._context

    @property
    def browser(self) -> Browser:
        if not self._browser:
            raise RuntimeError("浏览器未启动，请先调用 start()")
        return self._browser

    def stop(self) -> None:
        """关闭浏览器和 playwright。"""
        if self._context:
            self._context.close()
        if self._browser:
            self._browser.close()
        if self._playwright:
            self._playwright.stop()
        logger.info("浏览器已关闭")
