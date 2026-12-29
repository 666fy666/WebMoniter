"""仅在本地保留有界样本，指标不含 URL、账号或请求内容。"""

import asyncio
import time
from collections import Counter, deque
from contextlib import asynccontextmanager
from math import ceil

import aiohttp
import psutil

from src.core.paths import WEIBO_IMG_DIR
from src.services.media import directory_bytes

counts = Counter()
latencies = deque(maxlen=1024)
waits = deque(maxlen=1024)
db_waits = deque(maxlen=1024)
resources = {}
platforms = Counter()


def http_trace():
    trace = aiohttp.TraceConfig()

    async def request(session, ctx, params):
        counts["http_requests"] += 1

    trace.on_request_start.append(request)
    return trace


@asynccontextmanager
async def measured_lock(lock):
    start = time.perf_counter()
    async with lock:
        db_waits.append((time.perf_counter() - start) * 1000)
        yield


def _sample(process, scan):
    values = {}
    try:
        values["cpu"] = process.cpu_percent()
        values["rss_mb"] = round(process.memory_info().rss / 2**20, 1)
        child_bytes = 0
        for child in process.children(recursive=True):
            try:
                child_bytes += child.memory_info().rss
            except psutil.Error:
                continue
        values["children_mb"] = round(child_bytes / 2**20, 1)
    except psutil.Error:
        pass
    if scan:
        try:
            values["media_mb"] = round(directory_bytes(WEIBO_IMG_DIR) / 2**20, 1)
        except OSError:
            pass
    return values


async def sample_resources():
    process = psutil.Process()
    tick = 0
    while True:
        if tick % 5 == 0:
            resources.update(await asyncio.to_thread(_sample, process, tick % 300 == 0))
        start = time.monotonic()
        await asyncio.sleep(1)
        resources["lag_ms"] = round(max(0, time.monotonic() - start - 1) * 1000, 1)
        tick += 1


def percentile(samples, p):
    if not samples:
        return None
    return round(sorted(samples)[ceil(len(samples) * p / 100) - 1], 1)


def snapshot(queue):
    return {
        **resources,
        "queued": queue.qsize(),
        "lanes": dict(Counter(queue.pending.values())),
        "queue_p95_ms": percentile(waits, 95),
        "db_p95_ms": percentile(db_waits, 95),
        "http_requests": counts["http_requests"],
        "browser_started": counts["browser_started"],
        "browser_reaped": counts["browser_reaped"],
        "push_success": counts["push_success"],
        "push_attempts": counts["push_attempts"],
        "platforms": {
            key: [platforms[key], platforms[key + "_total"]]
            for key in platforms
            if key.endswith("_monitor")
        },
        **{f"p{p}_ms": percentile(latencies, p) for p in (50, 95, 99)},
    }
