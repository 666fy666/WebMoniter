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
from pathlib import Path

import aiosqlite

from src.core.paths import DATA_DIR
from src.jobs.task_outcome import TaskResult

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


class ExecutionService:
    def __init__(self, path: Path, concurrency: int = 4, capacity: int = 100):
        self.path = path
        self.completed = 0
        self.revision = uuid.uuid4().hex
        self.concurrency = concurrency
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=capacity)
        self.active: dict[str, str] = {}
        self.workers: list[asyncio.Task] = []
        self.lock = asyncio.Lock()
        self.db: aiosqlite.Connection | None = None
        self.accepting = False

    async def start(self) -> None:
        async with self.lock:
            if self.db is not None:
                return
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
                await db.execute("CREATE INDEX IF NOT EXISTS runs_created ON runs(created_at DESC)")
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
            self.accepting = True
            self.workers = [
                asyncio.create_task(self._worker(), name=f"job-worker-{i}")
                for i in range(self.concurrency)
            ]

    async def submit(self, job_id: str, func: RunFunction, source: str = "manual") -> dict:
        async with self.lock:
            if not self.accepting or self.db is None:
                raise QueueFullError("执行服务尚未就绪或正在关闭")
            if job_id in self.active:
                return {"run_id": self.active[job_id], "duplicate": True}
            if self.queue.full():
                raise QueueFullError("任务队列已满，请稍后重试")
            run_id = uuid.uuid4().hex
            await self.db.execute(
                "INSERT INTO runs(run_id,job_id,source,status,created_at) VALUES(?,?,?,'queued',?)",
                (run_id, job_id, source, time.time()),
            )
            await self.db.commit()
            self.revision = run_id
            self.active[job_id] = run_id
            self.queue.put_nowait((run_id, job_id, func))
            return {"run_id": run_id, "duplicate": False}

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

    async def _worker(self) -> None:
        while True:
            run_id, job_id, func = await self.queue.get()
            try:
                await self._update(run_id, "running")
                result = await func()
                if not isinstance(result, TaskResult):
                    result = TaskResult("success" if result is True else "failed")
                await self._update(run_id, result.status, result.message, result)
            except asyncio.CancelledError:
                await self._update(run_id, "interrupted", "服务关闭，执行已中断")
                raise
            except TimeoutError:
                await self._update(run_id, "timeout", "任务执行超时")
            except Exception as exc:
                # Exception text may contain credentials or upstream response bodies.
                logger.error("任务执行失败 job=%s error=%s", job_id, type(exc).__name__)
                await self._update(run_id, "failed", "执行失败，请检查任务配置和日志")
            finally:
                self.active.pop(job_id, None)
                self.queue.task_done()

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
            if not self.accepting or self.db is None or any(w.done() for w in self.workers):
                return False
            await self.db.execute("SELECT 1")
            return True

    async def stop(self) -> None:
        self.accepting = False
        for worker in self.workers:
            worker.cancel()
        await asyncio.gather(*self.workers, return_exceptions=True)
        async with self.lock:
            if self.db is not None:
                await self.db.execute(
                    "UPDATE runs SET status='interrupted',finished_at=? "
                    "WHERE status IN ('queued','running')",
                    (time.time(),),
                )
                await self.db.commit()
                await self.db.close()
                self.db = None
            self.active.clear()
            self.workers.clear()
            while not self.queue.empty():
                self.queue.get_nowait()
                self.queue.task_done()


_service: ExecutionService | None = None


def get_execution_service() -> ExecutionService:
    global _service
    if _service is None:
        _service = ExecutionService(DATA_DIR / "runs.db")
    return _service


def scheduled_runner(job_id: str, func: RunFunction) -> RunFunction:
    async def submit():
        service = get_execution_service()
        await service.start()
        try:
            await service.submit(job_id, func, "scheduled")
        except QueueFullError:
            logger.warning("任务队列已满，跳过本次调度 job=%s", job_id)

    return submit
