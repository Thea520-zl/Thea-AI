#!/usr/bin/env python3
"""小红书治愈系IP · 每周爆火选题分析工具

用法:
    python main.py login      首次登录（扫码保存session）
    python main.py run        手动执行采集+分析+报告
    python main.py report     仅生成报告（基于已有数据）
    python main.py schedule   启动每周一定时调度
"""

import sys
import logging
from pathlib import Path

import yaml

from utils.logger import setup_logger

logger = None  # 延迟初始化


def load_config(config_path: str = None) -> dict:
    """加载 YAML 配置文件。"""
    path = Path(config_path or Path(__file__).parent / "config.yaml")
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def cmd_login(config: dict) -> None:
    """执行登录命令：打开浏览器、扫码登录、保存 session。"""
    from crawler.browser import BrowserManager
    from crawler.login import LoginManager

    headless = config.get("crawler", {}).get("headless", False)
    bm = BrowserManager(headless=headless)
    bm.start()
    try:
        lm = LoginManager(bm)
        success = lm.login()
        if success:
            logger.info("登录成功！session 已保存，下次可直接执行采集任务。")
        else:
            logger.error("登录失败，请重试。")
    finally:
        bm.stop()


def cmd_run(config: dict) -> None:
    """执行完整的采集 → 分析 → 报告流程。"""
    from crawler.browser import BrowserManager
    from crawler.login import LoginManager
    from crawler.scraper import Scraper
    from storage.database import init_db, get_session, save_post, save_weekly_report, get_week_label, get_posts_by_week, get_latest_report
    from analyzer.trend_analyzer import (
        analyze_posts, detect_trending_topics, generate_topic_suggestions,
        calculate_weekly_summary, get_week_keywords_cloud,
    )
    from reporter.report_generator import generate_report

    keywords = config.get("keywords", ["治愈系IP"])
    crawler_conf = config.get("crawler", {})
    analyzer_conf = config.get("analyzer", {})
    report_conf = config.get("report", {})

    # 1. 初始化数据库
    init_db()

    # 2. 启动浏览器
    bm = BrowserManager(headless=crawler_conf.get("headless", True))
    bm.start()

    try:
        # 3. 检查登录状态
        lm = LoginManager(bm)
        if not bm.has_session():
            logger.error("未找到登录状态，请先执行: python main.py login")
            return

        if not lm.check_login():
            logger.error("登录状态已过期，请重新执行: python main.py login")
            return

        # 4. 采集数据
        scraper = Scraper(
            bm,
            min_delay=crawler_conf.get("min_delay", 3),
            max_delay=crawler_conf.get("max_delay", 8),
            max_posts_per_keyword=crawler_conf.get("max_posts_per_keyword", 50),
        )
        posts = scraper.run(
            keywords,
            max_pages_per_keyword=crawler_conf.get("max_pages_per_keyword", 3),
        )

        if not posts:
            logger.warning("未采集到任何数据，请检查网络或关键词设置")
            return

        # 5. 存入数据库
        week_label = get_week_label()
        session = get_session()
        try:
            saved_count = 0
            for post_data in posts:
                save_post(session, post_data, week_label=week_label)
                saved_count += 1
            session.commit()
            logger.info("已保存 %d 条帖子到数据库（当前周: %s）", saved_count, week_label)
        except Exception as e:
            session.rollback()
            logger.error("数据库写入失败: %s", e)
            return
        finally:
            session.close()

        # 6. 分析数据
        session = get_session()
        try:
            week_posts = get_posts_by_week(session, week_label, limit=200)
            if not week_posts:
                logger.warning("当前周无数据可分析")
                return

            analyzed = analyze_posts(
                week_posts,
                hot_threshold_percentile=analyzer_conf.get("hot_threshold_percentile", 80),
                comment_weight=analyzer_conf.get("comment_weight", 3),
                collect_weight=analyzer_conf.get("collect_weight", 5),
            )

            # 获取上周选题用于趋势对比
            prev_topics = None
            prev_report = get_latest_report(session)
            if prev_report and prev_report.hot_topics:
                prev_topics = prev_report.hot_topics

            trending = detect_trending_topics(
                analyzed,
                prev_hot_topics=prev_topics,
                wow_growth_threshold=analyzer_conf.get("wow_growth_threshold", 0.5),
            )

            summary = calculate_weekly_summary(analyzed)
            wordcloud_data = get_week_keywords_cloud(analyzed)
            suggestions = generate_topic_suggestions(
                trending,
                top_n=report_conf.get("suggested_topics_count", 5),
            )

            # 7. 生成报告
            top_n = report_conf.get("top_n", 10)
            top_posts = sorted(analyzed, key=lambda p: p["hot_score"], reverse=True)[:top_n]

            report_path = generate_report(
                week_label=week_label,
                summary=summary,
                top_posts=top_posts,
                trending_topics=trending,
                wordcloud_data=wordcloud_data,
                suggestions=suggestions,
                output_dir=report_conf.get("output_dir", "reports"),
            )

            # 8. 保存报告记录
            top_post_ids = [p["post_id"] for p in top_posts]
            save_weekly_report(
                session,
                week_label=week_label,
                total_posts=summary["total_posts"],
                avg_hot_score=summary["avg_hot_score"],
                hot_topics=trending[:10],
                top_post_ids=top_post_ids,
                report_path=report_path,
            )
            session.commit()

            logger.info("=" * 50)
            logger.info("报告生成完毕！")
            logger.info("周标签: %s", week_label)
            logger.info("帖子总数: %d", summary["total_posts"])
            logger.info("爆火帖子: %d", summary["hot_posts_count"])
            logger.info("爆火选题: %d 个", len([t for t in trending if t.get("is_explosive")]))
            logger.info("报告位置: %s", report_path)
            logger.info("=" * 50)

        finally:
            session.close()

    finally:
        bm.stop()


def cmd_report(config: dict) -> None:
    """仅基于已有数据库数据生成报告。"""
    from storage.database import init_db, get_session, get_posts_by_week, get_week_label, get_latest_report, save_weekly_report
    from analyzer.trend_analyzer import (
        analyze_posts, detect_trending_topics, generate_topic_suggestions,
        calculate_weekly_summary, get_week_keywords_cloud,
    )
    from reporter.report_generator import generate_report

    analyzer_conf = config.get("analyzer", {})
    report_conf = config.get("report", {})

    init_db()
    week_label = get_week_label()
    session = get_session()

    try:
        week_posts = get_posts_by_week(session, week_label, limit=200)
        if not week_posts:
            logger.warning("当前周 (%s) 无数据，请先执行: python main.py run", week_label)
            return

        analyzed = analyze_posts(
            week_posts,
            hot_threshold_percentile=analyzer_conf.get("hot_threshold_percentile", 80),
            comment_weight=analyzer_conf.get("comment_weight", 3),
            collect_weight=analyzer_conf.get("collect_weight", 5),
        )

        prev_topics = None
        prev_report = get_latest_report(session)
        if prev_report and prev_report.hot_topics:
            prev_topics = prev_report.hot_topics

        trending = detect_trending_topics(
            analyzed,
            prev_hot_topics=prev_topics,
            wow_growth_threshold=analyzer_conf.get("wow_growth_threshold", 0.5),
        )

        summary = calculate_weekly_summary(analyzed)
        wordcloud_data = get_week_keywords_cloud(analyzed)
        suggestions = generate_topic_suggestions(
            trending,
            top_n=report_conf.get("suggested_topics_count", 5),
        )

        top_n = report_conf.get("top_n", 10)
        top_posts = sorted(analyzed, key=lambda p: p["hot_score"], reverse=True)[:top_n]

        report_path = generate_report(
            week_label=week_label,
            summary=summary,
            top_posts=top_posts,
            trending_topics=trending,
            wordcloud_data=wordcloud_data,
            suggestions=suggestions,
            output_dir=report_conf.get("output_dir", "reports"),
        )

        top_post_ids = [p["post_id"] for p in top_posts]
        save_weekly_report(
            session,
            week_label=week_label,
            total_posts=summary["total_posts"],
            avg_hot_score=summary["avg_hot_score"],
            hot_topics=trending[:10],
            top_post_ids=top_post_ids,
            report_path=report_path,
        )
        session.commit()

        logger.info("报告已生成: %s", report_path)

    finally:
        session.close()


def cmd_schedule(config: dict) -> None:
    """启动后台定时调度器。"""
    from scheduler.scheduler import WeeklyScheduler

    schedule_conf = config.get("schedule", {})
    day = schedule_conf.get("day_of_week", "mon")
    hour = schedule_conf.get("hour", 9)
    minute = schedule_conf.get("minute", 0)

    def job():
        logger.info("===== 定时任务触发 =====")
        try:
            cmd_run(config)
        except Exception as e:
            logger.error("定时任务执行失败: %s", e, exc_info=True)

    scheduler = WeeklyScheduler(job, day_of_week=day, hour=hour, minute=minute)
    scheduler.start()


def main():
    global logger
    logger = setup_logger(log_file="logs/xhs_analyzer.log")

    if len(sys.argv) < 2:
        print(__doc__)
        return

    command = sys.argv[1].lower()
    config = load_config()

    commands = {
        "login": cmd_login,
        "run": cmd_run,
        "report": cmd_report,
        "schedule": cmd_schedule,
    }

    if command not in commands:
        print(f"未知命令: {command}")
        print(__doc__)
        return

    commands[command](config)


if __name__ == "__main__":
    main()
