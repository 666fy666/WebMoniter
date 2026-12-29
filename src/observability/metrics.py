"""仅在本地保留有界样本，指标不含 URL、账号或请求内容。"""

import asyncio
import time
from collections import Counter, deque
from contextlib import asynccontextmanager
from math import ceil

import aiohttp
import psutil

from src.core.paths import WEIBO_IMG_DIR
from src.services.avatars import cache_stats
from src.services.media import sampled_directory_bytes

counts = Counter()
latencies = deque(maxlen=1024)
waits = deque(maxlen=1024)
db_waits = deque(maxlen=1024)
resources = {}
platforms = Counter()
_http = {}
_job_events = Counter()
loop_lags = deque(maxlen=1024)
db_holds = deque(maxlen=1024)
pool_waits = deque(maxlen=1024)
sql_times = deque(maxlen=1024)
executor_waits = deque(maxlen=1024)


def record_request(method: str, route: str, status: int, elapsed_ms: float) -> None:
    # 仅接受框架路由模板，未知 HTTP 动词合并，避免无限标签。
    if method not in {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}:
        method = "OTHER"
    key = (method, route)
    if key not in _http:
        _http[key] = (Counter(), deque(maxlen=1024), deque(maxlen=60))
    codes, samples, buckets = _http[key]
    codes[status] += 1
    samples.append(elapsed_ms)
    second = int(time.monotonic())
    if not buckets or buckets[-1][0] != second:
        buckets.append([second, 0])
    buckets[-1][1] += 1


def job_event(job_id: str, event: str) -> None:
    _job_events[job_id, event] += 1


def diagnostics() -> dict:
    now = time.monotonic()
    routes = []
    for (method, route), (codes, durations, buckets) in list(_http.items()):
        recent = sum(count for second, count in buckets if second > int(now) - 60)
        total = sum(codes.values())
        routes.append(
            {
                "method": method,
                "route": route,
                "statuses": dict(codes),
                "total": total,
                "samples": len(durations),
                "qps_60s": round(recent / 60, 3),
                "error_rate_5xx": sum(n for code, n in codes.items() if code >= 500) / total,
                **{f"p{p}_ms": percentile(durations, p) for p in (50, 95, 99)},
            }
        )
    return {
        "routes": routes,
        "jobs": [
            {"job_id": job, "event": event, "count": count}
            for (job, event), count in _job_events.items()
        ],
        "avatar_cache": cache_stats(),
        "sync_draining": counts["sync_draining"],
        "loop_lag_p99_ms": percentile(loop_lags, 99),
        "db_hold_p95_ms": percentile(db_holds, 95),
        "pool_wait_p95_ms": percentile(pool_waits, 95),
        "executor_wait_p95_ms": percentile(executor_waits, 95),
        "sql_p95_ms": percentile(sql_times, 95),
    }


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
        held = time.perf_counter()
        try:
            yield
        finally:
            db_holds.append((time.perf_counter() - held) * 1000)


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
            values["media_mb"] = round(sampled_directory_bytes(WEIBO_IMG_DIR) / 2**20, 1)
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
        loop_lags.append(resources["lag_ms"])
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
