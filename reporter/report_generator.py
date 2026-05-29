"""HTML 报告生成：渲染模板、输出周报文件。"""

import json
import logging
import re
from datetime import datetime
from pathlib import Path

logger = logging.getLogger("xhs_analyzer.reporter")

TEMPLATE_DIR = Path(__file__).parent / "templates"
REPORT_DIR = Path(__file__).parent.parent / "reports"


def _render_template(template_content: str, data: dict) -> str:
    """
    简易模板引擎，支持:
    - {{ var }} 变量替换
    - {{#each list}}...{{/each}} 循环
    - {{#if cond}}...{{/if}} 条件
    - 点号路径访问: {{ summary.total_posts }}
    """
    result = template_content

    # 处理 each 循环块
    each_pattern = r'\{\{#each\s+(\w+)\}\}(.*?)\{\{/each\}\}'
    while re.search(each_pattern, result, re.DOTALL):
        def replace_each(match):
            list_name = match.group(1)
            block = match.group(2)
            items = data.get(list_name, [])
            rendered = ""
            for idx, item in enumerate(items):
                part = block
                # 替换 @index
                part = part.replace("{{ @index }}", str(idx))
                # 替换 this 引用
                if isinstance(item, dict):
                    for key, val in item.items():
                        part = part.replace(f"{{{{ this.{key} }}}}", str(val) if val is not None else "")
                else:
                    part = part.replace("{{ this }}", str(item))
                # 处理内层变量
                part = _resolve_vars(part, data)
                rendered += part
            return rendered
        result = re.sub(each_pattern, replace_each, result, flags=re.DOTALL)

    # 处理 if 条件块 (简易版)
    if_pattern = r'\{\{#if\s+\((\w+)\s+(\w+)\s+(\d+)\)\}\}(.*?)\{\{/if\}\}'
    def replace_if(match):
        var_a = match.group(1)
        op = match.group(2)
        var_b = match.group(3)
        block = match.group(4)
        val_a = data.get("__context__", {}).get(var_a, 0)
        try:
            val_a = int(val_a)
        except (ValueError, TypeError):
            val_a = 0
        val_b = int(var_b)
        condition = False
        if op == "lt":
            condition = val_a < val_b
        elif op == "gt":
            condition = val_a > val_b
        if condition:
            return _resolve_vars(block, data)
        return ""
    result = re.sub(if_pattern, replace_if, result, flags=re.DOTALL)

    # 处理简单变量
    result = _resolve_vars(result, data)
    return result


def _resolve_vars(text: str, data: dict) -> str:
    """替换 {{ var }} 和 {{ var.sub }} 模板变量。"""
    var_pattern = r'\{\{\s*([\w.]+)\s*\}\}'
    def replace_var(match):
        path = match.group(1).strip()
        value = _get_nested(data, path)
        if value is None:
            return ""
        if isinstance(value, (list, dict)):
            return json.dumps(value, ensure_ascii=False)
        return str(value)
    return re.sub(var_pattern, replace_var, text)


def _get_nested(data: dict, path: str, default=None):
    """通过点号路径获取嵌套字典值。"""
    keys = path.split(".")
    current = data
    for key in keys:
        if isinstance(current, dict):
            current = current.get(key)
        else:
            return default
    return current if current is not None else default


def generate_report(
    week_label: str,
    summary: dict,
    top_posts: list[dict],
    trending_topics: list[dict],
    wordcloud_data: list[tuple],
    suggestions: list[str],
    output_dir: str = None,
) -> str:
    """
    生成 HTML 周报。

    Args:
        week_label: 周标签 (如 "2026-W22")
        summary: 数据摘要
        top_posts: TOP N 帖子列表
        trending_topics: 趋势选题列表
        wordcloud_data: 词云数据 [(词, 频率), ...]
        suggestions: 创作建议列表
        output_dir: 输出目录

    Returns:
        生成的报告文件路径
    """
    template_path = TEMPLATE_DIR / "weekly_report.html"
    with open(template_path, "r", encoding="utf-8") as f:
        template = f.read()

    # 准备模板数据
    topic_chart_data = [
        {"topic": t["topic"][:8], "total_hot_score": t["total_hot_score"]}
        for t in trending_topics[:10]
    ]

    # 为 top_posts 添加上下文变量供模板使用
    template_data = {
        "week_label": week_label,
        "report_time": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "summary": summary,
        "top_posts": top_posts,
        "trending_topics": trending_topics[:15],
        "wordcloud_data": json.dumps(
            [{"name": w, "value": c} for w, c in wordcloud_data],
            ensure_ascii=False,
        ),
        "topic_chart_data": json.dumps(topic_chart_data, ensure_ascii=False),
        "suggestions": suggestions,
        "__context__": {},  # 用于 if 条件
    }

    html = _render_template(template, template_data)

    # 保存报告
    output_path = Path(output_dir or REPORT_DIR)
    output_path.mkdir(parents=True, exist_ok=True)
    filename = f"{week_label}_report.html"
    filepath = output_path / filename

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(html)

    logger.info("周报已生成: %s", filepath)
    return str(filepath)
