"""青龙 CLI smoke 测试。"""

import subprocess
import sys

import pytest

from src.ql.compat import load_config_from_env
from src.settings.config import AppConfig


def test_ql_list_includes_ikuuu_checkin() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "src.ql", "--list"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "ikuuu_checkin" in result.stdout
    assert "weibo_cookie_refresh" not in result.stdout


def test_rainyun_ql_single_account_env_builds_accounts(monkeypatch) -> None:
    monkeypatch.setenv("WEBMONITER_RAINYUN_ENABLE", "true")
    monkeypatch.setenv("WEBMONITER_RAINYUN_USERNAME", " user ")
    monkeypatch.setenv("WEBMONITER_RAINYUN_PASSWORD", " pass ")
    monkeypatch.setenv("WEBMONITER_RAINYUN_API_KEY", " key ")

    cfg = load_config_from_env("rainyun_checkin")

    assert cfg["rainyun_enable"] is True
    assert cfg["rainyun_accounts"] == [{"username": "user", "password": "pass", "api_key": "key"}]


@pytest.mark.parametrize("task_id", ["fr_checkin", None])
@pytest.mark.parametrize("prefix", ["WEBMONITER_", ""])
def test_fr_cookie_stays_a_single_header(monkeypatch, task_id, prefix):
    monkeypatch.delenv("WEBMONITER_FR_COOKIE", raising=False)
    monkeypatch.setenv("FR_COOKIE", "other=value")
    monkeypatch.setenv("WEBMONITER_FR_ENABLE", "true")
    cookie = "sid=fixture|part; pref=a,b"
    monkeypatch.setenv(prefix + "FR_COOKIE", cookie)

    config = AppConfig(**load_config_from_env(task_id))

    assert config.fr_enable
    assert config.fr_cookie == cookie


def test_fr_cookie_does_not_affect_other_ql_tasks(monkeypatch):
    monkeypatch.setenv("WEBMONITER_FR_COOKIE", "sid=fixture")
    monkeypatch.setenv("WEBMONITER_TIEBA_COOKIES", "BDUSS=one|BDUSS=two")

    config = AppConfig(**load_config_from_env("tieba_checkin"))

    assert config.fr_cookie == ""
    assert config.tieba_cookies == ["BDUSS=one", "BDUSS=two"]
