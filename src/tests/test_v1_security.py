import json

import httpx
import pytest

from src.web import auth
from src.web.app import create_web_app
from src.web.routers import v1


@pytest.mark.asyncio
async def test_session_csrf_login_rotation_and_validation_redaction(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "AUTH_FILE", tmp_path / "auth.json")
    monkeypatch.setattr(auth, "WEB_SESSION_FILE", tmp_path / "sessions.json")
    monkeypatch.setenv("WEBMONITER_ADMIN_PASSWORD", "test-only-initial-password")
    v1._attempts.clear()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_web_app()), base_url="http://test"
    ) as client:
        assert (await client.get("/api/v1/tasks")).status_code == 401
        assert (await client.get("/api/v1/overview")).status_code == 401
        before = (await client.get("/api/v1/session")).json()
        assert not before["authenticated"]
        assert (
            await client.post(
                "/api/v1/login",
                json={"username": "admin", "password": "test-only-initial-password"},
            )
        ).status_code == 403
        headers = {"X-CSRF-Token": before["csrf_token"]}
        invalid = await client.post(
            "/api/v1/login", headers=headers, json={"username": "", "password": "sensitive-fixture"}
        )
        assert invalid.status_code == 422
        assert "sensitive-fixture" not in invalid.text
        response = await client.post(
            "/api/v1/login",
            headers=headers,
            json={"username": "admin", "password": "test-only-initial-password"},
        )
        assert response.status_code == 200
        token = response.json()["csrf_token"]
        assert token != before["csrf_token"]
        credentials = json.loads(auth.AUTH_FILE.read_text())
        assert credentials["password_hash"].startswith("$argon2id$")
        changed = await client.post(
            "/api/v1/password",
            headers={"X-CSRF-Token": token},
            json={"old_password": "test-only-initial-password", "new_password": "123"},
        )
        assert changed.status_code == 200
        assert auth.verify_password("123", auth.load_auth()["password_hash"])
        assert (await client.post("/api/v1/logout", headers=headers)).status_code == 403
        assert (
            await client.post(
                "/api/v1/logout",
                headers={"X-CSRF-Token": token, "Origin": "https://untrusted.example"},
            )
        ).status_code == 403
        assert (
            await client.post("/api/v1/logout", headers={"X-CSRF-Token": token})
        ).status_code == 200
        assert not (await client.get("/api/v1/session")).json()["authenticated"]


@pytest.mark.asyncio
async def test_login_rate_limit_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "AUTH_FILE", tmp_path / "auth.json")
    monkeypatch.setenv("WEBMONITER_ADMIN_PASSWORD", "test-only-initial-password")
    v1._attempts.clear()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_web_app()), base_url="http://test"
    ) as client:
        token = (await client.get("/api/v1/session")).json()["csrf_token"]
        for _ in range(5):
            response = await client.post(
                "/api/v1/login",
                headers={"X-CSRF-Token": token},
                json={"username": "admin", "password": "wrong"},
            )
            assert response.status_code == 401
        response = await client.post(
            "/api/v1/login",
            headers={"X-CSRF-Token": token},
            json={"username": "admin", "password": "wrong"},
        )
        assert response.status_code == 429
        assert response.headers["Retry-After"] == "300"
    v1._attempts.clear()


@pytest.mark.parametrize("initial_password", [None, "", "123", "custom-password"])
def test_random_initial_password_and_optional_override(tmp_path, monkeypatch, initial_password):
    monkeypatch.setattr(auth, "AUTH_FILE", tmp_path / "auth.json")
    monkeypatch.delenv("WEBMONITER_ADMIN_USERNAME", raising=False)
    if initial_password is None:
        monkeypatch.delenv("WEBMONITER_ADMIN_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("WEBMONITER_ADMIN_PASSWORD", initial_password)
    credentials = auth.load_auth()
    assert credentials["username"] == "admin"
    bootstrap = tmp_path / "initial_password.txt"
    if initial_password:
        assert not bootstrap.exists()
        assert auth.verify_password(initial_password, credentials["password_hash"])
    else:
        generated = bootstrap.read_text().strip()
        assert len(generated) >= 32
        assert not auth.verify_password("123", credentials["password_hash"])
        assert auth.verify_password(generated, credentials["password_hash"])
    monkeypatch.setenv("WEBMONITER_ADMIN_PASSWORD", "different-password")
    assert auth.load_auth() == credentials


def test_corrupt_auth_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "AUTH_FILE", tmp_path / "auth.json")
    monkeypatch.delenv("WEBMONITER_ADMIN_PASSWORD", raising=False)
    auth.AUTH_FILE.write_text("{}")
    with pytest.raises(RuntimeError):
        auth.load_auth()
    auth.AUTH_FILE.write_text("invalid")
    monkeypatch.setenv("WEBMONITER_ADMIN_PASSWORD", "test-only-initial-password")
    with pytest.raises(RuntimeError):
        auth.load_auth()


@pytest.mark.asyncio
async def test_overview_delta_and_restart_cache(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from src.jobs.execution import ExecutionService
    from src.settings.config import AppConfig

    cfg = AppConfig()
    service = ExecutionService(tmp_path / "runs.db")
    monkeypatch.setattr(v1, "get_config", lambda: cfg)
    monkeypatch.setattr(v1, "get_execution_service", lambda: service)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    await service.start()
    try:
        first = await v1.overview(request)
        assert first["reset"] and first["tasks"] and first["runs"] == []
        other = await v1.overview(request, first["version"])
        assert not other["tasks"] and "runs" not in other
        assert "queued" in other["metrics"]
        await service.submit("weibo_monitor", lambda: asyncio.sleep(0, result=True))
        await service.queue.join()
        delta = await v1.overview(request, first["version"])
        assert [row["job_id"] for row in delta["tasks"]] == ["weibo_monitor"]
        assert delta["runs"][0]["status"] == "success"
        assert (await v1.tasks(request, "expired"))["reset"]
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_single_auth_read_and_private_media(tmp_path, monkeypatch):
    import threading

    from src.web import app as module

    monkeypatch.setattr(module, "WEIBO_IMG_DIR", tmp_path / "weibo")
    monkeypatch.setattr(auth, "AUTH_FILE", tmp_path / "auth.json")
    monkeypatch.setattr(auth, "WEB_SESSION_FILE", tmp_path / "sessions.json")
    monkeypatch.setenv("WEBMONITER_PRIVATE_MEDIA", "1")
    monkeypatch.delenv("WEBMONITER_ADMIN_PASSWORD", raising=False)
    monkeypatch.delenv("WEBMONITER_ADMIN_USERNAME", raising=False)
    v1._attempts.clear()
    app = create_web_app()
    (module.WEIBO_IMG_DIR / "avatar.jpg").write_bytes(b"image")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/api/v1/metrics")).status_code == 401
        assert (await client.get("/weibo_img/avatar.jpg")).status_code == 401
        auth.load_auth()
        path = tmp_path / "initial_password.txt"
        password = path.read_text().strip()
        csrf = (await client.get("/api/v1/session")).json()["csrf_token"]
        login = await client.post(
            "/api/v1/login",
            headers={"X-CSRF-Token": csrf},
            json={"username": "admin", "password": password},
        )
        assert login.status_code == 200
        media = await client.get("/weibo_img/avatar.jpg")
        assert media.content == b"image" and media.headers["cache-control"] == "private, no-store"
        reads = []
        original = auth._load_session_records_locked

        def load(*args, **kwargs):
            reads.append(threading.current_thread())
            return original(*args, **kwargs)

        monkeypatch.setattr(auth, "_load_session_records_locked", load)
        for endpoint in ("data/invalid", "database/status", "metrics", "session"):
            reads.clear()
            response = await client.get("/api/v1/" + endpoint)
            assert response.status_code == (400 if endpoint == "data/invalid" else 200)
            assert len(reads) == 1 and reads[0] != threading.current_thread()

        changed = await client.post(
            "/api/v1/password",
            headers={"X-CSRF-Token": login.json()["csrf_token"]},
            json={"old_password": password, "new_password": "new-local-test-password"},
        )
        assert changed.status_code == 200 and not path.exists()


def test_typed_overview_does_not_emit_missing_runs():
    payload = {"tasks": [], "version": "abc", "reset": False, "metrics": {}}
    assert v1.OverviewResponse.model_validate(payload).model_dump(exclude_unset=True) == payload
    schema = create_web_app().openapi()
    assert set(schema["components"]["schemas"]["RunRecord"]["properties"]) == {
        "run_id",
        "job_id",
        "source",
        "status",
        "created_at",
        "started_at",
        "finished_at",
        "message",
        "total",
        "succeeded",
        "failed",
        "skipped",
        "duration_ms",
    }
