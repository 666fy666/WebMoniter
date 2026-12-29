"""离线回归，所有输入均为临时合成数据，运行 python -m scripts.performance_regression。"""

import asyncio
import json
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

from PIL import Image

from src.jobs.execution import CLEANUP_SQL, ExecutionService
from src.monitors.weibo_monitor import WeiboMonitor
from src.services.avatars import avatar_url, cache_stats
from src.services.media import media_io
from src.settings.config import AppConfig

OLD_LATEST = """SELECT * FROM runs WHERE rowid IN (
SELECT r.rowid FROM runs r WHERE r.rowid=(
SELECT n.rowid FROM runs n WHERE n.job_id=r.job_id ORDER BY n.created_at DESC,n.rowid DESC LIMIT 1))
ORDER BY created_at DESC LIMIT 200"""
NEW_LATEST = "SELECT * FROM job_latest_status ORDER BY created_at DESC,rowid DESC LIMIT 200"
OLD_CLEANUP = """DELETE FROM runs WHERE status NOT IN ('queued','running') AND run_id NOT IN
(SELECT run_id FROM runs ORDER BY created_at DESC LIMIT 10000)"""


def median_ms(db, sql, params=()):
    samples = []
    for _ in range(13):
        db.execute("SAVEPOINT benchmark")
        start = time.perf_counter()
        db.execute(sql, params).fetchall()
        samples.append((time.perf_counter() - start) * 1000)
        db.execute("ROLLBACK TO benchmark")
        db.execute("RELEASE benchmark")
    return round(statistics.median(samples[2:]), 4)


async def history(root):
    path = root / "runs.db"
    service = ExecutionService(path)
    await service.start()
    await service.stop()
    db = sqlite3.connect(path)
    try:
        db.executemany(
            "INSERT INTO runs(run_id,job_id,status,source,created_at) VALUES(?,?,'success','fixture',?)",
            ((str(i), str(i % 40), i) for i in range(10000)),
        )
        assert db.execute(OLD_LATEST).fetchall() == db.execute(NEW_LATEST).fetchall()
        old = median_ms(db, OLD_LATEST)
        new = median_ms(db, NEW_LATEST)
        before = median_ms(db, OLD_CLEANUP)
        after = median_ms(db, CLEANUP_SQL, (10000,))
        assert new < old and after < before
        return {"latest_ms": [old, new], "cleanup_ms": [before, after]}
    finally:
        db.close()


async def targets(monitor, count):
    active = peak = 0

    async def fetch(uid):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(0.001)
        active -= 1
        return True

    start = time.perf_counter()
    result = await monitor.run_targets([str(i) for i in range(count)], 3, fetch)
    assert result.succeeded == count and peak == 3
    return round((time.perf_counter() - start) * 1000, 2)


async def images(monitor, root):
    source = root / "large.jpg"
    Image.new("RGB", (2048, 1536), "orange").save(source)
    start = time.perf_counter()
    maximum = 0
    for index in range(0, 100, 2):
        jobs = asyncio.gather(
            *(
                media_io(monitor._make_post_thumbnail, source, root / f"{i}.jpg")
                for i in (index, index + 1)
            )
        )
        while not jobs.done():
            tick = time.perf_counter()
            await asyncio.sleep(0.005)
            maximum = max(maximum, time.perf_counter() - tick - 0.005)
        assert all(await jobs)
    assert len(list(root.glob("*.jpg"))) == 101
    return {
        "images_100_seconds": round(time.perf_counter() - start, 2),
        "max_loop_lag_ms": round(maximum * 1000, 2),
    }


def avatar_lookup(root):
    media = root / "weibo"
    media.mkdir()
    names = [f"user-{i}" for i in range(200)]
    for name in names[:50]:
        folder = media / name
        folder.mkdir()
        (folder / "avatar_large.jpg").write_bytes(b"local")
    expected = [avatar_url(media, name) for name in names]
    timings = []
    before = cache_stats()
    for _ in range(6):
        start = time.perf_counter()
        assert [avatar_url(media, name, cached=True) for name in names] == expected
        timings.append((time.perf_counter() - start) * 1000)
    hits = cache_stats()["hits"] - before["hits"]
    return {
        "avatar_cold_ms": round(timings[0], 3),
        "avatar_warm_ms": round(statistics.median(timings[1:]), 3),
        "avatar_hits": hits,
    }


async def main():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        monitor = WeiboMonitor(AppConfig(weibo_uids="1"))
        report = await history(root)
        report.update(await asyncio.to_thread(avatar_lookup, root))
        report["target_ms"] = {n: await targets(monitor, n) for n in (10, 100, 500)}
        report.update(await images(monitor, root))
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
