"""HTTP client helpers shared across tasks and monitors."""

import asyncio
import logging
import ssl
from functools import lru_cache
from typing import Literal

import aiohttp
import certifi
from yarl import URL

from src.observability.metrics import http_trace

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_certifi_ssl_context() -> ssl.SSLContext:
    """复用只读 TLS 配置，避免每个连接器重复加载 CA 文件。"""
    return ssl.create_default_context(cafile=certifi.where())


def create_certifi_connector(**kwargs) -> aiohttp.TCPConnector:
    """Create an aiohttp connector that verifies TLS with certifi's CA bundle."""
    return aiohttp.TCPConnector(ssl=get_certifi_ssl_context(), **kwargs)


Purpose = Literal["push", "public", "media"]
_limits = {"push": (4, 30), "public": (3, 15), "media": (3, 45)}
_sessions: dict[Purpose, aiohttp.ClientSession] = {}
_server_loop: asyncio.AbstractEventLoop | None = None


def platform_trace() -> aiohttp.TraceConfig:
    trace = http_trace()

    async def redirect(session, ctx, params):
        location = params.response.headers.get("Location") or params.response.headers.get("URI")
        if not location:
            return
        target = params.url.join(URL(location))
        if target.origin() != params.url.origin() and any(
            key in params.headers for key in ("Cookie", "Authorization", "X-XSRF-TOKEN")
        ):
            raise aiohttp.ClientError("已拒绝携带平台凭据的跨源重定向")

    trace.on_request_redirect.append(redirect)
    return trace


def start_http() -> None:
    global _server_loop
    _server_loop = asyncio.get_running_loop()


def anonymous_session(purpose: Purpose) -> tuple[aiohttp.ClientSession, bool]:
    """服务进程按用途复用无状态连接池，青龙等短生命周期调用者自行关闭。"""
    owned = asyncio.get_running_loop() is not _server_loop
    if not owned and purpose in _sessions:
        return _sessions[purpose], False
    limit, timeout = _limits[purpose]
    session = aiohttp.ClientSession(
        trace_configs=[http_trace()],
        cookie_jar=aiohttp.DummyCookieJar(),
        connector=create_certifi_connector(limit=limit),
        timeout=aiohttp.ClientTimeout(total=timeout),
    )
    if not owned:
        _sessions[purpose] = session
    return session, owned


async def close_http() -> None:
    global _server_loop
    _server_loop = None
    sessions = list(_sessions.values())
    _sessions.clear()
    await asyncio.gather(*(session.close() for session in sessions))


async def fetch_hitokoto_quote(
    *,
    timeout: float = 5,
) -> str:
    """获取一言语录，失败时返回空格占位。"""
    session, owned = anonymous_session("public")
    try:
        async with session.get(
            "https://v1.hitokoto.cn/",
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as resp:
            if resp.status == 200:
                hitokoto = await resp.json()
                return f"\n{hitokoto.get('hitokoto', '')} —— {hitokoto.get('from', '')}\n"
    except Exception as exc:
        logger.debug("获取一言语录失败: %s", exc)
    finally:
        if owned:
            await session.close()
    return " "
