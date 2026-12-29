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
