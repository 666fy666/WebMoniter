"""下载和解码分别限流，线程完成文件操作后才能清理临时目录。"""

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import Context
from pathlib import Path
from threading import Lock

from PIL import Image

MAX_BYTES = 16 * 1024 * 1024
MAX_PIXELS = 24_000_000
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="media")


async def media_io(func, *args):
    future = asyncio.get_running_loop().run_in_executor(_pool, func, *args)
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        await asyncio.gather(future, return_exceptions=True)
        raise


_usage_lock = Lock()
_usage_snapshot: tuple[Path, float, int] | None = None


def sampled_directory_bytes(root: Path) -> int:
    # 监控展示可以复用近期配额扫描，写入限额始终以实际扫描为准。
    with _usage_lock:
        snapshot = _usage_snapshot
        if snapshot and snapshot[0] == root and time.monotonic() - snapshot[1] < 300:
            return snapshot[2]
    return directory_bytes(root)


def directory_bytes(root: Path) -> int:
    global _usage_snapshot
    total = 0
    for path in root.rglob("*"):
        try:
            if path.is_file() and not path.is_symlink():
                total += path.stat().st_size
        except FileNotFoundError:
            continue
    with _usage_lock:
        _usage_snapshot = (root, time.monotonic(), total)
    return total


def check_pixels(image):
    if image.width * image.height > MAX_PIXELS:
        raise ValueError("图片解码尺寸超限")


def _install(data, temporary, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        temporary.write_bytes(data)
        with Image.open(temporary) as image:
            check_pixels(image)
            image.verify()
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


class MediaBudget:
    def __init__(self, limit_mb):
        self.limit = limit_mb * 1024**2
        self.used = None
        self.lock = asyncio.Lock()
        self.slots = asyncio.Semaphore(3)

    async def available(self, root):
        async with self.lock:
            if self.used is None:
                self.used = await media_io(directory_bytes, root)
            return self.used < self.limit

    async def save(self, response, root, temporary, destination):
        if not await self.available(root) or (response.content_length or 0) > MAX_BYTES:
            return False
        data = bytearray()
        async for chunk in response.content.iter_chunked(65536):
            if len(data) + len(chunk) > MAX_BYTES:
                return False
            data.extend(chunk)
        if not data:
            return False
        async with self.lock:
            if self.used + len(data) > self.limit:
                return False
            await media_io(_install, data, temporary, destination)
            self.used += len(data)
            return True


class MediaRetries:
    """服务端单独处理缺失媒体。积压时由下一轮监控重新判断，避免缓存大量正文。"""

    def __init__(self):
        self.tasks: dict[str, asyncio.Task] = {}
        self.slot = None

    def start(self):
        self.slot = asyncio.Semaphore(1)

    async def cancel(self, key):
        task = self.tasks.get(key)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def stop(self):
        self.slot = None
        jobs = list(self.tasks.values())
        for task in jobs:
            task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        self.tasks.clear()

    def submit(self, key, operation):
        slot = self.slot
        if slot is None:
            return False
        if key in self.tasks or len(self.tasks) >= 32:
            return True

        async def run():
            try:
                async with slot, asyncio.timeout(120):
                    await operation()
            except Exception as exc:
                logging.getLogger(__name__).warning(
                    "媒体补偿失败，下轮重试 (%s)", type(exc).__name__
                )

        def done(task):
            if self.tasks.get(key) is task:
                del self.tasks[key]

        task = asyncio.create_task(run(), name="weibo-media", context=Context())
        self.tasks[key] = task
        task.add_done_callback(done, context=Context())
        return True


retries = MediaRetries()
