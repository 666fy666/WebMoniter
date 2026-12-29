"""Bounded execution shared by HTTP, startup and scheduled jobs.

Run records are local operational state, independent of the mirrored business DB.
Interrupted jobs are never replayed automatically: a task may have external effects.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from pathlib import Path

import aiosqlite

from src.core.paths import DATA_DIR
from src.jobs.metadata import MONITOR_JOB_ENABLE_FIELD_MAP
from src.jobs.task_outcome import TaskResult
from src.observability import metrics

logger = logging.getLogger(__name__)
RunFunction = Callable[[], Awaitable[object]]


HISTORY_LIMIT = 10_000
CLEANUP_BATCH = 100
CLEANUP_SQL = """DELETE FROM runs WHERE rowid IN (
    SELECT rowid FROM runs ORDER BY created_at DESC,rowid DESC LIMIT -1 OFFSET ?
) AND status NOT IN ('queued','running')"""


async def _init_summaries(db):
    await db.executescript("""
        CREATE TABLE IF NOT EXISTS job_latest_status AS SELECT * FROM runs WHERE 0;
        CREATE UNIQUE INDEX IF NOT EXISTS latest_job ON job_latest_status(job_id);
        CREATE TABLE IF NOT EXISTS job_daily_stats(
            day TEXT, job_id TEXT, status TEXT, count INTEGER, duration_ms REAL,
            PRIMARY KEY(day,job_id,status)
        );
        INSERT OR IGNORE INTO job_latest_status
        SELECT * FROM runs WHERE rowid IN (
            SELECT (SELECT rowid FROM runs WHERE job_id=j.job_id
                    ORDER BY created_at DESC,rowid DESC LIMIT 1)
            FROM (SELECT DISTINCT job_id FROM runs) j
        );
        CREATE TRIGGER IF NOT EXISTS latest_insert AFTER INSERT ON runs
        BEGIN
            INSERT OR REPLACE INTO job_latest_status SELECT * FROM runs WHERE rowid=NEW.rowid;
        END;
        CREATE TRIGGER IF NOT EXISTS latest_update AFTER UPDATE ON runs
        WHEN EXISTS(SELECT 1 FROM job_latest_status WHERE job_id=NEW.job_id AND run_id=NEW.run_id)
        BEGIN
            INSERT OR REPLACE INTO job_latest_status SELECT * FROM runs WHERE rowid=NEW.rowid;
        END;
        CREATE TRIGGER IF NOT EXISTS daily_result AFTER UPDATE ON runs
        WHEN OLD.finished_at IS NULL AND NEW.finished_at IS NOT NULL
        BEGIN
            INSERT INTO job_daily_stats VALUES(date(NEW.finished_at,'unixepoch','localtime'),
                NEW.job_id,NEW.status,1,NEW.duration_ms)
            ON CONFLICT(day,job_id,status) DO UPDATE SET
                count=count+1,duration_ms=duration_ms+NEW.duration_ms;
        END;
    """)


class QueueFullError(RuntimeError):
    pass


def resource_for(job_id: str) -> str:
    if job_id in {"ikuuu_checkin", "rainyun_checkin", "weibo_cookie_refresh"}:
        return "browser"
    return "monitor" if job_id in MONITOR_JOB_ENABLE_FIELD_MAP else "task"


class RunQueue:
    """各类任务先等自己的 FIFO 信号量，再申请共享执行名额。"""

    def __init__(self, concurrency, capacity):
        self.capacity = capacity
        self.slots = asyncio.Semaphore(concurrency)
        self.lanes = {
            key: asyncio.Semaphore(limit)
            for key, limit in {"browser": 1, "task": 2, "monitor": 3}.items()
        }
        self.pending: dict[str, str] = {}
        self.jobs: set[asyncio.Task] = set()

    def full(self):
        return len(self.pending) >= self.capacity

    def empty(self):
        return not self.pending

    def qsize(self):
        return len(self.pending)

    async def join(self):
        while self.jobs:
            await asyncio.wait(self.jobs)


class ExecutionService:
    def __init__(
        self,
        path: Path,
        concurrency: int = 4,
        capacity: int = 100,
        *,
        queue_timeout: float = 300,
        job_timeout: float = 900,
    ):
        if min(concurrency, capacity, queue_timeout, job_timeout) <= 0:
            raise ValueError("队列容量、并发和超时必须为正数")
        self.path = path
        self.completed = 0
        self.revision = uuid.uuid4().hex
        self.concurrency = concurrency
        self.queue_timeout = queue_timeout
        self.job_timeout = job_timeout
        self.queue = RunQueue(concurrency, capacity)
        self.active: dict[str, str] = {}
        self.lock = asyncio.Lock()
        self.db: aiosqlite.Connection | None = None
        self.accepting = False

    async def start(self) -> None:
        async with self.lock:
            if self.db is not None:
                return
            if any(not task.done() for task in self.queue.jobs):
                raise RuntimeError("上次执行仍在结束，暂不能重启执行服务")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = await aiosqlite.connect(self.path)
            try:
                await db.execute("PRAGMA journal_mode=WAL")
                await db.execute("PRAGMA busy_timeout=5000")
                await db.execute(
                    "CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, "
                    "source TEXT NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL, "
                    "started_at REAL, finished_at REAL, message TEXT NOT NULL DEFAULT '')"
                )
                async with db.execute("PRAGMA table_info(runs)") as cursor:
                    columns = {row[1] for row in await cursor.fetchall()}
                for name in ("total", "succeeded", "failed", "skipped", "duration_ms"):
                    if name not in columns:
                        kind = "REAL" if name == "duration_ms" else "INTEGER"
                        await db.execute(
                            f"ALTER TABLE runs ADD COLUMN {name} {kind} NOT NULL DEFAULT 0"
                        )
                # 反向扫描升序索引同时满足 created_at DESC、rowid DESC。
                await db.execute("DROP INDEX IF EXISTS runs_created")
                await db.execute(
                    "CREATE INDEX IF NOT EXISTS runs_chronological ON runs(created_at)"
                )
                await db.execute(
                    "CREATE INDEX IF NOT EXISTS runs_job ON runs(job_id, created_at DESC)"
                )
                await _init_summaries(db)
                await db.execute(
                    "UPDATE runs SET status='interrupted', finished_at=?, message='服务重启，执行已中断' "
                    "WHERE status IN ('queued', 'running')",
                    (time.time(),),
                )
                await db.execute(CLEANUP_SQL, (HISTORY_LIMIT,))
                await db.commit()
            except BaseException:
                await db.close()
                raise
            self.db = db
            self.active.clear()
            self.accepting = True
            self.queue = RunQueue(self.concurrency, self.queue.capacity)

    async def submit(self, job_id: str, func: RunFunction, source: str = "manual") -> dict:
        async with self.lock:
            if not self.accepting or self.db is None:
                raise QueueFullError("执行服务尚未就绪或正在关闭")
            if job_id in self.active:
                metrics.job_event(job_id, "duplicate")
                return {"run_id": self.active[job_id], "duplicate": True}
            if self.queue.full():
                metrics.job_event(job_id, "rejected")
                raise QueueFullError("任务队列已满，请稍后重试")
            run_id = uuid.uuid4().hex
            await self.db.execute(
                "INSERT INTO runs(run_id,job_id,source,status,created_at) VALUES(?,?,?,'queued',?)",
                (run_id, job_id, source, time.time()),
            )
            await self.db.commit()
            self.revision = run_id
            logger.debug("任务入队 job=%s run_id=%s source=%s", job_id, run_id, source)
            self.active[job_id] = run_id
            self.queue.pending[run_id] = resource_for(job_id)
            task = asyncio.create_task(
                self._worker(run_id, job_id, func, time.monotonic()), name=f"job-{job_id}"
            )
            self.queue.jobs.add(task)
            task.add_done_callback(self._worker_finished)
            metrics.job_event(job_id, "submitted")
            return {"run_id": run_id, "duplicate": False}

    def _worker_finished(self, task: asyncio.Task) -> None:
        self.queue.jobs.discard(task)
        if not task.cancelled() and (exc := task.exception()) is not None:
            logger.error("任务状态写入失败 job=%s error=%s", task.get_name(), type(exc).__name__)

    async def _update(
        self, run_id: str, status: str, message: str = "", result: TaskResult | None = None
    ) -> None:
        async with self.lock:
            if self.db is None:
                return
            result = result or TaskResult("skipped")
            column = "started_at" if status == "running" else "finished_at"
            await self.db.execute(
                f"UPDATE runs SET status=?, {column}=?, message=?, total=?, succeeded=?, failed=?, skipped=?, "
                "duration_ms=COALESCE((? - started_at)*1000, 0) WHERE run_id=?",
                (
                    status,
                    time.time(),
                    message[:500],
                    result.total,
                    result.succeeded,
                    result.failed,
                    result.skipped,
                    time.time(),
                    run_id,
                ),
            )
            if status != "running":
                self.completed += 1
                if self.completed % CLEANUP_BATCH == 0:
                    await self.db.execute(CLEANUP_SQL, (HISTORY_LIMIT,))
            await self.db.commit()
            self.revision = uuid.uuid4().hex

    async def _worker(self, run_id, job_id, func, submitted) -> None:
        queued = True
        try:
            async with AsyncExitStack() as stack:
                async with asyncio.timeout(self.queue_timeout):
                    await stack.enter_async_context(self.queue.lanes[self.queue.pending[run_id]])
                    await stack.enter_async_context(self.queue.slots)
                self.queue.pending.pop(run_id)
                queued = False
                metrics.waits.append((time.monotonic() - submitted) * 1000)
                started = time.monotonic()
                await self._update(run_id, "running")
                async with asyncio.timeout(self.job_timeout):
                    result = await func()
                if not isinstance(result, TaskResult):
                    result = TaskResult("success" if result is True else "failed")
                if result.total and job_id.endswith("_monitor"):
                    metrics.platforms[job_id] += result.succeeded
                    metrics.platforms[job_id + "_total"] += result.total
                await self._update(run_id, result.status, result.message, result)
                metrics.job_event(job_id, result.status)
        except asyncio.CancelledError:
            metrics.job_event(job_id, "interrupted")
            await self._update(run_id, "interrupted", "服务关闭，执行已中断")
            raise
        except TimeoutError:
            metrics.job_event(job_id, "queue_timeout" if queued else "timeout")
            await self._update(run_id, "timeout", "排队超时" if queued else "任务执行超时")
        except Exception as exc:
            metrics.job_event(job_id, "failed")
            logger.error(
                "任务执行失败 job=%s run_id=%s error=%s", job_id, run_id, type(exc).__name__
            )
            await self._update(run_id, "failed", "执行失败，请检查任务配置和日志")
        finally:
            if not queued:
                metrics.latencies.append((time.monotonic() - started) * 1000)
            self.active.pop(job_id, None)
            self.queue.pending.pop(run_id, None)

    async def list_runs(
        self, limit: int = 50, run_id: str | None = None, *, latest_per_job: bool = False
    ) -> list[dict]:
        async with self.lock:
            if self.db is None:
                return []
            table = "job_latest_status" if latest_per_job and not run_id else "runs"
            query = f"SELECT * FROM {table}"
            params: tuple = ()
            if run_id:
                query += " WHERE run_id=?"
                params = (run_id,)
            query += " ORDER BY created_at DESC,rowid DESC LIMIT ?"
            async with self.db.execute(query, (*params, min(max(limit, 1), 200))) as cursor:
                names = [column[0] for column in cursor.description]
                return [dict(zip(names, row, strict=True)) for row in await cursor.fetchall()]

    async def healthy(self) -> bool:
        async with self.lock:
            if not self.accepting or self.db is None:
                return False
            await self.db.execute("SELECT 1")
            return True

    async def stop(self) -> None:
        async with self.lock:
            self.accepting = False
            jobs = list(self.queue.jobs)
        for worker in jobs:
            worker.cancel()
        try:
            if jobs:
                # 外部关闭期限到达时仍须关闭数据库，不再取消底层工作线程。
                await asyncio.wait(jobs)
        finally:
            async with self.lock:
                if self.db is not None:
                    db, self.db = self.db, None
                    try:
                        await db.execute(
                            "UPDATE runs SET status='interrupted',finished_at=? "
                            "WHERE status IN ('queued','running')",
                            (time.time(),),
                        )
                        await db.commit()
                    finally:
                        await db.close()
                if all(job.done() for job in jobs):
                    self.active.clear()
                    self.queue.pending.clear()
                    self.queue.jobs.clear()


_service: ExecutionService | None = None


def get_execution_service() -> ExecutionService:
    global _service
    if _service is None:
        _service = ExecutionService(DATA_DIR / "runs.db")
    return _service


def scheduled_runner(job_id: str, func: RunFunction) -> RunFunction:
    async def submit():
        service = get_execution_service()
        metrics.job_event(job_id, "triggered")
        try:
            await service.submit(job_id, func, "scheduled")
        except QueueFullError:
            logger.warning("任务队列已满，跳过本次调度 job=%s", job_id)

    return submit
