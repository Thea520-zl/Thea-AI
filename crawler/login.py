"""小红书登录流程：扫码登录、session 保存与验证。"""

import logging
import time

from crawler.browser import BrowserManager

logger = logging.getLogger("xhs_analyzer.crawler.login")

EXPLORE_URL = "https://www.xiaohongshu.com/explore"
LOGIN_TIMEOUT = 600  # 10 分钟超时


class LoginManager:
    """处理小红书扫码登录。"""

    def __init__(self, browser_manager: BrowserManager):
        self._bm = browser_manager

    def login(self) -> bool:
        """
        执行登录流程：
        1. 打开首页（未登录时会弹出登录框，默认显示二维码）
        2. 等待用户扫码
        3. 保存登录状态
        """
        context = self._bm.context
        page = context.new_page()

        try:
            logger.info("正在打开小红书...")
            page.goto(EXPLORE_URL, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(5000)

            # 如果没弹出登录框，手动打开登录页
            if "login" not in page.url.lower():
                logger.info("尝试打开登录页...")
                page.goto("https://www.xiaohongshu.com/login", wait_until="domcontentloaded", timeout=30_000)
                page.wait_for_timeout(5000)

            # 尝试切换到扫码登录
            self._try_switch_to_qrcode(page)

            logger.info("=" * 40)
            logger.info("请用小红书 App 扫描浏览器中的二维码")
            logger.info("等待扫码登录...（%d 秒超时）", LOGIN_TIMEOUT)
            logger.info("=" * 40)

            start_time = time.time()
            login_success = False

            while time.time() - start_time < LOGIN_TIMEOUT:
                current_url = page.url

                # 登录成功：跳转到首页
                if "explore" in current_url or "recommend" in current_url:
                    logger.info("登录成功！检测到已跳转至首页")
                    page.wait_for_timeout(3000)
                    login_success = True
                    break

                time.sleep(2)

            if not login_success:
                logger.error("登录超时，请重新运行 python main.py login")
                return False

            # 保存登录状态
            self._bm.save_session()
            logger.info("Session 已保存，下次无需重复登录")
            return True

        except Exception as e:
            logger.error("登录过程出错: %s", e)
            return False
        finally:
            page.close()

    def _try_switch_to_qrcode(self, page) -> None:
        """尝试在登录页切换到扫码二维码模式。"""
        # Q: 当前页面是否已经是登录页？检查 URL
        if "login" not in page.url.lower():
            # 可能没弹出登录框，尝试点击登录入口
            try:
                login_btns = page.locator("text=/登录/").all()
                for btn in login_btns:
                    if btn.is_visible():
                        btn.click()
                        page.wait_for_timeout(3000)
                        break
            except Exception:
                pass

        # 尝试点击"扫码登录"标签
        switch_selectors = [
            "text=扫码登录",
            "text=扫码",
            "text=微信扫码",
            "text=二维码",
            "span:has-text('扫码')",
            "div:has-text('扫码')",
        ]

        for sel in switch_selectors:
            try:
                el = page.locator(sel).first
                if el.is_visible(timeout=2000):
                    logger.info("切换到扫码登录模式")
                    el.click()
                    page.wait_for_timeout(3000)
                    return
            except Exception:
                continue

        # 有些版本的登录页直接显示二维码，无需切换
        logger.info("登录页已显示（如看到二维码可直接扫描）")

    def check_login(self) -> bool:
        """检查当前 session 是否仍然有效。"""
        if not self._bm.has_session():
            logger.info("未找到已保存的登录状态")
            return False

        context = self._bm.context
        page = context.new_page()

        try:
            page.goto(EXPLORE_URL, wait_until="domcontentloaded", timeout=30_000)
            page.wait_for_timeout(5000)

            current_url = page.url
            if "login" in current_url.lower():
                logger.info("Session 已过期，需要重新登录")
                return False

            logger.info("Session 有效")
            return True
        except Exception:
            logger.warning("检测登录状态时出错")
            return False
        finally:
            page.close()
