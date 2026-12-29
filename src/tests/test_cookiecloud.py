"""CookieCloud 解密、Cookie 提取与按需恢复测试。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from src.core import cookiecloud
from src.core.weibo_cookie_state import (
    hash_sub_cookie,
    last_recovery_fingerprint,
    observe_sub_cookie,
    recovery_cooldown_remaining,
    sub_unchanged_for_days,
)
from src.core.weibo_http import WEIBO_SPA_CONFIG_URL
from src.settings.config import AppConfig, load_config_from_yml
from src.settings.config_writer import ConfigUpdateResult
from src.tasks import weibo_cookie_refresh as refresh
from src.tasks import weibo_cookie_sync as sync

# 由 CryptoJS 4.2.0 AES.encrypt 生成的真实 Salted__ 测试向量。
_CRYPTOJS_UUID = "test-uuid-1234"
_CRYPTOJS_PASSWORD = "test-password"
_CRYPTOJS_PLAINTEXT = (
    '{"cookie_data":{".weibo.com":[{"name":"SUB","value":"sub-value","domain":".weibo.com",'
    '"expirationDate":2000000000},{"name":"SUBP","value":"subp-value","domain":".weibo.com"},'
    '{"name":"XSRF-TOKEN","value":"xsrf-value","domain":".weibo.com"}]},"local_storage_data":{}}'
)
_CRYPTOJS_ENCRYPTED = (
    "U2FsdGVkX1+YKMB9qPD4wOlT3dF3VsYX7qJjVFFiXDeW5pOLpBsDxpFKfkt3PI7GeIOCIKeBKEvh4rY9yarug38VS5"
    "r5qiKQNfu24afUHCwkCSsMhIUpBCBBVdCS1c1tkKhXU6n1tJo6APg5l3KD6quPb7OwaU3x228vcNGsc/0lT9S3xNe5"
    "KAxVTaJFYApqLcQQgsY3xdsbYuWASTrjGdULlvRpaPdjyn0m4+TBYZ05k1riSEQOZPxUf0CLHNDfFfhRU4GC0saoPV"
    "wniF0KvaOixhb+SRlE/q65wePNbkG1RjYo8x6GHhapSFYHWkiholjUVKtTKX/rqjQUPfhWSje7bo2NM0auWqb1mDBQ"
    "s86/c1osac1OHKYPa21oSJeU"
)


def test_decrypt_real_cryptojs_salted_vector() -> None:
    payload = cookiecloud.decrypt_cookiecloud_payload(
        _CRYPTOJS_ENCRYPTED,
        _CRYPTOJS_UUID,
        _CRYPTOJS_PASSWORD,
    )

    assert payload == json.loads(_CRYPTOJS_PLAINTEXT)
    assert payload["cookie_data"][".weibo.com"][0]["value"] == "sub-value"


def test_decrypt_rejects_wrong_password() -> None:
    with pytest.raises(cookiecloud.CookieCloudError):
        cookiecloud.decrypt_cookiecloud_payload(
            _CRYPTOJS_ENCRYPTED,
            _CRYPTOJS_UUID,
            "wrong-password",
        )


def test_extract_weibo_cookies_matches_domains_skips_expired_and_formats() -> None:
    payload = {
        "cookie_data": {
            ".weibo.com": [
                {
                    "name": "SUB",
                    "value": "fresh-sub",
                    "domain": ".weibo.com",
                    "expirationDate": 2_000_000_000,
                },
                {
                    "name": "EXPIRED",
                    "value": "gone",
                    "domain": ".weibo.com",
                    "expirationDate": 10,
                },
                {"name": "SUBP", "value": "subp", "domain": ".weibo.com"},
            ],
            "weibo.com": [
                {"name": "XSRF-TOKEN", "value": "xsrf", "domain": "weibo.com"},
                {"name": "SUB", "value": "older-sub", "domain": "weibo.com", "expirationDate": 20},
            ],
            ".example.com": [
                {"name": "SID", "value": "ignored", "domain": ".example.com"},
            ],
            ".sina.com.cn": [
                {"name": "SSOLoginState", "value": "sso", "domain": ".sina.com.cn"},
            ],
        }
    }

    cookie = cookiecloud.extract_weibo_cookie_string(
        payload,
        ["weibo.com", "sina.com.cn"],
        now=1_700_000_000,
    )

    assert cookie.startswith("SUB=fresh-sub; SUBP=subp; XSRF-TOKEN=xsrf")
    assert "SSOLoginState=sso" in cookie
    assert "EXPIRED=" not in cookie
    assert "SID=" not in cookie
    assert "older-sub" not in cookie


def test_extract_accepts_legacy_domain_map_payload() -> None:
    payload = {
        ".weibo.com": [{"name": "SUB", "value": "legacy", "domain": ".weibo.com"}],
    }

    assert cookiecloud.extract_weibo_cookie_string(payload, ["weibo.com"]) == "SUB=legacy"


def test_mask_uuid_never_returns_full_value() -> None:
    uuid = "desktop-browser-uuid"
    masked = cookiecloud.mask_uuid(uuid)

    assert uuid not in masked
    assert masked.startswith("desk")
    assert masked.endswith("id")


def test_fetch_uses_plaintext_cookie_data_when_unencrypted(monkeypatch) -> None:
    class _Response:
        status_code = 200

        def json(self):
            return {
                "cookie_data": {
                    ".weibo.com": [{"name": "SUB", "value": "plain", "domain": ".weibo.com"}]
                }
            }

    class _Session:
        def get(self, url, timeout):
            assert url.endswith("/get/test-uuid-1234")
            return _Response()

        def close(self):
            return None

    monkeypatch.setattr(cookiecloud.requests, "Session", _Session)

    payload = cookiecloud.fetch_cookiecloud_payload(
        "http://127.0.0.1:8088",
        "test-uuid-1234",
        "unused",
    )
    assert cookiecloud.extract_weibo_cookie_string(payload) == "SUB=plain"


def test_load_cookiecloud_config_defaults_and_sample(tmp_path) -> None:
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        "\n".join(
            [
                "weibo:",
                "  cookie: SUB=abc",
                "cookiecloud:",
                "  enabled: true",
                "  url: http://127.0.0.1:8088",
                "  uuid: demo-uuid",
                "  password: demo-password",
                "  domains: weibo.com,sina.com.cn",
                "  recovery_cooldown_seconds: 120",
                "  sub_unchanged_warning_days: 6",
            ]
        ),
        encoding="utf-8",
    )

    loaded = AppConfig(**load_config_from_yml(str(config_path)))

    assert loaded.cookiecloud_enabled is True
    assert loaded.cookiecloud_url == "http://127.0.0.1:8088"
    assert loaded.cookiecloud_domains == ["weibo.com", "sina.com.cn"]
    assert loaded.cookiecloud_recovery_cooldown_seconds == 120
    assert AppConfig().cookiecloud_enabled is False


def test_sub_unchanged_detection_and_day6_warning(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("src.core.weibo_cookie_state.get_data_dir", lambda: tmp_path)
    first = observe_sub_cookie("SUB=alpha; SUBP=1", now=1_000_000)
    same = observe_sub_cookie("SUB=alpha; SUBP=2", now=1_000_000 + 5 * 86400)
    day6 = observe_sub_cookie("SUB=alpha; SUBP=3", now=1_000_000 + 6 * 86400)

    assert first.first_seen is True
    assert first.rotated is False
    assert same.rotated is False
    assert same.unchanged_days == pytest.approx(5)
    assert day6.unchanged_days == pytest.approx(6)
    assert sub_unchanged_for_days(6, now=1_000_000 + 6 * 86400) is True
    assert sync.sub_stale_warning_needed(
        AppConfig(cookiecloud_sub_unchanged_warning_days=6),
        day6,
    )

    rotated = observe_sub_cookie("SUB=beta; SUBP=3", now=1_000_000 + 6 * 86400 + 10)
    assert rotated.rotated is True
    assert hash_sub_cookie("SUB=alpha") != hash_sub_cookie("SUB=beta")


@pytest.mark.asyncio
async def test_recovery_skips_when_cookiecloud_disabled() -> None:
    result = await sync.try_recover_weibo_cookie_from_cookiecloud(AppConfig())

    assert result.success is False
    assert "未启用" in result.error


@pytest.mark.asyncio
async def test_recovery_cooldown_and_unreachable(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("src.core.weibo_cookie_state.get_data_dir", lambda: tmp_path)
    config = AppConfig(
        cookiecloud_enabled=True,
        cookiecloud_url="http://127.0.0.1:8088",
        cookiecloud_uuid="demo-uuid",
        cookiecloud_password="demo-password",
        cookiecloud_recovery_cooldown_seconds=1800,
        weibo_cookie="SUB=old",
    )
    calls = {"count": 0}

    async def fail_pull(config_arg=None, *, raw):
        calls["count"] += 1
        return sync.CookieCloudSyncResult(False, error="CookieCloud 请求失败（ConnectionError）")

    monkeypatch.setattr(sync, "pull_and_apply_cookiecloud", fail_pull)
    monkeypatch.setattr(sync, "get_config", lambda reload=False: config)
    monkeypatch.setattr(
        sync,
        "fetch_cookiecloud_raw",
        lambda url, uuid: {"encrypted": "fingerprint-old"},
    )

    first = await sync.try_recover_weibo_cookie_from_cookiecloud(config, reason="Cookie 失效")
    second = await sync.try_recover_weibo_cookie_from_cookiecloud(config, reason="Cookie 失效")

    assert first.success is False
    assert "请求失败" in first.error
    assert second.skipped_cooldown is True
    assert calls["count"] == 1
    assert recovery_cooldown_remaining(1800) > 0
    assert last_recovery_fingerprint() == cookiecloud.cookiecloud_remote_fingerprint(
        {"encrypted": "fingerprint-old"}
    )


def test_cookiecloud_ready_requires_complete_enabled_config() -> None:
    assert cookiecloud.cookiecloud_ready(AppConfig()) is False
    assert (
        cookiecloud.cookiecloud_ready(
            SimpleNamespace(
                cookiecloud_enabled=True,
                cookiecloud_url="http://127.0.0.1:8088",
                cookiecloud_uuid="id",
                cookiecloud_password="pw",
            )
        )
        is True
    )


def test_merge_cookie_pairs_keeps_original_order_and_appends_new_fields() -> None:
    merged = sync.merge_cookie_pairs(
        "SUB=live; ALC=alc",
        [("XSRF-TOKEN", "hydrated"), ("WBPSESS", "sess"), ("SUBP", "subp"), ("SUB", "live")],
    )

    assert merged == "SUB=live; ALC=alc; XSRF-TOKEN=hydrated; WBPSESS=sess; SUBP=subp"


class _FakeCookie:
    def __init__(self, name: str, value: str, domain: str = ".weibo.com") -> None:
        self.name = name
        self.value = value
        self.domain = domain


class _FakeHydrateResponse:
    def __init__(self, cookies: list[_FakeCookie] | None = None) -> None:
        self.status_code = 200
        self.cookies = cookies or []


def _cookiecloud_sync_config() -> AppConfig:
    return AppConfig(
        cookiecloud_enabled=True,
        cookiecloud_url="http://127.0.0.1:8088",
        cookiecloud_uuid="demo-uuid",
        cookiecloud_password="demo-password",
        weibo_enable=True,
        weibo_cookie="SUB=old",
        weibo_chaohua_enable=True,
        weibo_chaohua_cookie="SUB=old; XSRF-TOKEN=old",
    )


def _install_hydrate_session(
    monkeypatch, cookies_by_url: dict[str, list[_FakeCookie]]
) -> list[dict]:
    calls: list[dict] = []

    class FakeSession:
        def __init__(self) -> None:
            self.trust_env = True
            self.cookies: list[_FakeCookie] = []

        def get(self, url, **kwargs):
            calls.append({"url": url, "trust_env": self.trust_env, **kwargs})
            self.cookies = list(cookies_by_url.get(url, []))
            return _FakeHydrateResponse(self.cookies)

        def close(self) -> None:
            return None

    monkeypatch.setattr(sync.requests, "Session", FakeSession)
    return calls


@pytest.mark.asyncio
async def test_cookiecloud_hydrates_missing_xsrf_and_updates_weibo_and_chaohua(
    monkeypatch,
) -> None:
    config = _cookiecloud_sync_config()
    pulled = "SUB=live; ALC=alc"
    hydrated_cookies = [
        _FakeCookie("XSRF-TOKEN", "hydrated"),
        _FakeCookie("WBPSESS", "sess"),
        _FakeCookie("SUBP", "subp"),
    ]
    seen: dict = {}
    hydrate_calls = _install_hydrate_session(
        monkeypatch,
        {WEIBO_SPA_CONFIG_URL: hydrated_cookies},
    )

    def fake_validate(cookie_string, requirements, validation_uid):
        seen["validated_cookie"] = cookie_string
        seen["requirements"] = requirements
        seen["validation_uid"] = validation_uid
        return None

    async def fake_apply(path, updates):
        seen["updates"] = updates
        changed = tuple(".".join(update.path) for update in updates)
        return ConfigUpdateResult(changed, changed, (), True)

    monkeypatch.setattr(sync, "fetch_weibo_cookie_from_cookiecloud", lambda *args: pulled)
    monkeypatch.setattr(sync, "get_config", lambda reload=False: config)
    monkeypatch.setattr(sync, "apply_config_updates", fake_apply)
    monkeypatch.setattr(refresh, "_validate_cookie_sync", fake_validate)

    result = await sync.pull_and_apply_cookiecloud(config)

    expected = "SUB=live; ALC=alc; XSRF-TOKEN=hydrated; WBPSESS=sess; SUBP=subp"
    assert result.success is True
    assert result.cookie_string == expected
    assert [call["url"] for call in hydrate_calls] == [WEIBO_SPA_CONFIG_URL]
    assert hydrate_calls[0]["headers"]["Cookie"] == pulled
    assert seen["validated_cookie"] == expected
    assert seen["requirements"] == refresh.CookieValidationRequirements(
        validate_weibo=True,
        validate_chaohua=True,
    )
    assert [update.path for update in seen["updates"]] == [
        ("weibo", "cookie"),
        ("weibo_chaohua", "cookie"),
    ]
    assert all(update.value == expected for update in seen["updates"])
    assert result.changed_fields == ("weibo.cookie", "weibo_chaohua.cookie")


@pytest.mark.asyncio
async def test_cookiecloud_updates_weibo_when_xsrf_still_missing(monkeypatch, caplog) -> None:
    config = _cookiecloud_sync_config()
    pulled = "SUB=live; ALC=alc"
    seen: dict = {}
    hydrate_calls = _install_hydrate_session(monkeypatch, {})

    def fake_validate(cookie_string, requirements, validation_uid):
        seen["validated_cookie"] = cookie_string
        seen["requirements"] = requirements
        return None

    async def fake_apply(path, updates):
        seen["updates"] = updates
        changed = tuple(".".join(update.path) for update in updates)
        return ConfigUpdateResult(changed, changed, (), True)

    monkeypatch.setattr(sync, "fetch_weibo_cookie_from_cookiecloud", lambda *args: pulled)
    monkeypatch.setattr(sync, "get_config", lambda reload=False: config)
    monkeypatch.setattr(sync, "apply_config_updates", fake_apply)
    monkeypatch.setattr(refresh, "_validate_cookie_sync", fake_validate)

    with caplog.at_level("WARNING"):
        result = await sync.pull_and_apply_cookiecloud(config)

    assert result.success is True
    assert result.cookie_string == pulled
    assert [call["url"] for call in hydrate_calls] == [
        WEIBO_SPA_CONFIG_URL,
        "https://weibo.com/",
    ]
    assert seen["validated_cookie"] == pulled
    assert seen["requirements"] == refresh.CookieValidationRequirements(
        validate_weibo=True,
        validate_chaohua=False,
    )
    assert [update.path for update in seen["updates"]] == [("weibo", "cookie")]
    assert seen["updates"][0].value == pulled
    assert result.changed_fields == ("weibo.cookie",)
    assert "跳过微博超话 Cookie 写回" in caplog.text
    assert "XSRF-TOKEN" in caplog.text


def test_cookiecloud_remote_fingerprint_changes_with_payload_or_update_time() -> None:
    first = cookiecloud.cookiecloud_remote_fingerprint(
        {"encrypted": "cipher-a", "update_time": 100}
    )
    same = cookiecloud.cookiecloud_remote_fingerprint({"encrypted": "cipher-a", "update_time": 100})
    changed_cipher = cookiecloud.cookiecloud_remote_fingerprint(
        {"encrypted": "cipher-b", "update_time": 100}
    )
    changed_time = cookiecloud.cookiecloud_remote_fingerprint(
        {"encrypted": "cipher-a", "update_time": 200}
    )

    assert first == same
    assert first != changed_cipher
    assert first != changed_time
    assert "cipher-a" not in first


@pytest.mark.asyncio
async def test_recovery_cooldown_bypassed_when_remote_fingerprint_changes(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr("src.core.weibo_cookie_state.get_data_dir", lambda: tmp_path)
    config = AppConfig(
        cookiecloud_enabled=True,
        cookiecloud_url="http://127.0.0.1:8088",
        cookiecloud_uuid="demo-uuid",
        cookiecloud_password="demo-password",
        cookiecloud_recovery_cooldown_seconds=1800,
        weibo_cookie="SUB=old",
    )
    fingerprints = {"value": "fingerprint-old"}
    calls = {"count": 0}

    async def fake_pull(config_arg=None, *, raw):
        calls["count"] += 1
        if calls["count"] == 1:
            return sync.CookieCloudSyncResult(False, error="微博登录接口返回未登录状态")
        return sync.CookieCloudSyncResult(True, cookie_string="SUB=new", wrote_file=True)

    monkeypatch.setattr(sync, "pull_and_apply_cookiecloud", fake_pull)
    monkeypatch.setattr(sync, "get_config", lambda reload=False: config)
    monkeypatch.setattr(
        sync,
        "fetch_cookiecloud_raw",
        lambda url, uuid: {"encrypted": fingerprints["value"]},
    )

    first = await sync.try_recover_weibo_cookie_from_cookiecloud(config, reason="Cookie 失效")
    skipped = await sync.try_recover_weibo_cookie_from_cookiecloud(config, reason="Cookie 失效")
    fingerprints["value"] = "fingerprint-new"
    recovered = await sync.try_recover_weibo_cookie_from_cookiecloud(config, reason="Cookie 失效")

    assert first.success is False
    assert skipped.skipped_cooldown is True
    assert recovered.success is True
    assert calls["count"] == 2
    assert last_recovery_fingerprint() == cookiecloud.cookiecloud_remote_fingerprint(
        {"encrypted": "fingerprint-new"}
    )


@pytest.mark.asyncio
async def test_recovery_fetches_exactly_once(monkeypatch, tmp_path):
    from unittest.mock import AsyncMock, Mock

    monkeypatch.setattr("src.core.weibo_cookie_state.get_data_dir", lambda: tmp_path)
    cfg = AppConfig(
        cookiecloud_enabled=True,
        cookiecloud_url="https://example.org",
        cookiecloud_uuid="test",
        cookiecloud_password="test",
        weibo_cookie="SUB=new; XSRF-TOKEN=ok",
    )
    raw = {
        "cookie_data": {
            "weibo.com": [
                {"name": "SUB", "value": "new", "domain": "weibo.com"},
                {"name": "XSRF-TOKEN", "value": "ok", "domain": "weibo.com"},
            ]
        }
    }
    fetch = Mock(return_value=raw)
    monkeypatch.setattr(sync, "fetch_cookiecloud_raw", fetch)
    monkeypatch.setattr(cookiecloud, "fetch_cookiecloud_raw", fetch)
    monkeypatch.setattr(sync, "_validate_pulled_cookie", AsyncMock(return_value=""))
    monkeypatch.setattr(sync, "get_config", lambda **kw: cfg)
    monkeypatch.setattr(
        sync,
        "apply_config_updates",
        AsyncMock(return_value=sync.ConfigUpdateResult((), (), (), False)),
    )
    result = await sync.try_recover_weibo_cookie_from_cookiecloud(cfg)
    assert result.success and "SUB=new" in result.cookie_string
    fetch.assert_called_once()
    assert last_recovery_fingerprint() == cookiecloud.cookiecloud_remote_fingerprint(raw)
