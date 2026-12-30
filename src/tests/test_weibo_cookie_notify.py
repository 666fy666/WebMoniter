"""微博 Cookie 恢复 / CookieCloud 更新通知与监控周期去重测试。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.core.weibo_cookie_state import SubObservation
from src.monitors.base import CookieExpiredError
from src.monitors.huya_monitor import HuyaMonitor
from src.monitors.weibo_monitor import WeiboMonitor
from src.settings.config import AppConfig
from src.storage.cookie_cache import CookieCache, get_cookie_cache
from src.tasks import weibo_cookie_notify as notify
from src.tasks import weibo_cookie_refresh as refresh
from src.tasks.weibo_cookie_sync import CookieCloudSyncResult


@pytest.fixture
def isolated_cookie_cache(monkeypatch, tmp_path):
    cache = CookieCache(str(tmp_path / "cookie_cache.json"))
    monkeypatch.setattr("src.storage.cookie_cache.cookie_cache", cache)
    monkeypatch.setattr("src.storage.cookie_cache.get_cookie_cache", lambda: cache)
    monkeypatch.setattr("src.tasks.weibo_cookie_notify.get_cookie_cache", lambda: cache)
    monkeypatch.setattr("src.monitors.base.cookie_cache", cache)
    notify._last_notice_cookie_hash = ""
    notify._last_notice_at = 0.0
    return cache


def _capture_notify(monkeypatch) -> list[dict]:
    sent: list[dict] = []

    async def fake_send(config, *, title, description, push=None):
        sent.append({"title": title, "description": description, "push": push})
        return True

    monkeypatch.setattr(notify, "send_weibo_cookie_status_notification", fake_send)
    return sent


@pytest.mark.asyncio
async def test_recovery_notification_sent_once_on_expired_to_valid(
    monkeypatch, isolated_cookie_cache
) -> None:
    sent = _capture_notify(monkeypatch)
    await isolated_cookie_cache.mark_expired("weibo")
    config = AppConfig(weibo_push_channels=["ops"])

    first = await notify.notify_weibo_cookie_transition(
        config,
        source="CookieCloud 按需恢复",
    )
    second = await notify.notify_weibo_cookie_transition(
        config,
        source="CookieCloud 按需恢复",
    )

    assert first is True
    assert second is False
    assert len(sent) == 1
    assert sent[0]["title"] == "🍪 微博 Cookie 已恢复"
    assert "监控已继续工作" in sent[0]["description"]
    assert isolated_cookie_cache.is_valid("weibo") is True


@pytest.mark.asyncio
async def test_no_recovery_notification_when_cookie_already_valid(
    monkeypatch, isolated_cookie_cache
) -> None:
    sent = _capture_notify(monkeypatch)
    await isolated_cookie_cache.mark_valid("weibo")

    transitioned = await notify.notify_weibo_cookie_transition(
        AppConfig(),
        source="监控验证",
    )

    assert transitioned is False
    assert sent == []


@pytest.mark.asyncio
async def test_cookiecloud_update_notification_only_when_cookie_changed(
    monkeypatch, isolated_cookie_cache
) -> None:
    sent = _capture_notify(monkeypatch)
    await isolated_cookie_cache.mark_valid("weibo")
    config = AppConfig()
    unchanged = CookieCloudSyncResult(
        True,
        cookie_string="SUB=same",
        wrote_file=False,
        observation=SubObservation("abc", False, 1.0, False),
    )
    changed = CookieCloudSyncResult(
        True,
        cookie_string="SUB=new",
        wrote_file=True,
        changed_fields=("weibo.cookie",),
        observation=SubObservation("def", True, 0.0, False),
    )

    await notify.notify_after_cookiecloud_sync(
        config,
        unchanged,
        source="CookieCloud 每日同步",
        previous_cookie="SUB=same",
    )
    await notify.notify_after_cookiecloud_sync(
        config,
        changed,
        source="CookieCloud 每日同步",
        previous_cookie="SUB=same",
    )

    assert len(sent) == 1
    assert sent[0]["title"] == "🍪 微博 Cookie 已更新"
    assert "SUB：已轮换" in sent[0]["description"]
    assert "SUB=new" not in sent[0]["description"]


@pytest.mark.asyncio
async def test_combined_recovery_and_update_notification_is_deduplicated(
    monkeypatch, isolated_cookie_cache
) -> None:
    sent = _capture_notify(monkeypatch)
    await isolated_cookie_cache.mark_expired("weibo")
    result = CookieCloudSyncResult(
        True,
        cookie_string="SUB=fresh",
        wrote_file=True,
        changed_fields=("weibo.cookie",),
        observation=SubObservation("fff", True, 0.0, False),
    )

    await notify.notify_after_cookiecloud_sync(
        AppConfig(),
        result,
        source="CookieCloud 按需恢复",
        previous_cookie="SUB=old",
    )
    duplicate = CookieCloudSyncResult(
        True,
        cookie_string="SUB=fresh",
        wrote_file=False,
        observation=SubObservation("fff", True, 0.0, False),
    )
    await notify.notify_after_cookiecloud_sync(
        AppConfig(weibo_cookie="SUB=fresh"),
        duplicate,
        source="CookieCloud 按需恢复",
        previous_cookie="SUB=fresh",
    )

    assert len(sent) == 1
    assert sent[0]["title"] == "🍪 微博 Cookie 已恢复并更新"
    assert "监控已继续工作" in sent[0]["description"]
    assert isolated_cookie_cache.is_valid("weibo") is True


@pytest.mark.asyncio
async def test_refresh_cookiecloud_success_notifies_recovery(
    monkeypatch, isolated_cookie_cache
) -> None:
    sent = _capture_notify(monkeypatch)
    await isolated_cookie_cache.mark_expired("weibo")
    config = AppConfig(
        weibo_cookie="SUB=old",
        cookiecloud_enabled=True,
        cookiecloud_url="http://127.0.0.1:8088",
        cookiecloud_uuid="demo-uuid",
        cookiecloud_password="demo-password",
    )

    async def fake_pull(config_arg):
        return CookieCloudSyncResult(
            True,
            cookie_string="SUB=new",
            wrote_file=True,
            changed_fields=("weibo.cookie",),
            observation=SubObservation("abc", True, 0.0, False),
        )

    async def fake_send(config_arg, summary):
        return None

    monkeypatch.setattr(refresh, "get_config", lambda reload=False: config)
    monkeypatch.setattr(refresh, "_send_summary", fake_send)
    monkeypatch.setattr("src.tasks.weibo_cookie_sync.pull_and_apply_cookiecloud", fake_pull)
    monkeypatch.setattr(
        "src.tasks.weibo_cookie_sync.sub_stale_warning_needed",
        lambda config_arg, observation=None: False,
    )
    monkeypatch.setattr(
        "src.tasks.weibo_cookie_notify.send_weibo_cookie_status_notification",
        notify.send_weibo_cookie_status_notification,
    )

    outcome = await refresh.run_weibo_cookie_refresh_once()

    assert outcome is refresh.TASK_SUCCESS
    assert isolated_cookie_cache.is_valid("weibo") is True
    assert len(sent) == 1
    assert sent[0]["title"] == "🍪 微博 Cookie 已恢复并更新"


@pytest.mark.asyncio
async def test_monitor_cycle_deduplicates_recovery_and_cooldown_logs(
    monkeypatch, isolated_cookie_cache, caplog
) -> None:
    monitor = WeiboMonitor(
        AppConfig(
            weibo_uids="1,2,3",
            cookiecloud_enabled=True,
            cookiecloud_url="http://127.0.0.1:8088",
            cookiecloud_uuid="demo-uuid",
            cookiecloud_password="demo-password",
        )
    )
    calls = {"count": 0}
    monitor.push = AsyncMock()
    monitor.push.send_news.return_value = {"results": {"ops": True}, "errors": []}

    async def fake_recover(config, reason="登录失效"):
        calls["count"] += 1
        return CookieCloudSyncResult(
            False,
            error="CookieCloud 按需恢复冷却中",
            skipped_cooldown=True,
        )

    monkeypatch.setattr(
        "src.tasks.weibo_cookie_sync.try_recover_weibo_cookie_from_cookiecloud",
        fake_recover,
    )
    monkeypatch.setattr("src.core.cookiecloud.cookiecloud_ready", lambda config: True)

    with caplog.at_level("INFO"):
        await monitor.handle_cookie_expired(CookieExpiredError("expired-1"))
        await monitor.handle_cookie_expired(CookieExpiredError("expired-2"))
        await monitor.handle_cookie_expired(CookieExpiredError("expired-3"))

    assert calls["count"] == 1
    monitor.push.send_news.assert_awaited_once()
    assert caplog.text.count("CookieCloud 按需恢复冷却中") == 1
    assert isolated_cookie_cache.is_valid("weibo") is False
    assert isolated_cookie_cache.is_notified("weibo") is True


@pytest.mark.asyncio
@pytest.mark.parametrize("monitor_type", [WeiboMonitor, HuyaMonitor])
async def test_expired_alert_retries_only_after_new_verification(
    monitor_type, isolated_cookie_cache, monkeypatch
):
    config = AppConfig(weibo_uids="1", huya_rooms="1")
    monitor = monitor_type(config)
    platform = monitor.platform_name
    monkeypatch.setattr("src.monitors.weibo.monitor.get_config", lambda **kw: config)
    monkeypatch.setattr("src.monitors.huya_monitor.get_config", lambda **kw: config)
    monitor.get_info = AsyncMock(side_effect=CookieExpiredError("expired"))
    await monitor.handle_cookie_expired(CookieExpiredError("expired"))
    assert not isolated_cookie_cache.is_notified(platform)
    monitor.push = AsyncMock()
    monitor.push.send_news.side_effect = [
        {"results": {}, "errors": ["failed"]},
        {"results": {"ops": True}, "errors": []},
    ]
    await monitor.run()
    assert not isolated_cookie_cache.is_notified(platform)
    await monitor.run()
    assert isolated_cookie_cache.is_notified(platform)
    await monitor.run()
    assert monitor.push.send_news.await_count == 2


@pytest.mark.asyncio
async def test_failed_cookie_update_does_not_suppress_next_notice(isolated_cookie_cache):
    config = AppConfig(weibo_cookie="SUB=changed")
    push = AsyncMock()
    push.send_news.side_effect = [
        {"results": {}, "errors": ["failed"]},
        {"results": {"ops": True}, "errors": []},
    ]
    for _ in range(3):
        await notify.notify_weibo_cookie_transition(
            config, source="test", cookie_updated=True, push=push
        )
    assert push.send_news.await_count == 2
    push.close.assert_not_awaited()


@pytest.mark.asyncio
async def test_monitor_verification_recovers_via_cookiecloud(
    monkeypatch, isolated_cookie_cache
) -> None:
    sent = _capture_notify(monkeypatch)
    await isolated_cookie_cache.mark_expired("weibo")
    config = AppConfig(
        weibo_uids="1",
        weibo_cookie="SUB=old",
        cookiecloud_enabled=True,
        cookiecloud_url="http://127.0.0.1:8088",
        cookiecloud_uuid="demo-uuid",
        cookiecloud_password="demo-password",
    )
    monitor = WeiboMonitor(config)
    monitor.push = SimpleNamespace()
    processed: list[str] = []

    async def fake_recover(config_arg, reason="登录失效"):
        return CookieCloudSyncResult(
            True,
            cookie_string="SUB=new",
            wrote_file=True,
            changed_fields=("weibo.cookie",),
            observation=SubObservation("abc", True, 0.0, False),
        )

    async def fake_process(uid: str):
        processed.append(uid)

    monkeypatch.setattr(
        "src.tasks.weibo_cookie_sync.try_recover_weibo_cookie_from_cookiecloud",
        fake_recover,
    )
    monkeypatch.setattr("src.core.cookiecloud.cookiecloud_ready", lambda config_arg: True)
    monkeypatch.setattr("src.monitors.weibo.monitor.get_config", lambda reload=False: config)
    monkeypatch.setattr(monitor, "process_user", fake_process)
    monitor.db = SimpleNamespace()

    await monitor.run()

    assert processed == ["1"]
    assert isolated_cookie_cache.is_valid("weibo") is True
    assert len(sent) == 1
    assert sent[0]["title"] == "🍪 微博 Cookie 已恢复并更新"


@pytest.mark.asyncio
async def test_monitor_manual_cookie_update_sends_recovery_once(
    monkeypatch, isolated_cookie_cache
) -> None:
    sent = _capture_notify(monkeypatch)
    await isolated_cookie_cache.mark_expired("weibo")
    old_config = AppConfig(weibo_uids="1", weibo_cookie="SUB=old")
    new_config = AppConfig(weibo_uids="1", weibo_cookie="SUB=new")
    monitor = WeiboMonitor(old_config)
    monitor.push = SimpleNamespace()
    processed: list[str] = []

    async def fake_process(uid: str):
        processed.append(uid)

    monkeypatch.setattr("src.monitors.weibo.monitor.get_config", lambda reload=False: new_config)
    monkeypatch.setattr(monitor, "process_user", fake_process)
    monitor.db = SimpleNamespace()

    await monitor.run()
    await monitor.run()

    assert processed == ["1", "1"]
    assert isolated_cookie_cache.is_valid("weibo") is True
    assert len(sent) == 1
    assert sent[0]["title"] == "🍪 微博 Cookie 已恢复"
    assert "配置更新" in sent[0]["description"]


def test_notify_helpers_never_include_cookie_secrets() -> None:
    title, description = notify.build_weibo_cookie_status_message(
        recovered=True,
        cookie_updated=True,
        source="CookieCloud 按需恢复",
        sub_rotated=False,
    )

    assert title
    assert "SUB=secret" not in description
    assert "XSRF-TOKEN" not in description
    cache = get_cookie_cache()
    assert cache is not None
