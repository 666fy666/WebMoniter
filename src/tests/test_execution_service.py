import asyncio

import pytest

from src.jobs.execution import ExecutionService, QueueFullError
from src.jobs.task_outcome import TASK_PARTIAL, TASK_SKIPPED


@pytest.mark.asyncio
async def test_bounded_queue_deduplicates_across_sources(tmp_path):
    service = ExecutionService(tmp_path / "runs.db", concurrency=1, capacity=1)
    gate, started = asyncio.Event(), asyncio.Event()
    count = 0

    async def run():
        nonlocal count
        count += 1
        started.set()
        await gate.wait()
        return True

    await service.start()
    try:
        first = await service.submit("same", run, "scheduled")
        await started.wait()
        duplicate = await service.submit("same", run, "manual")
        assert duplicate == {"run_id": first["run_id"], "duplicate": True}
        await service.submit("second", run)
        with pytest.raises(QueueFullError):
            await service.submit("third", run)
        gate.set()
        await asyncio.wait_for(service.queue.join(), 2)
        assert count == 2
        assert all(record["status"] == "success" for record in await service.list_runs())
        assert service.active == {}
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_restart_interrupts_work_without_replaying(tmp_path):
    path = tmp_path / "runs.db"
    service = ExecutionService(path)
    await service.start()

    async def long_job():
        await asyncio.Event().wait()

    await service.submit("job", long_job)
    await asyncio.sleep(0)
    await service.stop()
    restored = ExecutionService(path)
    await restored.start()
    try:
        assert (await restored.list_runs())[0]["status"] == "interrupted"
        assert restored.queue.empty()
    finally:
        await restored.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome, expected",
    [
        (None, "failed"),
        (True, "success"),
        (False, "failed"),
        (TASK_SKIPPED, "skipped"),
        (TASK_PARTIAL, "partial"),
    ],
)
async def test_explicit_outcomes(tmp_path, outcome, expected):
    service = ExecutionService(tmp_path / "runs.db")
    await service.start()

    async def run():
        return outcome

    try:
        await service.submit("job", run)
        await service.queue.join()
        assert (await service.list_runs())[0]["status"] == expected
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_exception_does_not_leak_secrets(tmp_path):
    service = ExecutionService(tmp_path / "runs.db")
    await service.start()

    async def run():
        raise ValueError("private-cookie-value")

    try:
        await service.submit("job", run)
        await service.queue.join()
        record = (await service.list_runs())[0]
        assert record["status"] == "failed"
        assert "private-cookie-value" not in record["message"]
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_latest_runs_keeps_quiet_jobs(tmp_path):
    service = ExecutionService(tmp_path / "runs.db")
    await service.start()

    async def run():
        return True

    try:
        await service.submit("quiet", run)
        await service.queue.join()
        for _ in range(3):
            await service.submit("busy", run)
            await service.queue.join()
        rows = await service.list_runs(latest_per_job=True)
        assert len(rows) == 2
        assert {row["job_id"] for row in rows} == {"quiet", "busy"}
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_latest_survives_history_pruning_and_restart(monkeypatch, tmp_path):
    monkeypatch.setattr("src.jobs.execution.HISTORY_LIMIT", 2)
    monkeypatch.setattr("src.jobs.execution.CLEANUP_BATCH", 2)
    service = ExecutionService(tmp_path / "runs.db")
    await service.start()
    try:
        for job in ("quiet", "busy", "busy", "busy"):
            await service.submit(job, lambda: asyncio.sleep(0, result=True))
            await service.queue.join()
        assert len(await service.list_runs()) == 2
        await service.stop()
        await service.start()
        assert {r["job_id"] for r in await service.list_runs(latest_per_job=True)} == {
            "quiet",
            "busy",
        }
        async with service.db.execute("SELECT SUM(count) FROM job_daily_stats") as cur:
            assert (await cur.fetchone())[0] == 4
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_browser_queue_does_not_block_monitor_and_queue_timeout(tmp_path):
    service = ExecutionService(tmp_path / "runs.db", concurrency=2, queue_timeout=0.15)
    await service.start()
    gate = asyncio.Event()

    async def browser():
        await gate.wait()
        return True

    try:
        await service.submit("rainyun_checkin", browser)
        await service.submit("ikuuu_checkin", browser)
        await service.submit("weibo_monitor", lambda: asyncio.sleep(0, result=True))
        await asyncio.sleep(0.3)
        records = {r["job_id"]: r for r in await service.list_runs()}
        assert records["weibo_monitor"]["status"] == "success"
        assert records["ikuuu_checkin"]["message"] == "排队超时"
        assert records["rainyun_checkin"]["status"] == "running"
    finally:
        gate.set()
        await service.stop()


@pytest.mark.asyncio
async def test_job_timeout_cleans_up(tmp_path):
    service = ExecutionService(tmp_path / "runs.db", job_timeout=0.05)
    await service.start()
    cleanup = asyncio.Event()

    async def blocked():
        try:
            await asyncio.Event().wait()
        finally:
            cleanup.set()

    try:
        await service.submit("job", blocked)
        await service.queue.join()
        assert cleanup.is_set()
        assert (await service.list_runs())[0]["message"] == "任务执行超时"
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_timeout_retains_ownership_and_slot_until_thread_exits(tmp_path):
    import threading

    from src.jobs.sync_work import run_sync_guarded
    from src.observability import metrics

    service = ExecutionService(tmp_path / "runs.db", concurrency=1, job_timeout=0.1)
    started, release = threading.Event(), threading.Event()
    drained_before = metrics.counts["sync_draining"]
    second = asyncio.Event()

    def blocking():
        started.set()
        assert release.wait(5)
        return True

    async def other():
        second.set()
        return True

    await service.start()
    try:
        first = await service.submit("first", lambda: run_sync_guarded(blocking), "scheduled")
        async with asyncio.timeout(2):
            while not started.is_set() or metrics.counts["sync_draining"] == drained_before:
                await asyncio.sleep(0.005)
        duplicate = await service.submit("first", other, "manual")
        assert duplicate == {"run_id": first["run_id"], "duplicate": True}
        await service.submit("other", other)
        await asyncio.sleep(0.02)
        assert not second.is_set()
        release.set()
        await asyncio.wait_for(service.queue.join(), 2)
        rows = {r["job_id"]: r["status"] for r in await service.list_runs()}
        assert rows == {"first": "timeout", "other": "success"}
        assert not service.active
        assert metrics.counts["sync_draining"] == drained_before
    finally:
        release.set()
        await service.stop()


@pytest.mark.asyncio
async def test_guard_survives_repeated_cancel_and_late_thread_error():
    import threading

    from src.jobs.sync_work import run_sync_guarded

    release = threading.Event()
    loop = asyncio.get_running_loop()
    started = asyncio.Event()

    def blocking():
        loop.call_soon_threadsafe(started.set)
        release.wait(5)
        raise ValueError("late failure")

    worker = asyncio.create_task(run_sync_guarded(blocking))
    try:
        await asyncio.wait_for(started.wait(), 2)
        for _ in range(2):
            worker.cancel()
            await asyncio.sleep(0)
            assert not worker.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await worker


@pytest.mark.asyncio
async def test_shutdown_deadline_closes_db_but_does_not_allow_reentry(tmp_path):
    import threading

    from src.jobs.sync_work import run_sync_guarded

    release = threading.Event()
    started = asyncio.Event()
    loop = asyncio.get_running_loop()
    service = ExecutionService(tmp_path / "runs.db")

    def block():
        loop.call_soon_threadsafe(started.set)
        release.wait(5)
        return True

    await service.start()
    try:
        await service.submit("job", lambda: run_sync_guarded(block))
        await asyncio.wait_for(started.wait(), 2)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(service.stop(), 0.05)
        assert service.db is None
        with pytest.raises(RuntimeError, match="上次执行"):
            await service.start()
    finally:
        release.set()
        await asyncio.wait_for(service.queue.join(), 2)
    await service.start()
    try:
        assert (await service.list_runs())[0]["status"] == "interrupted"
    finally:
        await service.stop()
