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


def test_click_cap_trigger_uses_native_mouse_click(monkeypatch):
    cap, _, _ = _import_rainyun_modules()
    widget = SimpleNamespace(is_displayed=lambda: True)
    trigger = SimpleNamespace(get_attribute=lambda name: None)
    clicks = []

    def execute_script(script, element):
        assert element is widget
        return trigger

    class FakeActions:
        def __init__(self, driver):
            self.driver = driver

        def move_to_element(self, element):
            clicks.append(element)
            return self

        def pause(self, _seconds):
            return self

        def click(self):
            return self

        def perform(self):
            clicks.append("perform")

    monkeypatch.setattr(cap, "ActionChains", FakeActions)
    driver = SimpleNamespace(
        find_elements=lambda *args: [widget],
        execute_script=execute_script,
    )
    assert cap.click_cap_trigger(driver, wait_seconds=1) is True
    assert clicks == [trigger, "perform"]


def test_wait_cap_finished_rejects_failure_toast(monkeypatch):
    cap, _, _ = _import_rainyun_modules()
    monkeypatch.setattr(cap, "cap_dialog_visible", lambda driver: False)
    monkeypatch.setattr(cap.time, "sleep", lambda _seconds: None)
    toast = SimpleNamespace(is_displayed=lambda: True, text="验证码 人机验证失败，请重试")
    driver = SimpleNamespace(find_elements=lambda *args: [toast])
    assert cap.read_cap_failure(driver) == "验证码 人机验证失败，请重试"
    assert cap.wait_cap_finished(driver, wait_seconds=0.2) is False


def test_wait_cap_finished_does_not_treat_dialog_close_as_success_when_toast_appears(monkeypatch):
    cap, _, _ = _import_rainyun_modules()
    visible = {"value": True}

    def dialog_visible(_driver):
        return visible["value"]

    def fake_sleep(_seconds):
        visible["value"] = False

    monkeypatch.setattr(cap, "cap_dialog_visible", dialog_visible)
    monkeypatch.setattr(cap, "_visible_widgets", lambda driver: [])
    monkeypatch.setattr(cap.time, "sleep", fake_sleep)
    toast = SimpleNamespace(is_displayed=lambda: True, text="人机验证失败，请重试")

    def find_elements(*_args):
        return [] if visible["value"] else [toast]

    driver = SimpleNamespace(find_elements=find_elements)
    assert cap.wait_cap_finished(driver, wait_seconds=2) is False


def test_handle_cap_if_present_returns_true_when_absent(monkeypatch):
    cap, _, _ = _import_rainyun_modules()
    monkeypatch.setattr(cap, "cap_dialog_visible", lambda driver: False)
    driver = SimpleNamespace()
    assert cap.handle_cap_if_present(driver, wait_seconds=0.2) is True


def test_ensure_virtual_display_skips_when_display_already_set(monkeypatch):
    _, _, session = _import_rainyun_modules()
    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setattr(session.os.path, "exists", lambda path: path == "/tmp/.X11-unix/X1")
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

    browser = session.BrowserSession(config, linux=True)
    browser._init_selenium()
    try:
        assert "--headless" not in captured["arguments"]
        assert "--window-size=1280,900" in captured["arguments"]
        assert "--lang=zh-CN" in captured["arguments"]
        assert "--disable-blink-features=AutomationControlled" in captured["arguments"]
        assert any(arg.startswith("--user-data-dir=") for arg in captured["arguments"])
        assert browser.user_data_dir
    finally:
        browser.close()
