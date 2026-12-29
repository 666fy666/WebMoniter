"""下载和解码分别限流，线程完成文件操作后才能清理临时目录。"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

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


def directory_bytes(root: Path) -> int:
    total = 0
    for path in root.rglob("*"):
        try:
            if path.is_file() and not path.is_symlink():
                total += path.stat().st_size
        except FileNotFoundError:
            continue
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
