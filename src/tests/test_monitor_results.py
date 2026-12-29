from unittest.mock import AsyncMock

import pytest

from src.jobs.execution import ExecutionService
from src.monitors.douyu_monitor import DouyuMonitor
from src.settings.config import AppConfig


@pytest.mark.asyncio
@pytest.mark.parametrize("successes,status", [(0, "failed"), (1, "partial"), (2, "success")])
async def test_target_failures_reach_history(monkeypatch, tmp_path, successes, status):
    cfg = AppConfig(douyu_rooms="1,2")
    monkeypatch.setattr("src.monitors.douyu_monitor.get_config", lambda **kw: cfg)
    monitor = DouyuMonitor(cfg)
    monitor.get_info = AsyncMock(side_effect=[TimeoutError()] * 2)
    process = monitor.process_room

    async def run_target(room):
        return True if int(room) <= successes else await process(room)

    monitor.process_room = run_target
    service = ExecutionService(tmp_path / "runs.db")
    await service.start()
    try:
        await service.submit("douyu_monitor", monitor.run)
        await service.queue.join()
        (row,) = await service.list_runs()
        assert (row["status"], row["total"], row["failed"], row["succeeded"]) == (
            status,
            2,
            2 - successes,
            successes,
        )
        assert row["duration_ms"] >= 0
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_bilibili_batches_and_falls_back_for_missing_uid(monkeypatch):
    from src.monitors.bilibili_monitor import BilibiliMonitor

    cfg = AppConfig(bilibili_uids="1,2,3", bilibili_concurrency=10)
    monkeypatch.setattr("src.monitors.bilibili_monitor.get_config", lambda **kw: cfg)
    monitor = BilibiliMonitor(cfg)
    monitor._get_buvid3 = AsyncMock()
    monitor.query_dynamic = AsyncMock()
    monitor._live_batch = AsyncMock(
        side_effect=[{"1": {"live_status": 0}, "3": {"live_status": 1}}, {"2": {"live_status": 1}}]
    )
    monitor.db = AsyncMock()
    result = await monitor.run()
    assert result.succeeded == 3
    assert [c.args[0] for c in monitor._live_batch.await_args_list] == [["1", "2", "3"], ["2"]]


@pytest.mark.asyncio
async def test_shared_target_runner_deduplicates_and_bounds_work():
    import asyncio

    monitor = DouyuMonitor(AppConfig())
    running = peak = 0

    async def process(uid):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0)
        running -= 1
        return True

    result = await monitor.run_targets([str(i % 500) for i in range(1000)], 3, process)
    assert result.succeeded == 500 and peak == 3
