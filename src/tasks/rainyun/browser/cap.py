"""雨云 Cap 人机验证处理。

官方页面使用 <cap-widget> 自定义元素，触发按钮位于 open shadow DOM。
点击触发后由浏览器完成 PoW，不伪造 token。
"""

from __future__ import annotations

import logging
import time

from selenium.webdriver.common.by import By

logger = logging.getLogger(__name__)

_CAP_CLICK_JS = """
const host = arguments[0];
const root = host.shadowRoot;
if (!root) return 'no-shadow-root';
const trigger = root.querySelector('.captcha-trigger, [role="button"]');
if (!trigger) return 'no-trigger';
if (trigger.hasAttribute('disabled')) return 'disabled';
trigger.click();
return 'clicked';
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


def click_cap_trigger(driver, wait_seconds: float = 12) -> bool:
    """点击 Cap 验证按钮；找不到按钮时返回 False，兼容旧的自动模式。"""
    deadline = time.time() + wait_seconds
    last_state = None
    while time.time() < deadline:
        for widget in _visible_widgets(driver):
            try:
                last_state = driver.execute_script(_CAP_CLICK_JS, widget)
            except Exception as exc:
                last_state = f"error:{type(exc).__name__}"
            if last_state == "clicked":
                logger.info("已点击雨云 Cap 验证按钮，等待浏览器完成验证")
                return True
        time.sleep(0.4)
    logger.debug("未点击到 Cap 验证按钮，最后状态=%s", last_state)
    return False


def wait_cap_finished(driver, wait_seconds: float = 45) -> bool:
    """等待 Cap 弹窗结束。验证成功后官方会关闭对话框。"""
    deadline = time.time() + wait_seconds
    saw_widget = cap_dialog_visible(driver)
    while time.time() < deadline:
        visible = cap_dialog_visible(driver)
        if saw_widget and not visible:
            return True
        if visible:
            saw_widget = True
            for widget in _visible_widgets(driver):
                try:
                    state = str(driver.execute_script(_CAP_STATE_JS, widget) or "").lower()
                except Exception:
                    state = ""
                if "done" in state or "完成验证" in state or "solved" in state:
                    time.sleep(0.8)
                    return True
        time.sleep(0.4)
    return not cap_dialog_visible(driver)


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
