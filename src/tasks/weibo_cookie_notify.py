"""微博 Cookie 失效恢复与 CookieCloud 更新通知。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from contextlib import nullcontext
from typing import Any

from src.push_channel.rich_text import RichText
from src.settings.config import AppConfig
from src.storage.cookie_cache import get_cookie_cache
from src.tasks.common import push_manager_context

logger = logging.getLogger(__name__)

_WEIBO_COOKIE_PIC = "https://cn.bing.com/th?id=OHR.DubrovnikHarbor_ZH-CN8590217905_1920x1080.jpg"
_WEIBO_LOGIN_URL = "https://weibo.com/login.php"
_NOTICE_DEDUP_SECONDS = 120.0
_NOTICE_LOCK = asyncio.Lock()
_last_notice_cookie_hash = ""
_last_notice_at = 0.0


def _cookie_hash(cookie_string: str) -> str:
    value = str(cookie_string or "").strip()
    if not value:
        return ""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def cookiecloud_cookie_updated(previous_cookie: str, result: Any) -> bool:
    """CookieCloud 同步是否实际写回了不同的微博 Cookie。"""
    new_cookie = str(getattr(result, "cookie_string", "") or "").strip()
    previous = str(previous_cookie or "").strip()
    if new_cookie and previous:
        return new_cookie != previous
    return bool(getattr(result, "wrote_file", False) or getattr(result, "changed_fields", ()))


def _sub_status_text(sub_rotated: bool | None) -> str:
    if sub_rotated is True:
        return "登录凭证 SUB：已轮换"
    if sub_rotated is False:
        return "登录凭证 SUB：已刷新（未轮换）"
    return "登录凭证 SUB：已同步"


def build_weibo_cookie_status_message(
    *,
    recovered: bool,
    cookie_updated: bool,
    source: str,
    sub_rotated: bool | None = None,
) -> tuple[str, str] | None:
    """构造恢复 / 更新 / 合并通知；无需发送时返回 None。"""
    source_text = str(source or "未知方式").strip() or "未知方式"
    if recovered and cookie_updated:
        return (
            "🍪 微博 Cookie 已恢复并更新",
            "微博 Cookie 已恢复，监控已继续工作。\n"
            f"恢复方式：{source_text}\n"
            f"{_sub_status_text(sub_rotated)}",
        )
    if recovered:
        return (
            "🍪 微博 Cookie 已恢复",
            f"微博 Cookie 已恢复，监控已继续工作。\n恢复方式：{source_text}",
        )
    if cookie_updated:
        return (
            "🍪 微博 Cookie 已更新",
            f"已通过 CookieCloud 更新微博 Cookie。\n{_sub_status_text(sub_rotated)}",
        )
    return None


async def send_weibo_cookie_status_notification(
    config: AppConfig,
    *,
    title: str,
    description: str,
    push: Any | None = None,
) -> bool:
    """复用微博失效提醒的通道与推送方式发送状态通知。"""
    payload = {
        "title": title,
        "description": RichText.text(description),
        "picurl": _WEIBO_COOKIE_PIC,
        "to_url": _WEIBO_LOGIN_URL,
        "btntxt": "打开微博",
        "extend_data": {"hide_visible_jump_url": True},
    }
    context = (
        nullcontext(push)
        if push is not None
        else push_manager_context(
            config,
            logger,
            push_channels=config.weibo_push_channels,
            init_fail_prefix="微博 Cookie 状态提醒：",
        )
    )
    try:
        async with context as manager:
            if manager is None:
                logger.warning("未配置任何推送通道，无法发送微博 Cookie 状态提醒")
                return False
            result = await manager.send_news(**payload)
            if not result or not result.get("results"):
                return False
            logger.info("已发送微博 Cookie 状态提醒：%s", title)
            return True
    except Exception as exc:
        logger.error("发送微博 Cookie 状态提醒失败: %s", type(exc).__name__)
        return False


async def notify_weibo_cookie_transition(
    config: AppConfig,
    *,
    source: str,
    cookie_updated: bool = False,
    sub_rotated: bool | None = None,
    push: Any | None = None,
    mark_valid: bool = True,
) -> bool:
    """在 expired -> valid 或 CookieCloud 实际更新时发送一次通知。

    返回是否发生了 expired -> valid 转换。健康状态下的无变化同步不会推送。
    """
    global _last_notice_cookie_hash, _last_notice_at
    cache = get_cookie_cache()
    async with _NOTICE_LOCK:
        transitioned = False
        if mark_valid:
            transitioned = await cache.mark_valid_if_expired("weibo")

        cookie_hash = _cookie_hash(str(getattr(config, "weibo_cookie", "") or ""))
        if not cookie_hash:
            cookie_hash = "recovered" if transitioned else ""
        duplicate_update = (
            cookie_updated
            and not transitioned
            and cookie_hash
            and cookie_hash == _last_notice_cookie_hash
            and (time.time() - _last_notice_at) < _NOTICE_DEDUP_SECONDS
        )
        if duplicate_update:
            return transitioned

        message = build_weibo_cookie_status_message(
            recovered=transitioned,
            cookie_updated=cookie_updated,
            source=source,
            sub_rotated=sub_rotated,
        )
        if message is None:
            return transitioned
        title, description = message
        sent = await send_weibo_cookie_status_notification(
            config,
            title=title,
            description=description,
            push=push,
        )
        if sent:
            _last_notice_cookie_hash = cookie_hash
            _last_notice_at = time.time()
        return transitioned


async def notify_after_cookiecloud_sync(
    config: AppConfig,
    result: Any,
    *,
    source: str,
    previous_cookie: str = "",
    push: Any | None = None,
) -> bool:
    """CookieCloud 同步成功后，按恢复/更新规则发送至多一条通知。"""
    if not bool(getattr(result, "success", False)):
        return False
    observation = getattr(result, "observation", None)
    sub_rotated = None if observation is None else getattr(observation, "rotated", None)
    cookie_updated = cookiecloud_cookie_updated(previous_cookie, result)
    return await notify_weibo_cookie_transition(
        config,
        source=source,
        cookie_updated=cookie_updated,
        sub_rotated=sub_rotated,
        push=push,
    )
