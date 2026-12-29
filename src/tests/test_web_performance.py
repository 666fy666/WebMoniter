"""预热生命周期、缓存边界与响应头的回归验证。"""

import asyncio
import gzip
import json
import logging
from types import SimpleNamespace

import pytest

from src.core import http
from src.web import warmup
from src.web.app import create_web_app
from src.web.middleware import WebPerformanceMiddleware
from src.web.static_files import STATIC_ASSET_VERSION, VersionedStaticFiles


async def _request(app, path, query=b"", headers=()):
    messages = []
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "root_path": "",
        "scheme": "http",
        "query_string": query,
        "headers": list(headers),
        "http_version": "1.1",
        "server": ("test", 80),
        "client": ("test", 1),
    }

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    await app(scope, receive, send)
    return messages


@pytest.mark.asyncio
async def test_api_no_store_and_timing_preserve_auth_contract():
    messages = await _request(create_web_app(), "/api/v1/tasks")
    assert messages[0]["status"] == 401
    headers = dict(messages[0]["headers"])
    assert headers[b"cache-control"] == b"no-store"
    assert headers[b"server-timing"].startswith(b"app;dur=")
    assert "detail" in json.loads(messages[1]["body"])


@pytest.mark.asyncio
async def test_compressed_static_file_and_versioned_cache_preserve_content():
    messages = await _request(
        create_web_app(),
        "/static/icons.svg",
        f"v={STATIC_ASSET_VERSION}".encode(),
        [(b"accept-encoding", b"gzip")],
    )
    headers = dict(messages[0]["headers"])
    assert headers[b"cache-control"] == b"public, max-age=31536000, immutable"
    assert headers[b"content-encoding"] == b"gzip"
    content = gzip.decompress(b"".join(message.get("body", b"") for message in messages[1:]))
    assert b"<symbol" in content


@pytest.mark.asyncio
async def test_missing_media_does_not_get_immutable_cache_headers():
    messages = await _request(create_web_app(), "/weibo_img/missing-image.jpg")
    assert messages[0]["status"] == 404
    assert b"cache-control" not in dict(messages[0]["headers"])


@pytest.mark.asyncio
async def test_binary_images_skip_redundant_compression():
    messages = await _request(
        create_web_app(),
        "/static/images/liquid-landscape.webp",
        headers=[(b"accept-encoding", b"gzip")],
    )
    assert messages[0]["status"] == 200
    headers = dict(messages[0]["headers"])
    assert b"content-encoding" not in headers
    assert messages[1]["body"].startswith(b"RIFF")


def test_versionless_or_wrong_version_assets_are_revalidated():
    handler = VersionedStaticFiles(directory=".", asset_version="3")
    for query in (b"", b"v=2", b"v=3&v=2"):
        assert handler._cache_control_for_scope({"query_string": query}) == "no-cache"


@pytest.mark.asyncio
async def test_slow_request_logs_route_template_without_query_or_item_id(caplog):
    async def app(scope, receive, send):
        scope["route"] = SimpleNamespace(path="/api/data/{platform}/{item_id}")
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    await _request(
        WebPerformanceMiddleware(app, slow_request_seconds=0),
        "/api/data/weibo/private-user",
        b"token=private-token",
    )
    assert "route=/api/data/{platform}/{item_id}" in caplog.text
    assert "private-user" not in caplog.text
    assert "private-token" not in caplog.text


@pytest.mark.asyncio
async def test_tls_warmup_failure_is_isolated(monkeypatch, caplog):
    def fail_tls():
        raise RuntimeError("test")

    monkeypatch.setattr(warmup, "get_certifi_ssl_context", fail_tls)
    await warmup.warmup_web_resources()
    assert "stage=tls error=RuntimeError" in caplog.text


@pytest.mark.asyncio
async def test_warmup_can_be_cancelled():
    task = asyncio.create_task(asyncio.sleep(100))
    await warmup.stop_web_warmup(task)
    assert task.done()
    await warmup.stop_web_warmup(None)


def test_tls_context_reuses_verified_ca_configuration():
    context = http.get_certifi_ssl_context()
    assert http.get_certifi_ssl_context() is context
    assert context.check_hostname is True
    assert context.verify_mode == http.ssl.CERT_REQUIRED


@pytest.mark.asyncio
async def test_metrics_capture_full_response_and_avoid_sensitive_labels(monkeypatch):
    from src.observability import metrics

    monkeypatch.setattr(metrics, "_http", {})

    async def stream(scope, receive, send):
        scope["route"] = SimpleNamespace(path="/api/data/{platform}/{item_id}")
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await asyncio.sleep(0.01)
        await send({"type": "http.response.body", "body": b"{}"})

    messages = await _request(WebPerformanceMiddleware(stream), "/api/data/weibo/private-user")
    assert b"x-request-id" in dict(messages[0]["headers"])
    routes = metrics.diagnostics()["routes"]
    assert len(routes) == 1 and routes[0]["p95_ms"] >= 8
    assert "private-user" not in str(routes)

    async def failed(scope, receive, send):
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await _request(WebPerformanceMiddleware(failed), "/api/private-user")
    assert metrics.diagnostics()["routes"][-1]["statuses"] == {500: 1}


@pytest.mark.asyncio
async def test_full_readiness_requires_running_scheduler(monkeypatch):
    from unittest.mock import AsyncMock

    from apscheduler.schedulers.base import STATE_PAUSED, STATE_RUNNING

    from src.storage import database
    from src.web import app as module

    db = AsyncMock()
    db.__aenter__.return_value = db
    db.execute_query.return_value = [(1,)]
    monkeypatch.setattr(database, "AsyncDatabase", lambda: db)
    monkeypatch.setattr(module, "get_execution_service", lambda: AsyncMock())
    app = create_web_app()
    app.state.full_runtime = True
    assert (await _request(app, "/health/ready"))[0]["status"] == 503
    app.state.runtime_ready = True
    scheduler = SimpleNamespace(state=STATE_PAUSED)
    app.state.scheduler = SimpleNamespace(scheduler=scheduler, shutdown_requested=False)
    assert (await _request(app, "/health/ready"))[0]["status"] == 503
    scheduler.state = STATE_RUNNING
    assert (await _request(app, "/health/ready"))[0]["status"] == 200
    app.state.scheduler.shutdown_requested = True
    assert (await _request(app, "/health/ready"))[0]["status"] == 503


def test_log_emit_skips_directory_scan_and_protects_open_handler(tmp_path, monkeypatch):
    from src.jobs import log_manager

    handler = log_manager.DailyRotatingFileHandler(tmp_path, "test")
    try:
        enforce = log_manager.enforce_log_budget
        monkeypatch.setattr(
            log_manager, "enforce_log_budget", lambda *_: pytest.fail("inline scan")
        )
        handler.emit(logging.makeLogRecord({"msg": "kept"}))
        enforce(tmp_path, limit=0)
        assert list(tmp_path.glob("*.log"))
    finally:
        handler.close()


def test_benchmark_percentiles_are_nearest_rank_and_allow_empty_routes():
    from scripts.container_benchmark import distribution

    assert distribution([])["p95_ms"] is None
    assert distribution(range(1, 101)) == {
        "samples": 100,
        "p50_ms": 50,
        "p95_ms": 95,
        "p99_ms": 99,
    }
