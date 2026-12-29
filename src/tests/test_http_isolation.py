import logging
from unittest.mock import AsyncMock

import aiohttp
import pytest

from src.core.http import anonymous_session, close_http, start_http
from src.monitors.weibo_monitor import WeiboMonitor
from src.push_channel.manager import build_push_manager
from src.settings.config import AppConfig


@pytest.mark.asyncio
async def test_anonymous_pools_never_share_platform_credentials(monkeypatch):
    start_http()
    try:
        monitor = WeiboMonitor(AppConfig(weibo_uids="1", weibo_cookie="sid=private"))
        platform = await monitor._get_session()
        channel = AsyncMock()
        monkeypatch.setattr(
            "src.push_channel.manager.get_push_channel", lambda cfg, session: channel
        )
        manager = await build_push_manager([{"name": "test"}], platform, logging.getLogger())
        media = monitor.media_session()
        public, _ = anonymous_session("public")
        assert platform.headers["Cookie"] == "sid=private"
        assert len({media, manager.session, public, platform}) == 4
        for client in (media, manager.session, public):
            assert "Cookie" not in client.headers and "Authorization" not in client.headers
            assert isinstance(client.cookie_jar, aiohttp.DummyCookieJar)
        await manager.close()
        await monitor.close()
        assert platform.closed and not media.closed
        assert anonymous_session("media")[0] is media
    finally:
        await close_http()
    assert media.closed and public.closed and manager.session.closed
