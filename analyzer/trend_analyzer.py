"""趋势分析：热度评分、爆火判定、周环比、选题建议生成。"""

import logging
import math
from datetime import datetime, timedelta

from analyzer.topic_extractor import (
    extract_keywords,
    extract_all_keywords,
    cluster_topics,
)

logger = logging.getLogger("xhs_analyzer.analyzer.trend_analyzer")


def calc_hot_score(likes: int, comments: int, collects: int, publish_time: datetime = None,
                   comment_weight: int = 3, collect_weight: int = 5) -> float:
    """
    计算帖子热度分。

    公式: 热度分 = (点赞 + 评论×comment_weight + 收藏×collect_weight) / ln(距今天数 + 1)

    评论和收藏的权重更高（用户投入度更深）。
    时间衰减避免旧帖霸榜。
    """
    engagement = likes + comments * comment_weight + collects * collect_weight

    if publish_time:
        days_ago = (datetime.now() - publish_time).days
        days_ago = max(0, days_ago)
    else:
        days_ago = 0

    decay = math.log(days_ago + 2)  # +2 保证 ≥ ln(2) ≈ 0.69
    return round(engagement / decay, 2)


def analyze_posts(
    posts: list,
    hot_threshold_percentile: int = 80,
    comment_weight: int = 3,
    collect_weight: int = 5,
) -> list[dict]:
    """
    对帖子列表进行热度分析。

    Args:
        posts: Post ORM 对象列表
        hot_threshold_percentile: 爆火阈值百分位
        comment_weight: 评论权重
        collect_weight: 收藏权重

    Returns:
        增强后的帖子分析列表 [{post_id, title, ... , hot_score, is_hot, keywords}]
    """
    results = []

    for post in posts:
        hot_score = calc_hot_score(
            post.likes, post.comments, post.collects,
            post.publish_time, comment_weight, collect_weight,
        )
        keywords = extract_keywords(post.title, topk=8)

        results.append({
            "post_id": post.post_id,
            "title": post.title,
            "author_name": post.author_name,
            "likes": post.likes,
            "comments": post.comments,
            "collects": post.collects,
            "publish_time": post.publish_time,
            "cover_url": post.cover_url,
            "tags": post.tags,
            "url": f"https://www.xiaohongshu.com/explore/{post.post_id}",
            "hot_score": hot_score,
            "keywords": keywords,
            "is_hot": False,  # 稍后标记
        })

    if not results:
        return results

    # 计算爆火阈值（top N%）
    hot_scores = sorted(r["hot_score"] for r in results)
    threshold_idx = int(len(hot_scores) * (hot_threshold_percentile / 100))
    threshold_score = hot_scores[threshold_idx] if threshold_idx < len(hot_scores) else 0

    # 标记爆火帖子
    for r in results:
        r["is_hot"] = r["hot_score"] >= threshold_score

    hot_count = sum(1 for r in results if r["is_hot"])
    logger.info(
        "热度分析完成: %d 条帖子, 爆火阈值 %.1f, %d 条标记为爆火",
        len(results), threshold_score, hot_count,
    )
    return results


def detect_trending_topics(
    current_posts: list[dict],
    prev_hot_topics: list[dict] | None = None,
    wow_growth_threshold: float = 0.5,
) -> list[dict]:
    """
    检测爆火选题。

    1. 绝对阈值：热度分在 top N% 的帖子聚类
    2. 相对阈值：与上周相比，同一选题簇帖子数环比增长 > 50%

    Args:
        current_posts: 本周帖子分析结果（含 keywords 和 hot_score）
        prev_hot_topics: 上周的热门选题簇
        wow_growth_threshold: 周环比增长阈值

    Returns:
        爆火选题列表 [{topic, post_count, total_hot_score, avg_hot_score, ...}]
    """
    # 只用热门帖子做聚类
    hot_posts = [p for p in current_posts if p.get("is_hot", False)]
    if not hot_posts:
        hot_posts = sorted(current_posts, key=lambda p: p.get("hot_score", 0), reverse=True)[:20]

    # 选题聚类
    topics = cluster_topics(hot_posts, min_cooccurrence=2)

    # 标记趋势（周环比增长）
    if prev_hot_topics:
        prev_topic_map = {t["topic"]: t["post_count"] for t in prev_hot_topics}
        for topic in topics:
            prev_count = prev_topic_map.get(topic["topic"], 0)
            if prev_count > 0:
                topic["wow_growth"] = round(
                    (topic["post_count"] - prev_count) / prev_count, 2
                )
                topic["is_trending"] = topic["wow_growth"] >= wow_growth_threshold
            else:
                topic["wow_growth"] = None  # 新选题
                topic["is_trending"] = True  # 新出现的选题也标记为趋势
            topic["prev_week_count"] = prev_count
    else:
        for topic in topics:
            topic["wow_growth"] = None
            topic["is_trending"] = True
            topic["prev_week_count"] = 0

    # 标记爆火（满足任一条件）
    for topic in topics:
        topic["is_explosive"] = (
            topic.get("is_trending", False) or
            topic.get("avg_hot_score", 0) > 0
        )

    # 排序：爆火的排前面，按总热度降序
    topics.sort(key=lambda t: (t.get("is_explosive", False), t["total_hot_score"]), reverse=True)
    return topics


def generate_topic_suggestions(
    trending_topics: list[dict],
    top_n: int = 5,
) -> list[str]:
    """根据爆火选题生成创作建议。

    Returns:
        建议文案列表
    """
    if not trending_topics:
        return ["本周暂无明显的爆火选题数据，建议持续关注治愈系IP方向的内容"]

    suggestions = []
    hot_topics = [t for t in trending_topics if t.get("is_explosive")][:top_n]

    for i, topic in enumerate(hot_topics, 1):
        topic_name = topic["topic"]
        post_count = topic["post_count"]
        avg_score = topic.get("avg_hot_score", 0)
        growth = topic.get("wow_growth")

        if growth is not None and growth > 0:
            suggestion = (
                f"选题 #{i}：「{topic_name}」"
                f"—— 本周有 {post_count} 个热门相关内容，"
                f"平均热度 {avg_score:.0f}，环比增长 {growth:.0%}。"
                f"建议围绕「{topic_name}」创作差异化的治愈系IP视频。"
            )
        elif growth is None:
            suggestion = (
                f"选题 #{i}：「{topic_name}」"
                f"—— 新晋热门方向，{post_count} 个内容获得高互动。"
                f"建议尽早入局，抢占先发优势。"
            )
        else:
            suggestion = (
                f"选题 #{i}：「{topic_name}」"
                f"—— 持续热门方向，{post_count} 个高热度内容。"
                f"建议寻找该选题下的细分角度，做出差异化。"
            )
        suggestions.append(suggestion)

    # 如果有足够的建议，添加一条通用建议
    if len(suggestions) >= 3:
        top_words = [t["topic"] for t in hot_topics[:3]]
        suggestions.append(
            f"综合建议：本周治愈系IP的热度集中在 "
            f"{'、'.join(top_words)} 等方向，"
            f"建议创作时注意结合自身IP特色，避免同质化。"
        )

    return suggestions


def calculate_weekly_summary(analyzed_posts: list[dict]) -> dict:
    """计算本周数据摘要。

    Returns:
        {total_posts, avg_hot_score, hot_posts_count, avg_likes, avg_comments, avg_collects}
    """
    if not analyzed_posts:
        return {
            "total_posts": 0,
            "avg_hot_score": 0,
            "hot_posts_count": 0,
            "avg_likes": 0,
            "avg_comments": 0,
            "avg_collects": 0,
        }

    total = len(analyzed_posts)
    avg_hot = sum(p["hot_score"] for p in analyzed_posts) / total
    hot_count = sum(1 for p in analyzed_posts if p.get("is_hot", False))
    avg_likes = sum(p["likes"] for p in analyzed_posts) / total
    avg_comments = sum(p["comments"] for p in analyzed_posts) / total
    avg_collects = sum(p["collects"] for p in analyzed_posts) / total

    return {
        "total_posts": total,
        "avg_hot_score": round(avg_hot, 1),
        "hot_posts_count": hot_count,
        "avg_likes": round(avg_likes, 1),
        "avg_comments": round(avg_comments, 1),
        "avg_collects": round(avg_collects, 1),
    }


def get_week_keywords_cloud(analyzed_posts: list[dict], topk: int = 50) -> list[tuple[str, int]]:
    """获取生成词云所需的关键词频率数据。"""
    titles = [p["title"] for p in analyzed_posts]
    return extract_all_keywords(titles, topk=topk)
