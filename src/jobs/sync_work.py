"""同步平台操作的取消边界。"""

import asyncio
import logging
import time
from collections.abc import Callable
from threading import Event
from typing import ParamSpec, TypeVar

from src.observability import metrics

P = ParamSpec("P")
T = TypeVar("T")


async def run_sync_guarded(func: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
    """取消协程不能停止已运行的线程，保留外层任务的去重和并发名额。"""
    loop = asyncio.get_running_loop()
    submitted = time.monotonic()
    cancelled = Event()

    def execute() -> T:
        loop.call_soon_threadsafe(
            metrics.executor_waits.append, (time.monotonic() - submitted) * 1000
        )
        if cancelled.is_set():
            raise asyncio.CancelledError
        return func(*args, **kwargs)

    work = asyncio.create_task(asyncio.to_thread(execute))
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        cancelled.set()
        if not work.done():
            metrics.counts["sync_draining"] += 1
            logging.getLogger(__name__).warning("任务已取消，等待同步操作结束")
            try:
                while not work.done():
                    try:
                        await asyncio.shield(work)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
            finally:
                metrics.counts["sync_draining"] -= 1
        if not work.cancelled():
            work.exception()
        raise
