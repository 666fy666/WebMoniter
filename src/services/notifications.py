"""监控快照与逐渠道投递。只保存消息和渠道标识，不持久化渠道凭据。"""

import asyncio
import hashlib
import json
import logging
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps

from src.jobs.log_manager import _current_job_id
from src.jobs.metadata import MONITOR_SPECS
from src.push_channel.manager import build_push_manager
from src.push_channel.rich_text import RichText
from src.settings.config import get_config
from src.storage.database import AsyncDatabase

logger = logging.getLogger(__name__)
_MONITOR_JOB_IDS = {spec.config_section: spec.job_id for spec in MONITOR_SPECS}
_worker: asyncio.Task | None = None
_wake = asyncio.Event()


def channels(monitor):
    names = monitor.push_channel_names
    return [
        c
        for c in monitor.config.push_channel_list
        if c.get("enable") is not False and (not names or c.get("name") in names)
    ]


def channel_key(channel):
    return json.dumps([channel.get("type"), channel.get("name")], ensure_ascii=False)


@dataclass
class Change:
    platform: str
    target: str
    destinations: list
    sql: str = ""
    params: dict = field(default_factory=dict)
    events: list = field(default_factory=list)

    def enqueue(self, message, push_channels=()):
        data = dict(message)
        describe = data.pop("description_func", None)
        event = data.pop("event_data", {}) or {}
        kind = data.pop("event_type", "")
        key = data.pop("event_key", None) or event.get("dynamic_id") or self.params.get("note_id")
        # 同一直播间可以多次开播，只有具有稳定业务 ID 的动态可跨轮去重。
        identity = [self.platform, self.target, kind, key or uuid.uuid4().hex]
        # 回调依赖当前任务和通道对象，入队前只保存生成的正文。
        instances = {(c.type, c.name): c for c in push_channels} if describe else {}
        payload = None
        for dest in self.destinations:
            channel = channel_key(dest)
            if describe or payload is None:
                description = data["description"]
                if describe:
                    try:
                        description = describe(instances[(dest["type"], dest.get("name", ""))])
                    except Exception as exc:
                        logger.warning("生成通道正文失败，使用默认正文 (%s)", type(exc).__name__)
                if isinstance(description, RichText):
                    description = description.to_dicts()
                payload = json.dumps({**data, "description": description}, ensure_ascii=False)
            digest = hashlib.sha256(json.dumps([*identity, channel]).encode()).hexdigest()
            self.events.append(
                dict(
                    event_id=digest,
                    platform=self.platform,
                    target=self.target,
                    channel=channel,
                    payload=payload,
                    due=time.time(),
                )
            )


current_change: ContextVar[Change | None] = ContextVar("monitor_change", default=None)


def snapshot(handler):
    """一个目标的一次变化只提交一次。网络请求和通知构造均在事务外完成。"""

    @wraps(handler)
    async def collect(monitor, target, *args, **kwargs):
        change = Change(monitor.platform_name, str(target), channels(monitor))
        token = current_change.set(change)
        try:
            result = await handler(monitor, target, *args, **kwargs)
            if change.sql and result is not False:
                saved = await monitor.db.execute_update(
                    change.sql, change.params, notifications=tuple(change.events)
                )
                if not saved:
                    raise RuntimeError("快照与通知保存失败")
                if change.events and _worker:
                    _wake.set()
            return result
        finally:
            current_change.reset(token)

    return collect


async def _deliver(db, row, config):
    event_id, platform, channel, payload, attempts = row
    success = False
    manager = None
    # 后台投递和重试都要使用原监控任务的上下文，不能继承调用方的任务 ID。
    token = _current_job_id.set(_MONITOR_JOB_IDS.get(platform))
    try:
        destination = next(
            (
                c
                for c in config.push_channel_list
                if channel_key(c) == channel and c.get("enable") is not False
            ),
            None,
        )
        if destination:
            async with asyncio.timeout(60):
                manager = await build_push_manager([destination], None, logger)
                if manager:
                    message = json.loads(payload)
                    if isinstance(message["description"], list):
                        message["description"] = RichText.from_dicts(message["description"])
                    result = await manager.send_news(**message)
                    success = bool(result["results"]) and not result["errors"]
    except Exception as exc:
        logger.warning("通知投递失败 %s %s", event_id[:10], type(exc).__name__)
    finally:
        _current_job_id.reset(token)
        if manager:
            await manager.close()
    retry = 0 if success else min(3600, 15 * 2 ** min(attempts, 8))
    if not await db.execute_update(
        "UPDATE notification_outbox SET state=:state,attempts=:attempts,due=:due,payload=:payload WHERE event_id=:event_id",
        dict(
            event_id=event_id,
            state="sent" if success else "pending",
            attempts=attempts + 1,
            due=time.time() + retry,
            payload="" if success else payload,
        ),
    ):
        logger.error("投递结果写入失败 %s", event_id[:10])
        return False
    return True


async def drain(db, config, platform=None):
    params = {"now": time.time()}
    where = ""
    if platform:
        where = " AND platform=:platform"
        params["platform"] = platform
    while True:
        rows = await db.execute_query(
            "SELECT event_id,platform,channel,payload,attempts FROM notification_outbox "
            "WHERE state='pending' AND due<=:now" + where + " ORDER BY due,event_id LIMIT 4",
            params,
        )
        if not rows:
            break
        results = await asyncio.gather(
            *(_deliver(db, row, config) for row in rows), return_exceptions=True
        )
        if len(rows) < 4 or not all(result is True for result in results):
            break
    expired = await db.execute_query(
        "SELECT event_id FROM notification_outbox WHERE state='sent' AND due<:cutoff LIMIT 100",
        {"cutoff": time.time() - 30 * 86400},
    )
    for (event_id,) in expired:
        if not await db.execute_delete(
            "DELETE FROM notification_outbox WHERE event_id=:event_id", {"event_id": event_id}
        ):
            break


async def _run():
    while True:
        _wake.clear()
        try:
            async with AsyncDatabase() as db:
                await drain(db, get_config())
        except Exception as exc:
            logger.error("通知队列处理失败 %s", type(exc).__name__)
        try:
            await asyncio.wait_for(_wake.wait(), 15)
        except TimeoutError:
            pass


def start_delivery():
    global _worker, _wake
    if _worker is None:
        _wake = asyncio.Event()
        _worker = asyncio.create_task(_run(), name="notification-delivery")


async def stop_delivery():
    global _worker
    if _worker:
        _worker.cancel()
        await asyncio.gather(_worker, return_exceptions=True)
        _worker = None


async def flush_standalone(monitor):
    if _worker is None and channels(monitor) and monitor.db:
        await drain(monitor.db, monitor.config, monitor.platform_name)
