"""小红书数据采集：搜索关键词、抓取帖子数据、去重存储。"""

import json
import logging
import random
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from crawler.browser import BrowserManager

logger = logging.getLogger("xhs_analyzer.crawler.scraper")

SEARCH_URL = "https://www.xiaohongshu.com/search_result"
NOTE_URL = "https://www.xiaohongshu.com/explore/"


@dataclass
class PostData:
    """帖子数据结构。"""

    post_id: str
    title: str
    author_name: str
    author_id: str = ""
    likes: int = 0
    comments: int = 0
    collects: int = 0
    publish_time: datetime | None = None
    cover_url: str = ""
    tags: list[str] = field(default_factory=list)
    keyword_searched: str = ""  # 用于搜索的关键词

    @property
    def url(self) -> str:
        return f"{NOTE_URL}{self.post_id}"


class Scraper:
    """小红书搜索采集器。

    通过拦截搜索 API 的响应获取结构化数据，
    比 DOM 解析更可靠。
    """

    def __init__(
        self,
        browser_manager: BrowserManager,
        min_delay: float = 3,
        max_delay: float = 8,
        max_posts_per_keyword: int = 50,
    ):
        self._bm = browser_manager
        self._min_delay = min_delay
        self._max_delay = max_delay
        self._max_posts = max_posts_per_keyword
        self._collected_posts: list[PostData] = []
        # 用于拦截 API 响应的临时存储
        self._api_results: list[dict] = []

    def search(self, keyword: str, max_pages: int = 3) -> list[PostData]:
        """
        搜索指定关键词，采集帖子数据。

        Args:
            keyword: 搜索关键词
            max_pages: 最大翻页/滚动次数

        Returns:
            采集到的帖子列表
        """
        self._collected_posts = []
        self._api_results = []
        context = self._bm.context
        page = context.new_page()

        try:
            self._setup_api_interception(page)
            search_url = self._build_search_url(keyword)
            logger.info("搜索关键词: '%s', URL: %s", keyword, search_url)

            page.goto(search_url, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(5000)

            # 尝试应用时间筛选（一周内）
            self._try_apply_time_filter(page)

            # 滚动加载更多内容
            for page_num in range(max_pages):
                self._extract_api_results()
                logger.info(
                    "第 %d 页: 已采集 %d 条数据",
                    page_num + 1,
                    len(self._collected_posts),
                )

                if len(self._collected_posts) >= self._max_posts:
                    logger.info("已达到关键词 '%s' 的最大采集数上限", keyword)
                    break

                # 滚动到底部加载下一页
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                delay = random.uniform(self._min_delay, self._max_delay)
                logger.debug("等待 %.1f 秒后继续...", delay)
                page.wait_for_timeout(int(delay * 1000))

                # 检查是否还有更多内容
                if not self._has_more_content(page):
                    logger.info("已到达页面底部，结束翻页")
                    break

            # 最后一次提取
            self._extract_api_results()

        except Exception as e:
            logger.error("搜索 '%s' 时出错: %s", keyword, e)
        finally:
            page.close()

        # 为采集到的帖子标记搜索关键词
        for post in self._collected_posts:
            post.keyword_searched = keyword

        logger.info(
            "关键词 '%s' 采集完成，共获取 %d 条数据",
            keyword,
            len(self._collected_posts),
        )
        return self._collected_posts

    def run(self, keywords: list[str], max_pages_per_keyword: int = 3) -> list[PostData]:
        """批量执行多个关键词的搜索采集。

        Returns:
            去重后的帖子列表
        """
        all_posts: dict[str, PostData] = {}  # post_id -> PostData，自动去重

        for i, keyword in enumerate(keywords, 1):
            logger.info("====== 采集进度: %d/%d 关键词 ======", i, len(keywords))
            posts = self.search(keyword, max_pages_per_keyword)
            for post in posts:
                if post.post_id not in all_posts:
                    all_posts[post.post_id] = post
                else:
                    # 合并搜索关键词
                    existing = all_posts[post.post_id]
                    if post.keyword_searched not in existing.keyword_searched:
                        existing.keyword_searched += f",{post.keyword_searched}"

            # 关键词之间增加延迟，避免触发反爬
            if i < len(keywords):
                delay = random.uniform(5, 12)
                logger.info("关键词间休息 %.1f 秒...", delay)
                time.sleep(delay)

        logger.info(
            "全部采集完成！共获取 %d 条去重帖子（去重前 %d 条）",
            len(all_posts),
            sum(len(posts) for posts in [self._collected_posts]),  # 近似值
        )
        return list(all_posts.values())

    def _build_search_url(self, keyword: str) -> str:
        """构造搜索 URL（最热排序 + 视频类型）。"""
        from urllib.parse import quote

        encoded = quote(keyword)
        return (
            f"{SEARCH_URL}?keyword={encoded}"
            f"&sort=popularity_descending"
            f"&type=video"
        )

    def _setup_api_interception(self, page) -> None:
        """拦截搜索 API 的响应，收集结构化数据。"""

        def handle_response(response):
            try:
                url = response.url
                # 小红书的搜索 API 端点
                if "/api/sns/web/v1/search/notes" in url or "/api/sns/web/v1/search" in url:
                    if response.status == 200:
                        data = response.json()
                        if data.get("success") or data.get("data"):
                            self._api_results.append(data)
                            logger.debug("拦截到搜索 API 响应，items: %d", len(
                                data.get("data", {}).get("items", [])
                            ))
            except Exception:
                pass  # 忽略非 JSON 响应

        page.on("response", handle_response)

    def _try_apply_time_filter(self, page) -> None:
        """尝试点击时间筛选按钮，筛选「一周内」的内容。

        小红书的时间筛选在搜索结果的顶部筛选栏中。
        UI 经常变化，这里做 best-effort 处理。
        """
        try:
            # 可能的筛选按钮文本或选择器
            filter_selectors = [
                "text=筛选",
                "text=时间",
                '[class*="filter"]',
                '[class*="Filter"]',
                "text=不限时间",
            ]

            for selector in filter_selectors:
                try:
                    element = page.locator(selector).first
                    if element.is_visible(timeout=2000):
                        element.click()
                        page.wait_for_timeout(1500)
                        logger.debug("点击了筛选按钮: %s", selector)
                        break
                except Exception:
                    continue

            # 尝试选择「一周内」
            time_options = [
                "text=一周内",
                "text=7天内",
                "text=近一周",
                '[data-value*="7"]',
                '[data-value*="week"]',
            ]
            for selector in time_options:
                try:
                    element = page.locator(selector).first
                    if element.is_visible(timeout=2000):
                        element.click()
                        page.wait_for_timeout(3000)
                        logger.info("已应用时间筛选: 一周内")
                        return
                except Exception:
                    continue

            logger.info("未能应用时间筛选，将采集默认排序结果")
        except Exception as e:
            logger.debug("时间筛选处理过程出错（不影响采集）: %s", e)

    def _extract_api_results(self) -> None:
        """从拦截到的 API 响应中提取帖子数据。"""
        while self._api_results:
            data = self._api_results.pop(0)
            posts = self._parse_api_response(data)
            for post in posts:
                # 去重
                if not any(p.post_id == post.post_id for p in self._collected_posts):
                    self._collected_posts.append(post)

    def _parse_api_response(self, data: dict) -> list[PostData]:
        """
        解析搜索 API 的 JSON 响应，提取帖子字段。

        小红书的搜索 API 响应结构大致为:
        {
          "data": {
            "items": [
              {
                "id": "...",
                "note_card": {
                  "display_title": "...",
                  "user": { "nickname": "...", "user_id": "..." },
                  "interact_info": {
                    "liked_count": "...",
                    "comment_count": "...",
                    "collected_count": "..."
                  },
                  "cover": { "url": "..." },
                  "tag_list": [{"name": "..."}, ...],
                  "time": 1234567890
                }
              }
            ]
          }
        }
        """
        results: list[PostData] = []

        try:
            items = data.get("data", {}).get("items", [])
            if not items:
                # 尝试其他可能的路径
                notes = data.get("data", {}).get("notes", [])
                if notes:
                    items = notes

            for item in items:
                try:
                    note = item.get("note_card") or item
                    post_id = item.get("id", "")
                    if not post_id:
                        post_id = note.get("note_id", "")

                    title = note.get("display_title", "")
                    if not title:
                        title = note.get("title", "")

                    user = note.get("user", {})
                    author_name = user.get("nickname", user.get("nick_name", ""))
                    author_id = user.get("user_id", user.get("id", ""))

                    interact = note.get("interact_info", {})
                    likes = self._parse_count(interact.get("liked_count", 0))
                    comments = self._parse_count(interact.get("comment_count", 0))
                    collects = self._parse_count(interact.get("collected_count", 0))

                    cover_info = note.get("cover", {})
                    cover_url = cover_info.get("url", cover_info.get("info_list", [{}])[0].get("url", ""))

                    # 处理标签
                    tags = []
                    tag_list = note.get("tag_list", [])
                    for tag in tag_list:
                        tag_name = tag.get("name", tag.get("tag_name", ""))
                        if tag_name:
                            tags.append(tag_name)

                    # 处理发布时间
                    pub_time = None
                    raw_time = note.get("time", note.get("publish_time", 0))
                    if raw_time:
                        try:
                            if isinstance(raw_time, (int, float)) and raw_time > 1000000000:
                                pub_time = datetime.fromtimestamp(raw_time)
                            elif isinstance(raw_time, str):
                                pub_time = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
                        except (ValueError, OSError):
                            pass

                    if post_id and title:
                        results.append(PostData(
                            post_id=str(post_id),
                            title=title,
                            author_name=author_name,
                            author_id=str(author_id),
                            likes=likes,
                            comments=comments,
                            collects=collects,
                            publish_time=pub_time,
                            cover_url=cover_url,
                            tags=tags,
                        ))
                except Exception as e:
                    logger.debug("解析单条帖子出错: %s", e)
                    continue

        except Exception as e:
            logger.error("解析 API 响应结构时出错: %s", e)

        return results

    @staticmethod
    def _parse_count(value) -> int:
        """解析互动数（可能是 '1.2万' 或 '1234' 这样的格式）。"""
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, str):
            value = value.strip()
            if not value:
                return 0
            try:
                if "万" in value:
                    return int(float(value.replace("万", "")) * 10000)
                if "w" in value.lower():
                    return int(float(value.lower().replace("w", "")) * 10000)
                return int(value)
            except ValueError:
                return 0
        return 0

    def _has_more_content(self, page) -> bool:
        """检查是否还有更多内容可加载。"""
        try:
            # 检查是否出现了「没有更多内容」或加载失败的提示
            end_indicators = [
                "text=没有更多了",
                "text=暂无更多",
                "text=已经到底了",
                '[class*="no-more"]',
                '[class*="loading-error"]',
            ]
            for indicator in end_indicators:
                if page.locator(indicator).first.is_visible(timeout=1000):
                    return False
            return True
        except Exception:
            return True
