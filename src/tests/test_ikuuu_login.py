"""登录状态与验证码终止行为回归；不模拟真实模型识别成功率。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from src.tasks import ikuuu_checkin as module
from src.tasks.ikuuu_captcha import (
    CaptchaKind,
    IkuuuCaptchaResetError,
    IkuuuCaptchaUnavailableError,
    IkuuuLoginRejectedError,
    classify_prompt,
    require_supported_challenge,
)


def config():
    return module.CheckinConfig(True, "ikuuu.top", "test@example.com", "test-only", "08:00", [], [])


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("请在下图依次点击 月桂酸", CaptchaKind.WORD),
        ("Select in this order", CaptchaKind.WORD),
        ("Click in order", CaptchaKind.WORD),
        ("选 3 个符合右图的图片", CaptchaKind.NINE),
        ("Select 3 images", CaptchaKind.NINE),
        ("请完成验证", CaptchaKind.UNKNOWN),
    ],
)
def test_challenge_classification(text, kind):
    assert classify_prompt(text) == kind
    panel = SimpleNamespace(
        text=text, is_displayed=lambda: True, find_elements=lambda *args: [object()]
    )
    driver = SimpleNamespace(find_elements=lambda *args: [panel])
    if kind in (CaptchaKind.NINE, CaptchaKind.WORD):
        require_supported_challenge(driver)
    else:
        with pytest.raises(IkuuuCaptchaUnavailableError, match=kind.value):
            require_supported_challenge(driver)


def test_hidden_challenge_does_not_block_login():
    panel = SimpleNamespace(is_displayed=lambda: False)
    require_supported_challenge(SimpleNamespace(find_elements=lambda *args: [panel]))


def _page_driver(url, *, logout=False, logout_displayed=True, dashboard=False, login_form=False):
    hidden_logout = SimpleNamespace(is_displayed=lambda: logout_displayed)
    visible_login = SimpleNamespace(is_displayed=lambda: True)

    def find_elements(by, selector):
        if login_form and ("email" in selector or "password" in selector):
            return [visible_login]
        if "logout" in selector:
            return [hidden_logout] if logout else []
        if dashboard and ("checkin" in selector or selector == "#checkin"):
            return [SimpleNamespace(is_displayed=lambda: False)]
        return []

    return SimpleNamespace(current_url=url, find_elements=find_elements)


@pytest.mark.parametrize(
    ("url", "logout", "authenticated"),
    [
        ("https://ikuuu.top/auth/login", True, False),
        ("https://ikuuu.top/user", False, False),
        ("https://evil.test/user", True, False),
        ("https://ikuuu.top/user", True, True),
    ],
)
def test_authenticated_page_requires_origin_path_and_logout(url, logout, authenticated):
    assert module._authenticated_user_page(_page_driver(url, logout=logout), config()) is authenticated


def test_authenticated_page_accepts_hidden_logout_and_dashboard_markers():
    assert module._authenticated_user_page(
        _page_driver("https://ikuuu.top/user", logout=True, logout_displayed=False),
        config(),
    )
    assert module._authenticated_user_page(
        _page_driver("https://ikuuu.top/user", dashboard=True),
        config(),
    )
    assert not module._authenticated_user_page(
        _page_driver("https://ikuuu.top/user", logout=True, login_form=True),
        config(),
    )


@pytest.mark.asyncio
async def test_captcha_failure_does_not_rediscover_domain_or_retry(monkeypatch):
    from src.core import browser_process

    login = AsyncMock(
        side_effect=browser_process.BrowserProcessError("IkuuuCaptchaUnavailableError")
    )
    discover = AsyncMock()
    monkeypatch.setattr(browser_process, "run_browser", login)
    monkeypatch.setattr(module, "_extract_ikuuu_domain_with_retry", discover)
    with pytest.raises(IkuuuCaptchaUnavailableError):
        await module._login_and_get_cookie(None, config())
    login.assert_called_once()
    discover.assert_not_awaited()


@pytest.mark.asyncio
async def test_captcha_reset_retries_login_instead_of_aborting(monkeypatch):
    from src.core import browser_process

    login = AsyncMock(
        side_effect=[
            browser_process.BrowserProcessError("IkuuuCaptchaResetError"),
            "session=test-only",
        ]
    )
    discover = AsyncMock(return_value="ikuuu.top")
    monkeypatch.setattr(browser_process, "run_browser", login)
    monkeypatch.setattr(module, "_extract_ikuuu_domain_with_retry", discover)
    monkeypatch.setattr(module.asyncio, "sleep", AsyncMock())
    assert await module._login_and_get_cookie(None, config()) == "session=test-only"
    assert login.await_count == 2


def test_login_reloads_page_after_icon_challenge_reset(monkeypatch):
    pytest.importorskip("selenium")
    from selenium.common.exceptions import TimeoutException
    from selenium.webdriver.support import ui

    class Element:
        text = ""

        def is_displayed(self):
            return True

        def is_enabled(self):
            return True

        def clear(self):
            pass

        def send_keys(self, value):
            pass

        def click(self):
            driver.current_url = "https://ikuuu.top/user"

    element = Element()
    driver = Mock()
    driver.current_url = "https://ikuuu.top/auth/login"
    driver.find_element.return_value = element
    driver.find_elements.return_value = []
    driver.get_cookies.return_value = [{"name": "session", "value": "test-only"}]
    attempts = {"count": 0}

    class Solver:
        def solve_if_present(self, browser, wait_for_challenge=False):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise IkuuuCaptchaResetError("icon")
            return True

    class Wait:
        def __init__(self, browser, timeout, ignored_exceptions=()):
            self.browser = browser

        def until(self, predicate):
            result = predicate(self.browser)
            if not result:
                raise TimeoutException()
            return result

    monkeypatch.setattr(ui, "WebDriverWait", Wait)
    monkeypatch.setattr(module, "_default_chrome_binary", lambda: "/test/chrome")
    monkeypatch.setattr(module, "_create_ikuuu_webdriver", lambda *args: driver)
    monkeypatch.setattr(module, "CaptchaSolver", Solver)
    monkeypatch.setattr(module, "_verified", lambda d: False)
    monkeypatch.setattr(module, "_click_login_submit", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "_login_completed", lambda *args, **kwargs: True)

    assert module._login_and_get_cookie_sync(config()) == "session=test-only"
    assert attempts["count"] >= 2
    assert driver.get.call_count >= 2
    driver.quit.assert_called_once()


@pytest.mark.parametrize("outcome", ["success", "anonymous", "captcha", "bad_password"])
def test_browser_login_and_cleanup(monkeypatch, outcome):
    pytest.importorskip("selenium")
    from selenium.common.exceptions import TimeoutException
    from selenium.webdriver.support import ui

    class Element:
        text = ""

        def is_displayed(self):
            return True

        def is_enabled(self):
            return True

        def clear(self):
            pass

        def send_keys(self, value):
            pass

        def click(self):
            if outcome == "success":
                driver.current_url = "https://ikuuu.top/user"

    element = Element()
    driver = Mock()
    driver.current_url = "https://ikuuu.top/auth/login"
    driver.find_element.return_value = element
    driver.get_cookies.return_value = [{"name": "session", "value": "test-only"}]

    def find_elements(by, selector):
        if "logout" in selector:
            return [element] if driver.current_url.endswith("/user") else []
        if "geetest_panel" in selector and outcome == "captcha":
            return [SimpleNamespace(text="请在下图依次点击", is_displayed=lambda: True)]
        if "alert-danger" in selector and outcome == "bad_password":
            return [SimpleNamespace(text="账号或密码错误", is_displayed=lambda: True)]
        return []

    driver.find_elements.side_effect = find_elements

    class Wait:
        def __init__(self, browser, timeout, ignored_exceptions=()):
            self.browser = browser

        def until(self, predicate):
            result = predicate(self.browser)
            if not result:
                raise TimeoutException()
            return result

    monkeypatch.setattr(ui, "WebDriverWait", Wait)
    monkeypatch.setattr(module, "_default_chrome_binary", lambda: "/test/chrome")
    monkeypatch.setattr(module, "_create_ikuuu_webdriver", lambda *args: driver)
    if outcome != "captcha":
        monkeypatch.setattr(module, "CaptchaSolver", Mock)
    if outcome == "success":
        assert module._login_and_get_cookie_sync(config()) == "session=test-only"
    else:
        with pytest.raises(IkuuuLoginRejectedError):
            module._login_and_get_cookie_sync(config())
        driver.get_cookies.assert_not_called()
    driver.quit.assert_called_once()


def test_login_submit_retries_when_geetest_overlay_intercepts(monkeypatch):
    pytest.importorskip("selenium")
    from selenium.common.exceptions import ElementClickInterceptedException

    button = Mock()
    button.click.side_effect = [ElementClickInterceptedException("overlay"), None]
    driver = Mock()
    driver.find_element.return_value = button
    wait = Mock()
    wait.until.return_value = button
    monkeypatch.setattr(module, "wait_for_geetest_overlay_gone", lambda *args, **kwargs: None)
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)

    module._click_login_submit(driver, wait)

    assert button.click.call_count == 2
    driver.execute_script.assert_called()


def test_login_submit_falls_back_to_script_click(monkeypatch):
    pytest.importorskip("selenium")
    from selenium.common.exceptions import ElementClickInterceptedException

    button = Mock()
    button.click.side_effect = ElementClickInterceptedException("overlay")
    driver = Mock()
    wait = Mock()
    wait.until.return_value = button
    monkeypatch.setattr(module, "wait_for_geetest_overlay_gone", lambda *args, **kwargs: None)
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)

    module._click_login_submit(driver, wait)

    assert driver.execute_script.call_args_list[-1].args[1] is button


def test_visible_second_factor_stops_login():
    driver = SimpleNamespace(
        find_elements=lambda by, selector: (
            [SimpleNamespace(is_displayed=lambda: True)] if selector == '[id="2fa-form"]' else []
        )
    )
    assert "二步验证" in (module._visible_login_challenge(driver) or "")


def test_invalid_challenge_selector_does_not_crash_login_check():
    def find_elements(by, selector):
        if selector == '[id="2fa-form"]':
            raise RuntimeError("invalid selector: An invalid or illegal selector was specified")
        return []

    driver = SimpleNamespace(find_elements=find_elements)
    assert module._visible_login_challenge(driver) is None


@pytest.mark.parametrize(
    ("payload", "ok", "snippet"),
    [
        ({"ret": 1, "msg": "获得了 128 MB 流量"}, True, "获得了"),
        ({"ret": 0, "msg": "您今天已经签到过了"}, True, "已经签到"),
        ({"ret": "1", "msg": "签到成功"}, True, "签到成功"),
        ({"ret": 0, "msg": "签到失败"}, False, "签到失败"),
    ],
)
def test_interpret_checkin_payload(payload, ok, snippet):
    result_ok, msg = module._interpret_checkin_payload(payload)
    assert result_ok is ok
    assert snippet in msg


class _CheckinResponse:
    def __init__(self, *, status=200, payload=None, location=""):
        self.status = status
        self._payload = payload or {}
        self.headers = {"Location": location} if location else {}

    async def json(self, content_type=None):
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _CheckinSession:
    def __init__(self, response: _CheckinResponse):
        self.response = response
        self.kwargs = None

    def post(self, url, **kwargs):
        self.kwargs = kwargs
        return self.response


@pytest.mark.asyncio
async def test_checkin_treats_login_redirect_as_auth_failure():
    session = _CheckinSession(_CheckinResponse(status=302, location="/auth/login"))
    ok, msg = await module._checkin(session, config(), "session=test-only")
    assert ok is False
    assert "登录状态无效" in msg
    assert session.kwargs["allow_redirects"] is False


@pytest.mark.asyncio
async def test_checkin_accepts_success_json():
    session = _CheckinSession(_CheckinResponse(payload={"ret": 1, "msg": "获得了 64 MB 流量"}))
    ok, msg = await module._checkin(session, config(), "session=test-only")
    assert ok is True
    assert "获得了" in msg
