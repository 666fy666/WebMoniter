"""
任务注册表 - 统一注册监控任务与定时任务。

新增监控/定时任务步骤：
1. 在 src/monitors/ 或 src/tasks/ 下实现任务模块（见 docs/SECONDARY_DEVELOPMENT.md）
2. 在 src/jobs/metadata.py 的 MONITOR_SPECS 或 TASK_SPECS 中添加 TaskSpec
3. 在任务模块内调用 register_monitor() 或 register_task() 完成注册

MONITOR_MODULES / TASK_MODULES 由 metadata 生成并在本模块兼容导出。
"""

import functools
import importlib
import logging
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from src.jobs.enable_fields import MONITOR_JOB_ENABLE_FIELD_MAP, TASK_JOB_ENABLE_FIELD_MAP
from src.jobs.log_manager import LogManager, TaskLogFilter, _current_job_id
from src.jobs.metadata import MONITOR_MODULES, TASK_MODULES
from src.jobs.task_outcome import TASK_SKIPPED, TASK_SUCCESS, TaskOutcome
from src.settings.config import AppConfig, get_config

logger = logging.getLogger(__name__)


@dataclass
class JobDescriptor:
    """任务描述：用于调度器注册与热重载时更新触发参数"""

    job_id: str
    run_func: Callable[[], Awaitable[TaskOutcome | None]]
    trigger: str  # "interval" | "cron"
    get_trigger_kwargs: Callable[[AppConfig], dict[str, Any]]
    description: str = ""
    # 原始执行函数（未包装），用于手动触发时绕过"当天已运行则跳过"检查
    original_run_func: Callable[[], Awaitable[TaskOutcome | None]] | None = field(default=None)
    # 是否参与项目启动后的首轮执行；监控与既有任务默认保持原行为
    run_on_startup: bool = True


MONITOR_JOBS: list[JobDescriptor] = []
TASK_JOBS: list[JobDescriptor] = []


def _upsert_job(jobs: list[JobDescriptor], descriptor: JobDescriptor) -> None:
    """Register a job once; module reloads replace the existing descriptor."""
    for idx, existing in enumerate(jobs):
        if existing.job_id == descriptor.job_id:
            jobs[idx] = descriptor
            return
    jobs.append(descriptor)


@asynccontextmanager
async def _task_logging_context(job_id: str):
    """
    异步上下文管理器：在任务执行期间挂载专属日志文件处理器，
    通过 TaskLogFilter + _current_job_id 保证并发任务日志隔离。
    """
    log_manager = LogManager()
    handler = log_manager.setup_task_file_logging(job_id)
    handler.addFilter(TaskLogFilter(job_id))
    logging.root.addHandler(handler)
    token = _current_job_id.set(job_id)
    try:
        yield
    finally:
        _current_job_id.reset(token)
        try:
            logging.root.removeHandler(handler)
            handler.close()
        except Exception as e:
            logger.debug("移除任务日志处理器时出错（可忽略）: %s", e)


async def run_task_with_logging(
    job_id: str, run_func: Callable[[], Awaitable[TaskOutcome | None]]
) -> TaskOutcome | None:
    """
    在任务专属日志支持下执行任务。用于手动触发时确保也写入任务专属日志文件。
    """
    async with _task_logging_context(job_id):
        return await run_func()


def monitor_job_enabled(job_id: str, config: AppConfig) -> bool:
    """监控类任务是否在配置中启用（未映射的 job_id 视为始终启用）。"""
    enable_field = MONITOR_JOB_ENABLE_FIELD_MAP.get(job_id)
    return enable_field is None or getattr(config, enable_field, True)


def task_job_enabled(job_id: str, config: AppConfig) -> bool:
    """定时类任务是否在配置中启用。"""
    if job_id == "demo_task":
        plug = (getattr(config, "plugins", None) or {}).get("demo_task") or {}
        return bool(plug.get("enable", False))
    enable_field = TASK_JOB_ENABLE_FIELD_MAP.get(job_id)
    if enable_field is None:
        return True
    return bool(getattr(config, enable_field, False))


def register_monitor(
    job_id: str,
    run_func: Callable[[], Awaitable[TaskOutcome]],
    get_trigger_kwargs: Callable[[AppConfig], dict[str, Any]],
    *,
    description: str = "",
) -> None:
    """
    注册一个监控任务（间隔触发）。
    应在监控模块加载时调用，例如：register_monitor("huya_monitor", run_huya_monitor, lambda c: {"seconds": c.huya_monitor_interval_seconds})
    """

    @functools.wraps(run_func)
    async def wrapped_run_func() -> TaskOutcome:
        config = get_config()
        if not monitor_job_enabled(job_id, config):
            logger.debug("%s: 当前配置未启用，跳过执行", job_id)
            return TASK_SKIPPED
        async with _task_logging_context(job_id):
            return await run_func()

    _upsert_job(
        MONITOR_JOBS,
        JobDescriptor(
            job_id=job_id,
            run_func=wrapped_run_func,
            trigger="interval",
            get_trigger_kwargs=get_trigger_kwargs,
            description=description or f"任务 {job_id}",
            original_run_func=run_func,
        ),
    )
    logger.debug("已注册监控任务: %s", job_id)


def register_task(
    job_id: str,
    run_func: Callable[[], Awaitable[TaskOutcome]],
    get_trigger_kwargs: Callable[[AppConfig], dict[str, Any]],
    *,
    skip_if_run_today: bool = True,
    run_on_startup: bool = True,
    description: str = "",
) -> None:
    """
    注册一个定时任务（Cron 触发）。
    应在任务模块加载时调用，例如：register_task("ikuuu_checkin", run_checkin_once, lambda c: {"hour": h, "minute": m})

    Args:
        job_id: 任务唯一标识
        run_func: 任务执行函数
        get_trigger_kwargs: 获取触发参数的函数
        skip_if_run_today: 是否在当天已运行过时跳过（默认 True）
        run_on_startup: 是否在项目启动首轮执行（默认 True）
        description: Web 任务列表展示文案
    """
    from src.storage.database import has_run_today as check_run_today
    from src.storage.database import mark_as_run_today

    @functools.wraps(run_func)
    async def wrapped_run_func() -> TaskOutcome:
        config = get_config()
        if not task_job_enabled(job_id, config):
            logger.debug("%s: 当前配置未启用，跳过调度执行", job_id)
            return TASK_SKIPPED

        if skip_if_run_today and await check_run_today(job_id):
            logger.info("%s: 当天已经运行过了，跳过该任务", job_id)
            return TASK_SKIPPED

        async with _task_logging_context(job_id):
            result = await run_func()
            if skip_if_run_today and result is TASK_SUCCESS:
                await mark_as_run_today(job_id)
            return result

    _upsert_job(
        TASK_JOBS,
        JobDescriptor(
            job_id=job_id,
            run_func=wrapped_run_func,
            trigger="cron",
            get_trigger_kwargs=get_trigger_kwargs,
            description=description or f"任务 {job_id}",
            original_run_func=run_func,
            run_on_startup=run_on_startup,
        ),
    )
    logger.debug(
        "已注册定时任务: %s (skip_if_run_today=%s, run_on_startup=%s)",
        job_id,
        skip_if_run_today,
        run_on_startup,
    )


def get_registered_task(job_id: str) -> JobDescriptor | None:
    """按 job_id 查找已注册的定时任务（青龙 CLI 等场景使用）。"""
    for job in TASK_JOBS:
        if job.job_id == job_id:
            return job
    return None


def discover_and_import_tasks_only() -> None:
    """仅导入 TASK_MODULES，供青龙 CLI 等轻量场景使用。"""
    for mod_name in TASK_MODULES:
        try:
            importlib.import_module(mod_name)
        except Exception as e:
            logger.warning("导入任务模块 %s 失败: %s", mod_name, e)


def discover_and_import() -> None:
    """
    按 MONITOR_MODULES 与 TASK_MODULES 导入模块，触发各模块内的 register_monitor/register_task 调用。
    主入口在启动调度前调用一次即可。
    """
    for mod_name in MONITOR_MODULES + TASK_MODULES:
        try:
            importlib.import_module(mod_name)
        except Exception as e:
            logger.warning("导入任务模块 %s 失败: %s", mod_name, e)
