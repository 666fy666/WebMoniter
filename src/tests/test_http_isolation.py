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


@pytest.mark.asyncio
async def test_real_wire_headers_and_cross_origin_redirect():
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    headers = []

    async def receive(request):
        headers.append(dict(request.headers))
        return web.Response(text="ok")

    dest = web.Application()
    dest.router.add_get("/", receive)
    async with TestServer(dest) as server:

        async def redirect(request):
            raise web.HTTPFound(location=str(server.make_url("/")))

        source = web.Application()
        source.router.add_get("/", redirect)
        async with TestServer(source) as origin:
            monitor = WeiboMonitor(AppConfig(weibo_uids="1", weibo_cookie="SUB=private"))
            platform = await monitor._get_session()
            push = await build_push_manager(
                [dict(name="wire", type="webhook", webhook_url=str(server.make_url("/")))],
                platform,
                logging.getLogger(),
            )
            try:
                with pytest.raises(aiohttp.ClientError, match="跨源"):
                    await platform.get(origin.make_url("/"))
                async with monitor.media_session().get(server.make_url("/")) as response:
                    assert response.status == 200
                result = await push.send_news(title="wire", description="hi", to_url="")
                assert not result["errors"]
                assert len(headers) == 2
                assert all("Cookie" not in row and "Authorization" not in row for row in headers)
            finally:
                await push.close()
                await monitor.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_webhook_preserves_query_values_and_body(method):
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    received = []

    async def receive(request):
        received.append((dict(request.query), await request.json() if method == "POST" else None))
        return web.Response(text="ok")

    app = web.Application()
    app.router.add_route(method, "/", receive)
    async with TestServer(app) as server:
        url = str(server.make_url("/")) + "?t={{title}}&c={{content}}&fixed=1"
        destination = dict(name="wire", type="webhook", webhook_url=url, request_method=method)
        push = await build_push_manager([destination], None, logging.getLogger())
        title, content = "A&B + #", "100%\n#话题# &fixed=2 + / ?"
        async with push:
            result = await push.send_news(title=title, description=content, to_url="")
        assert not result["errors"]
        ((query, body),) = received
        assert query == {"t": title, "c": content, "fixed": "1"}
        if method == "POST":
            assert body == {"btntxt": "阅读全文", "author": "FengYu"}
