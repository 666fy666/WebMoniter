"""Web 响应耗时与动态 API 缓存控制，不记录请求数据或查询参数。"""

import asyncio
import logging
import time
import uuid

from starlette.datastructures import MutableHeaders
from starlette.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.observability.metrics import record_request

logger = logging.getLogger(__name__)


class WebGZipMiddleware:
    def __init__(self, app: ASGIApp, minimum_size: int = 1024, compresslevel: int = 5) -> None:
        self.app = app
        self.compressed_app = GZipMiddleware(
            app, minimum_size=minimum_size, compresslevel=compresslevel
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if path.startswith(("/weibo_img/", "/static/images/")):
            await self.app(scope, receive, send)
        else:
            await self.compressed_app(scope, receive, send)


class WebPerformanceMiddleware:
    def __init__(self, app: ASGIApp, slow_request_seconds: float = 0.5) -> None:
        self.app = app
        self.slow_request_seconds = slow_request_seconds

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()

        api = scope.get("path", "").startswith("/api/")
        request_id = uuid.uuid4().hex
        status = 500

        async def send_response(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["Server-Timing"] = f"app;dur={(time.perf_counter() - started) * 1000:.1f}"
                headers["X-Request-ID"] = request_id
                if api:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        try:
            await self.app(scope, receive, send_response)
        except asyncio.CancelledError:
            status = 499
            raise
        except Exception:
            status = 500
            raise
        finally:
            elapsed = time.perf_counter() - started
            route = getattr(scope.get("route"), "path", "unmatched")
            if api:
                record_request(scope["method"], route, status, elapsed * 1000)
            if elapsed >= self.slow_request_seconds:
                logger.warning(
                    "Web 慢请求 method=%s route=%s status=%s duration_ms=%.1f request_id=%s",
                    scope["method"],
                    route,
                    status,
                    elapsed * 1000,
                    request_id,
                )
