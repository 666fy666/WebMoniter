import json
from collections import deque
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.jobs.execution import ExecutionService
from src.monitors.bilibili_monitor import BilibiliMonitor
from src.monitors.douyin_monitor import DouyinMonitor
from src.monitors.douyu_monitor import DouyuMonitor
from src.monitors.huya_monitor import HuyaMonitor
from src.monitors.xhs_monitor import XhsMonitor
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
@pytest.mark.parametrize("kind", ["WORD", "COMMON_SQUARE", "DRAW"])
async def test_bilibili_dynamic_preserves_description_in_outbox(kind):
    cfg = AppConfig(push_channel_list=[{"type": "demo", "name": "test"}])
    monitor = BilibiliMonitor(cfg)
    monitor.db = AsyncMock()
    monitor.old_dynamic_dict["1"] = deque(["old"])
    monitor._get_buvid3 = AsyncMock(return_value="")
    response = AsyncMock(status=200)
    item = {
        "type": f"DYNAMIC_TYPE_{kind}",
        "id_str": "new",
        "modules": {"module_dynamic": {"desc": {"text": "动态正文"}}},
    }
    response.json.return_value = {"code": 0, "data": {"items": [item]}}
    session = MagicMock()
    session.get.return_value.__aenter__.return_value = response
    monitor._get_session = AsyncMock(return_value=session)
    await monitor.query_dynamic("1")
    call = monitor.db.execute_update.await_args
    assert call.args[1]["dynamic_text"] == "动态正文"
    (event,) = call.kwargs["notifications"]
    assert json.loads(event["payload"])["description"] == "动态正文"


@pytest.mark.asyncio
@pytest.mark.parametrize("monitor_type", [HuyaMonitor, DouyinMonitor, DouyuMonitor])
@pytest.mark.parametrize("status", ["0", "1"])
async def test_new_room_only_announces_a_live_stream(monitor_type, status):
    monitor = monitor_type(AppConfig(huya_rooms="1"))
    data = {"name": "主播", "is_live": status}
    monitor.get_info = AsyncMock(return_value=data)
    monitor.save_snapshot = AsyncMock()
    monitor.push_notification = AsyncMock()
    assert await monitor.process_room("1") is True
    monitor.save_snapshot.assert_awaited_once()
    if status == "1":
        monitor.push_notification.assert_awaited_once_with(data, 1)
    else:
        monitor.push_notification.assert_not_awaited()


@pytest.mark.asyncio
async def test_xhs_unchanged_note_is_success_without_push():
    monitor = XhsMonitor(AppConfig())
    monitor.old_data_dict["1"] = ("1", "name", "title", "old")
    monitor.get_info = AsyncMock(return_value={"user_name": "name", "note_id": "old"})
    monitor.push_notification = AsyncMock()
    assert await monitor.process_user("1") is True
    monitor.push_notification.assert_not_awaited()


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
