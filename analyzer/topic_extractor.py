"""选题关键词提取：jieba 分词、话题标签解析、关键词聚类。"""

import logging
from collections import Counter

import jieba
import jieba.analyse

logger = logging.getLogger("xhs_analyzer.analyzer.topic_extractor")

# 自定义标点/停用词补充
EXTRA_STOP_WORDS = {
    "的", "了", "在", "是", "我", "有", "和", "就", "不", "人", "都", "一",
    "一个", "上", "也", "很", "到", "说", "要", "去", "你", "会", "着",
    "没有", "看", "好", "自己", "这", "他", "她", "它", "们", "那", "些",
    "什么", "怎么", "哪", "吗", "呢", "吧", "啊", "哦", "嗯", "哈",
    "真的", "太", "超", "最", "更", "非常", "比较",
    "可以", "能", "能够", "应该", "需要", "想", "让", "把", "被", "给",
    "今天", "昨天", "明天", "现在", "以前", "以后", "时候",
    "为什么", "因为", "所以", "但是", "虽然", "如果", "还是", "只是",
    "这个", "那个", "哪个", "这样", "那样", "一样",
    "点", "次", "下", "个", "只", "条", "张",
    "分享", "记录", "日常", "生活", "喜欢", "感觉", "好像",
    "治愈", "系",  # 保留这些作为有效关键词
}

# 确保 jieba 不把"治愈系"拆开
jieba.suggest_freq("治愈系", True)
jieba.suggest_freq("治愈系IP", True)


def extract_keywords(title: str, topk: int = 10) -> list[tuple[str, float]]:
    """从标题中提取关键词（TF-IDF 加权）。

    Returns:
        [(关键词, 权重), ...] 按权重降序排列
    """
    # 使用 TF-IDF 提取关键词
    keywords = jieba.analyse.extract_tags(
        title,
        topK=topk,
        withWeight=True,
    )
    # 过滤停用词
    filtered = [
        (word, weight)
        for word, weight in keywords
        if word.strip() not in EXTRA_STOP_WORDS and len(word.strip()) >= 2
    ]
    return filtered


def extract_tags_from_title(title: str) -> list[str]:
    """从标题中提取 #话题标签。"""
    import re
    tags = re.findall(r"#(\w+)", title)
    return tags


def extract_all_keywords(titles: list[str], topk: int = 30) -> list[tuple[str, int]]:
    """从一组标题中提取聚合关键词（词频统计）。

    Returns:
        [(关键词, 出现次数), ...] 按词频降序排列
    """
    word_counter = Counter()

    for title in titles:
        keywords = jieba.analyse.extract_tags(title, topK=10, withWeight=False)
        for word in keywords:
            if word.strip() not in EXTRA_STOP_WORDS and len(word.strip()) >= 2:
                word_counter[word] += 1

    return word_counter.most_common(topk)


def cluster_topics(
    posts_data: list[dict],
    min_cooccurrence: int = 2,
) -> list[dict]:
    """
    对帖子进行选题聚类。

    将包含相同关键词的帖子聚合在一起，形成「选题簇」。
    每个帖子数据结构: {post_id, title, keywords: [(word, weight), ...], hot_score}

    Args:
        posts_data: 帖子数据列表，每个元素需包含 keywords 字段
        min_cooccurrence: 最少共同出现次数阈值

    Returns:
        [{topic, post_count, total_hot_score, avg_hot_score, posts, keywords}, ...]
        按 total_hot_score 降序排列
    """
    # 建立关键词 -> 帖子的映射
    word_to_posts: dict[str, set[int]] = {}
    post_index: dict[int, dict] = {}

    for idx, post in enumerate(posts_data):
        post_index[idx] = post
        for word, _ in post.get("keywords", []):
            if word not in word_to_posts:
                word_to_posts[word] = set()
            word_to_posts[word].add(idx)

    # 对于每个关键词，如果覆盖的帖子数 >= min_cooccurrence，形成一个选题簇
    topics: dict[str, dict] = {}

    for word, post_indices in word_to_posts.items():
        if len(post_indices) >= min_cooccurrence:
            related_posts = [post_index[i] for i in post_indices]
            total_hot = sum(p.get("hot_score", 0) for p in related_posts)
            topics[word] = {
                "topic": word,
                "post_count": len(related_posts),
                "total_hot_score": round(total_hot, 1),
                "avg_hot_score": round(total_hot / len(related_posts), 1) if related_posts else 0,
                "post_ids": [p["post_id"] for p in related_posts],
                "sample_titles": [p["title"][:40] for p in related_posts[:3]],
            }

    # 合并相似选题（如 "动画" 和 "动画片"）
    merged = _merge_similar_topics(list(topics.values()))

    # 按总热度排序
    merged.sort(key=lambda x: x["total_hot_score"], reverse=True)
    return merged


def _merge_similar_topics(topics: list[dict]) -> list[dict]:
    """合并包含关系的选题簇（如 '治愈动画' 包含 '动画'）。"""
    if len(topics) <= 1:
        return topics

    merged = []
    merged_set = set()

    for i, topic in enumerate(topics):
        if i in merged_set:
            continue
        for j, other in enumerate(topics):
            if j <= i or j in merged_set:
                continue
            # 如果 topic 名称是 other 的子串，则将 other 合并进 topic
            if topic["topic"] in other["topic"] and len(topic["topic"]) < len(other["topic"]):
                topic["post_count"] += other["post_count"]
                topic["total_hot_score"] += other["total_hot_score"]
                topic["avg_hot_score"] = round(
                    topic["total_hot_score"] / topic["post_count"], 1
                ) if topic["post_count"] else 0
                topic["post_ids"].extend(other["post_ids"])
                topic["sample_titles"].extend(other["sample_titles"][:2])
                merged_set.add(j)

        merged.append(topic)

    return merged
