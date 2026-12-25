"""雨云 Cap 人机验证处理。

官方页面使用 <cap-widget> 自定义元素，触发按钮位于 open shadow DOM。
点击触发后由浏览器完成 PoW，不伪造 token。
"""

from __future__ import annotations

import logging
import time

from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By

logger = logging.getLogger(__name__)

_CAP_TRIGGER_JS = """
const host = arguments[0];
const root = host.shadowRoot;
if (!root) return null;
return root.querySelector('.captcha-trigger, [role="button"]');
"""

_CAP_STATE_JS = """
const host = arguments[0];
const root = host.shadowRoot;
if (!root) return '';
const widget = root.querySelector('.captcha, cap-widget, [data-state]');
if (widget && widget.getAttribute('data-state')) return widget.getAttribute('data-state');
const label = root.querySelector('.label, .captcha-label, [data-state]');
return (label && (label.getAttribute('data-state') || label.textContent) || '').trim();
"""

_FAILURE_MARKERS = ("人机验证失败", "验证失败", "请重试")
_TOAST_CSS = ".q-notification, .q-notification__message, .q-toast, .toast, [role='alert']"


def cap_dialog_visible(driver) -> bool:
    try:
        dialogs = driver.find_elements(By.CSS_SELECTOR, ".cap-captcha-dialog, cap-widget")
    except Exception:
        return False
    for element in dialogs:
        try:
            if element.is_displayed():
                return True
        except Exception:
            continue
    return False


def _visible_widgets(driver):
    widgets = []
    try:
        widgets.extend(driver.find_elements(By.CSS_SELECTOR, "cap-widget"))
    except Exception:
        return []
    visible = []
    for widget in widgets:
        try:
            if widget.is_displayed():
                visible.append(widget)
        except Exception:
            continue
    return visible


def read_cap_failure(driver) -> str:
    """读取页面上的 Cap 失败提示。弹窗关闭本身不能当作验证成功。"""
    texts = []
    try:
        nodes = driver.find_elements(By.CSS_SELECTOR, _TOAST_CSS)
    except Exception:
        nodes = []
    for node in nodes:
        try:
            if hasattr(node, "is_displayed") and not node.is_displayed():
                continue
            text = (getattr(node, "text", None) or "").strip()
            if not text and hasattr(node, "get_attribute"):
                text = (node.get_attribute("innerText") or "").strip()
        except Exception:
            continue
        if text:
            texts.append(text)
    for text in texts:
        if any(marker in text for marker in _FAILURE_MARKERS):
            return text
    return ""


def _native_click(driver, element) -> None:
    ActionChains(driver).move_to_element(element).pause(0.15).click().perform()


def click_cap_trigger(driver, wait_seconds: float = 12) -> bool:
    """用真实鼠标事件点击 Cap 验证按钮；找不到按钮时返回 False。"""
    deadline = time.time() + wait_seconds
    last_state = None
    while time.time() < deadline:
        for widget in _visible_widgets(driver):
            try:
                trigger = driver.execute_script(_CAP_TRIGGER_JS, widget)
            except Exception as exc:
                last_state = f"error:{type(exc).__name__}"
                continue
            if trigger is None:
                last_state = "no-trigger"
                continue
            try:
                disabled = trigger.get_attribute("disabled")
            except Exception:
                disabled = None
            if disabled:
                last_state = "disabled"
                continue
            try:
                _native_click(driver, trigger)
            except Exception as exc:
                last_state = f"click-error:{type(exc).__name__}"
                continue
            logger.info("已点击雨云 Cap 验证按钮，等待浏览器完成验证")
            return True
        time.sleep(0.4)
    logger.debug("未点击到 Cap 验证按钮，最后状态=%s", last_state)
    return False


def wait_cap_finished(driver, wait_seconds: float = 45) -> bool:
    """等待 Cap 验证结束。弹窗关闭后仍要排除失败提示。"""
    deadline = time.time() + wait_seconds
    saw_widget = cap_dialog_visible(driver)
    saw_done = False
    while time.time() < deadline:
        failure = read_cap_failure(driver)
        if failure:
            logger.error("雨云 Cap 验证失败: %s", failure)
            return False
        visible = cap_dialog_visible(driver)
        if visible:
            saw_widget = True
            for widget in _visible_widgets(driver):
                try:
                    state = str(driver.execute_script(_CAP_STATE_JS, widget) or "").lower()
                except Exception:
                    state = ""
                if "done" in state or "完成验证" in state or "solved" in state:
                    saw_done = True
        elif saw_widget or saw_done:
            # 弹窗关闭后给失败 toast 一点出现时间。
            time.sleep(0.8)
            failure = read_cap_failure(driver)
            if failure:
                logger.error("雨云 Cap 验证失败: %s", failure)
                return False
            return True
        time.sleep(0.4)
    if read_cap_failure(driver):
        return False
    return saw_done and not cap_dialog_visible(driver)


def handle_cap_if_present(driver, *, wait_seconds: float = 12, solve_seconds: float = 45) -> bool:
    """若出现 Cap 弹窗则点击并等待完成；未出现时返回 True。"""
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if cap_dialog_visible(driver):
            click_cap_trigger(driver, wait_seconds=max(4, wait_seconds / 2))
            if wait_cap_finished(driver, wait_seconds=solve_seconds):
                logger.info("雨云 Cap 验证已完成")
                return True
            logger.error("雨云 Cap 验证超时或失败")
            return False
        time.sleep(0.3)
    return True
