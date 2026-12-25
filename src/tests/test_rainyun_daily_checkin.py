from __future__ import annotations

from types import SimpleNamespace

import pytest


def _import_rainyun_modules():
    pytest.importorskip("selenium")
    pytest.importorskip("ddddocr")
    from src.tasks.rainyun.browser import cap, locators, session

    return cap, locators, session


def test_new_daily_checkin_locators_are_registered():
    _, locators, _ = _import_rainyun_modules()
    assert locators.DAILY_CHECKIN_TASK_CSS == "button.daily-check-in-task"
    assert locators.DAILY_CHECKIN_REWARD_CSS == "button.daily-check-in__reward"
    assert "去签到" in locators.XPATH_CONFIG["SIGN_IN_BTN"]


def test_cap_dialog_visible_detects_widget():
    cap, _, _ = _import_rainyun_modules()
    widget = SimpleNamespace(is_displayed=lambda: True)
    driver = SimpleNamespace(find_elements=lambda *args: [widget])
    assert cap.cap_dialog_visible(driver) is True


def test_click_cap_trigger_uses_shadow_dom_script():
    cap, _, _ = _import_rainyun_modules()
    widget = SimpleNamespace(is_displayed=lambda: True)
    calls = []

    def execute_script(script, element):
        calls.append(element)
        return "clicked"

    driver = SimpleNamespace(
        find_elements=lambda *args: [widget],
        execute_script=execute_script,
    )
    assert cap.click_cap_trigger(driver, wait_seconds=1) is True
    assert calls == [widget]


def test_handle_cap_if_present_returns_true_when_absent(monkeypatch):
    cap, _, _ = _import_rainyun_modules()
    monkeypatch.setattr(cap, "cap_dialog_visible", lambda driver: False)
    driver = SimpleNamespace()
    assert cap.handle_cap_if_present(driver, wait_seconds=0.2) is True


def test_ensure_virtual_display_skips_when_display_already_set(monkeypatch):
    _, _, session = _import_rainyun_modules()
    monkeypatch.setenv("DISPLAY", ":1")
    session.ensure_virtual_display()
    assert session.os.environ["DISPLAY"] == ":1"


def test_rainyun_browser_session_does_not_force_headless(monkeypatch):
    _, _, session = _import_rainyun_modules()
    config_cls = session.RainyunRunConfig
    config = config_cls(
        rainyun_user="test",
        rainyun_pwd="secret",
        rainyun_api_key="",
        display_name="test",
        cookie_file="",
    )
    captured = {}

    def fake_chrome(*, service=None, options=None):
        captured["arguments"] = list(options.arguments)
        return object()

    monkeypatch.setattr(session, "_default_chrome_binary", lambda: "/usr/bin/google-chrome-stable")
    monkeypatch.setattr(session, "_get_chromedriver_path", lambda *args, **kwargs: None)
    monkeypatch.setattr(session, "_resolve_chromedriver_via_manager", lambda chrome_bin: None)
    monkeypatch.setattr(session.webdriver, "Chrome", fake_chrome)

    session.BrowserSession(config, linux=True)._init_selenium()

    assert "--headless" not in captured["arguments"]
    assert "--window-size=1280,900" in captured["arguments"]
