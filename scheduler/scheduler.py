"""定时调度器：每周一早上 9:00 触发采集+分析+报告流程。"""

import logging
import time
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

logger = logging.getLogger("xhs_analyzer.scheduler")


class WeeklyScheduler:
    """管理每周定时任务的调度器。"""

    def __init__(self, job_func, day_of_week: str = "mon", hour: int = 9, minute: int = 0):
        """
        Args:
            job_func: 要执行的函数（无参数）
            day_of_week: 星期几 (mon/tue/wed/thu/fri/sat/sun)
            hour: 小时 (0-23)
            minute: 分钟 (0-59)
        """
        day_map = {
            "mon": 0, "tue": 1, "wed": 2, "thu": 3,
            "fri": 4, "sat": 5, "sun": 6,
        }
        day_num = day_map.get(day_of_week.lower(), 0)

        self._scheduler = BackgroundScheduler()
        self._trigger = CronTrigger(day_of_week=day_num, hour=hour, minute=minute)
        self._job_func = job_func

    def start(self) -> None:
        """启动调度器（阻塞运行）。"""
        self._scheduler.add_job(
            self._job_func,
            trigger=self._trigger,
            id="weekly_xhs_report",
            name="小红书每周治愈系IP选题分析",
            replace_existing=True,
        )
        self._scheduler.start()

        next_run = self._scheduler.get_job("weekly_xhs_report").next_run_time
        logger.info("调度器已启动")
        logger.info(
            "下次执行: %s (每周%s %02d:%02d)",
            next_run.strftime("%Y-%m-%d %H:%M:%S") if next_run else "未知",
            self._trigger.fields[4].expressions[0] if self._trigger.fields else "?",
            self._trigger.fields[2].expressions[0] if self._trigger.fields else 0,
            self._trigger.fields[1].expressions[0] if self._trigger.fields else 0,
        )

        try:
            while True:
                time.sleep(60)
        except (KeyboardInterrupt, SystemExit):
            logger.info("收到退出信号，关闭调度器")
            self._scheduler.shutdown()
