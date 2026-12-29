"""保留注册路径及青龙的导入入口。"""

import asyncio
import logging

from src.jobs.task_outcome import TASK_SKIPPED, TaskResult
from src.monitors.weibo.monitor import WeiboMonitor
from src.settings.config import AppConfig, get_config


async def run_weibo_monitor() -> TaskResult:
    """运行微博监控任务（支持配置热重载）。由调度器与注册表调用。"""
    config = await asyncio.to_thread(get_config, reload=False)
    if not config.weibo_uids:
        return TASK_SKIPPED
    logger_instance = logging.getLogger(__name__)
    logger_instance.debug(
        "微博监控：已读取配置快照 (Cookie长度: %s 字符)", len(config.weibo_cookie)
    )
    async with WeiboMonitor(config) as monitor:
        return await monitor.run()


def _get_weibo_trigger_kwargs(config: AppConfig) -> dict:
    """供注册表与配置热重载使用。"""
    return {"seconds": config.weibo_monitor_interval_seconds}


# 自注册到任务注册表（由 src.jobs.registry.discover_and_import 导入时执行）
from src.jobs.registry import register_monitor

register_monitor(
    "weibo_monitor",
    run_weibo_monitor,
    _get_weibo_trigger_kwargs,
    description="微博监控",
)
