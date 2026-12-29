"""从 CookieCloud 同步微博 Cookie，并在登录失效时按需恢复。"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import requests

from src.core.cookiecloud import (
    CookieCloudError,
    cookiecloud_ready,
    fetch_cookiecloud_remote_fingerprint,
    fetch_weibo_cookie_from_cookiecloud,
)
from src.core.paths import CONFIG_YAML_FILE
from src.core.weibo_cookie_state import (
    SubObservation,
    last_recovery_fingerprint,
    mark_recovery_attempt,
    mark_recovery_fingerprint,
    observe_sub_cookie,
    recovery_cooldown_remaining,
    sub_unchanged_for_days,
)
from src.core.weibo_http import WEIBO_DESKTOP_USER_AGENT, WEIBO_SPA_CONFIG_URL
from src.settings.config import AppConfig, get_config
from src.settings.config_writer import (
    ConfigUpdateResult,
    ConfigValueUpdate,
    ConfigWriteError,
    apply_config_updates,
)

logger = logging.getLogger(__name__)

_RECOVERY_LOCK = asyncio.Lock()
_WEIBO_HOME_URL = "https://weibo.com/"
_HYDRATE_TIMEOUT_SECONDS = 15
_HYDRATE_URLS = (WEIBO_SPA_CONFIG_URL, _WEIBO_HOME_URL)
_HYDRATE_COOKIE_DOMAINS = ("weibo.com", "weibo.cn", "sina.com.cn", "sina.com")


@dataclass(frozen=True)
class CookieCloudSyncResult:
    success: bool
    cookie_string: str = ""
    error: str = ""
    wrote_file: bool = False
    changed_fields: tuple[str, ...] = ()
    observation: SubObservation | None = None
    skipped_cooldown: bool = False


def cookie_value(cookie_string: str, target_name: str) -> str:
    for part in str(cookie_string or "").split(";"):
        name, separator, value = part.strip().partition("=")
        if separator and name.strip() == target_name:
            return value.strip()
    return ""


def cookie_names(cookie_string: str) -> set[str]:
    names: set[str] = set()
    for part in str(cookie_string or "").split(";"):
        name, separator, value = part.strip().partition("=")
        if separator and name.strip() and value.strip():
            names.add(name.strip())
    return names


def merge_cookie_pairs(cookie_string: str, extra_pairs: list[tuple[str, str]]) -> str:
    """保留原 Cookie 字段与顺序，合并后续响应返回的新值。"""
    extra_values: dict[str, str] = {}
    extra_order: list[str] = []
    for name, value in extra_pairs:
        normalized_name = str(name or "").strip()
        normalized_value = str(value or "").strip()
        if not normalized_name or not normalized_value:
            continue
        if normalized_name not in extra_values:
            extra_order.append(normalized_name)
        extra_values[normalized_name] = normalized_value

    merged: list[tuple[str, str]] = []
    original_names: set[str] = set()
    for part in str(cookie_string or "").replace("\r", "").replace("\n", "").split(";"):
        name, separator, value = part.strip().partition("=")
        cookie_name = name.strip()
        cookie_value_text = value.strip()
        if not separator or not cookie_name or not cookie_value_text:
            continue
        merged.append((cookie_name, extra_values.get(cookie_name, cookie_value_text)))
        original_names.add(cookie_name)

    for name in extra_order:
        if name not in original_names:
            merged.append((name, extra_values[name]))
            original_names.add(name)

    return "; ".join(f"{name}={value}" for name, value in merged)


def _cookie_domain_allowed(domain: str) -> bool:
    host = str(domain or "").strip().lower().lstrip(".")
    if not host:
        return True
    return any(
        host == allowed or host.endswith(f".{allowed}") for allowed in _HYDRATE_COOKIE_DOMAINS
    )


def _cookie_pairs_from_jar(cookie_jar: Any) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for cookie in cookie_jar or []:
        name = str(getattr(cookie, "name", "") or "").strip()
        value = str(getattr(cookie, "value", "") or "").strip()
        domain = str(getattr(cookie, "domain", "") or "")
        if not name or not value or name in seen or not _cookie_domain_allowed(domain):
            continue
        pairs.append((name, value))
        seen.add(name)
    return pairs


def _fetch_weibo_set_cookies(cookie_string: str, url: str) -> list[tuple[str, str]]:
    """携带已拉取 Cookie 请求微博，收集响应 Set-Cookie；失败时返回空列表。"""
    accept = (
        "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
        if url.rstrip("/") == _WEIBO_HOME_URL.rstrip("/")
        else "application/json, text/plain, */*"
    )
    headers = {
        "User-Agent": WEIBO_DESKTOP_USER_AGENT,
        "Accept": accept,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Referer": _WEIBO_HOME_URL,
        "Cookie": cookie_string,
    }
    session = requests.Session()
    session.trust_env = False
    try:
        response = session.get(
            url,
            headers=headers,
            timeout=_HYDRATE_TIMEOUT_SECONDS,
            allow_redirects=True,
        )
        pairs = _cookie_pairs_from_jar(session.cookies)
        if pairs:
            return pairs
        return _cookie_pairs_from_jar(response.cookies)
    except requests.Timeout:
        logger.warning("CookieCloud：补齐微博 Cookie 超时")
        return []
    except requests.RequestException as exc:
        logger.warning("CookieCloud：补齐微博 Cookie 请求失败（%s）", type(exc).__name__)
        return []
    finally:
        session.close()


def hydrate_missing_weibo_cookies(cookie_string: str) -> str:
    """CookieCloud 含 SUB 但缺少 XSRF-TOKEN 时，合并微博接口返回的 Set-Cookie。"""
    names = cookie_names(cookie_string)
    if "SUB" not in names or "XSRF-TOKEN" in names:
        return cookie_string

    merged = cookie_string
    for url in _HYDRATE_URLS:
        if "XSRF-TOKEN" in cookie_names(merged):
            break
        extra_pairs = _fetch_weibo_set_cookies(merged, url)
        if not extra_pairs:
            continue
        merged = merge_cookie_pairs(merged, extra_pairs)
        logger.info(
            "CookieCloud：已从微博响应合并辅助 Cookie（字段：%s）",
            "、".join(name for name, _ in extra_pairs),
        )

    if "XSRF-TOKEN" in cookie_names(merged):
        logger.info("CookieCloud：已通过微博接口补齐 XSRF-TOKEN")
    else:
        logger.warning("CookieCloud：微博响应仍未返回 XSRF-TOKEN")
    return merged


def _warning_days(config: AppConfig) -> int:
    try:
        return max(1, int(getattr(config, "cookiecloud_sub_unchanged_warning_days", 6) or 6))
    except (TypeError, ValueError):
        return 6


def _cooldown_seconds(config: AppConfig) -> int:
    try:
        return max(60, int(getattr(config, "cookiecloud_recovery_cooldown_seconds", 1800) or 1800))
    except (TypeError, ValueError):
        return 1800


def _domains(config: AppConfig) -> list[str]:
    raw = getattr(config, "cookiecloud_domains", None) or ["weibo.com", "sina.com.cn"]
    return [str(item).strip() for item in raw if str(item).strip()]


def _chaohua_cookie_values(config: AppConfig) -> list[str]:
    cookies = [
        str(item).strip() for item in (config.weibo_chaohua_cookies or []) if str(item).strip()
    ]
    if cookies:
        return cookies
    single = str(config.weibo_chaohua_cookie or "").strip()
    return [single] if single else []


def _chaohua_configured(config: AppConfig) -> bool:
    return bool(_chaohua_cookie_values(config) or config.weibo_chaohua_enable)


def _build_cookie_updates(config: AppConfig, cookie_string: str) -> list[ConfigValueUpdate]:
    updates: list[ConfigValueUpdate] = []
    if str(config.weibo_cookie or "").strip() or config.weibo_enable:
        updates.append(
            ConfigValueUpdate(
                path=("weibo", "cookie"),
                expected=config.weibo_cookie,
                value=cookie_string,
            )
        )
    has_xsrf = "XSRF-TOKEN" in cookie_names(cookie_string)
    if not has_xsrf:
        return updates

    previous_sub = cookie_value(config.weibo_cookie, "SUB")
    pulled_sub = cookie_value(cookie_string, "SUB")
    if config.weibo_chaohua_cookies:
        proposed: list[str] = []
        changed = False
        cookies = list(config.weibo_chaohua_cookies)
        for item in cookies:
            current = str(item or "").strip()
            item_sub = cookie_value(current, "SUB")
            should_replace = (
                len([value for value in cookies if str(value or "").strip()]) == 1
                or (previous_sub and item_sub == previous_sub)
                or (pulled_sub and item_sub == pulled_sub)
                or not current
            )
            if should_replace:
                proposed.append(cookie_string)
                changed = changed or current != cookie_string
            else:
                proposed.append(item)
        if changed:
            updates.append(
                ConfigValueUpdate(
                    path=("weibo_chaohua", "cookies"),
                    expected=list(config.weibo_chaohua_cookies),
                    value=proposed,
                )
            )
    elif str(config.weibo_chaohua_cookie or "").strip() or config.weibo_chaohua_enable:
        updates.append(
            ConfigValueUpdate(
                path=("weibo_chaohua", "cookie"),
                expected=config.weibo_chaohua_cookie,
                value=cookie_string,
            )
        )
    return updates


async def _validate_pulled_cookie(config: AppConfig, cookie_string: str) -> str | None:
    from src.tasks.weibo_cookie_refresh import (
        CookieValidationRequirements,
        _first_validation_uid,
        _validate_cookie_sync,
    )

    has_xsrf = "XSRF-TOKEN" in cookie_names(cookie_string)
    # 微博登录校验与超话校验解耦：缺少 XSRF-TOKEN 时只验证登录态，不阻断 weibo.cookie 写回。
    requirements = CookieValidationRequirements(
        validate_weibo=True,
        validate_chaohua=_chaohua_configured(config) and has_xsrf,
    )
    return await asyncio.to_thread(
        _validate_cookie_sync,
        cookie_string,
        requirements,
        _first_validation_uid(config),
    )


async def pull_and_apply_cookiecloud(config: AppConfig | None = None) -> CookieCloudSyncResult:
    """拉取 CookieCloud 微博 Cookie，校验通过后写回 config.yml。"""
    current = config or get_config(reload=False)
    if not cookiecloud_ready(current):
        return CookieCloudSyncResult(False, error="CookieCloud 未启用或配置不完整")

    try:
        cookie_string = await asyncio.to_thread(
            fetch_weibo_cookie_from_cookiecloud,
            current.cookiecloud_url,
            current.cookiecloud_uuid,
            current.cookiecloud_password,
            _domains(current),
        )
    except CookieCloudError as exc:
        logger.error("CookieCloud：拉取失败：%s", exc)
        return CookieCloudSyncResult(False, error=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.error("CookieCloud：拉取异常（%s）", type(exc).__name__)
        return CookieCloudSyncResult(False, error=f"CookieCloud 拉取异常（{type(exc).__name__}）")

    if "SUB" in cookie_names(cookie_string) and "XSRF-TOKEN" not in cookie_names(cookie_string):
        logger.info("CookieCloud：候选 Cookie 缺少 XSRF-TOKEN，尝试通过微博接口补齐")
        cookie_string = await asyncio.to_thread(hydrate_missing_weibo_cookies, cookie_string)

    validation_error = await _validate_pulled_cookie(current, cookie_string)
    if validation_error:
        logger.error("CookieCloud：候选 Cookie 未通过微博接口校验：%s", validation_error)
        return CookieCloudSyncResult(False, cookie_string="", error=validation_error)

    if _chaohua_configured(current) and "XSRF-TOKEN" not in cookie_names(cookie_string):
        logger.warning(
            "CookieCloud：候选 Cookie 仍缺少 XSRF-TOKEN，已允许更新 weibo.cookie，"
            "跳过微博超话 Cookie 写回"
        )

    observation = observe_sub_cookie(cookie_string)
    updates = [
        update
        for update in _build_cookie_updates(current, cookie_string)
        if update.expected != update.value
    ]
    write_result = ConfigUpdateResult((), (), (), False)
    if updates:
        try:
            write_result = await apply_config_updates(CONFIG_YAML_FILE, updates)
        except ConfigWriteError:
            message = "配置校验或写入失败，请检查 config.yml 权限与格式"
            logger.error("CookieCloud：%s", message)
            return CookieCloudSyncResult(False, cookie_string=cookie_string, error=message)
        except Exception as exc:  # noqa: BLE001
            message = f"配置写回异常（{type(exc).__name__}）"
            logger.error("CookieCloud：%s", message)
            return CookieCloudSyncResult(False, cookie_string=cookie_string, error=message)
        if write_result.conflict_paths:
            logger.warning(
                "CookieCloud：检测到配置并发修改，已跳过字段：%s",
                ", ".join(write_result.conflict_paths),
            )
            return CookieCloudSyncResult(
                False,
                cookie_string=cookie_string,
                error="配置已被并发修改，冲突字段未覆盖",
                observation=observation,
            )

    get_config(reload=False)
    logger.info(
        "CookieCloud：微博 Cookie 已同步（SUB %s，写回字段 %d）",
        "已轮换" if observation.rotated else "未变化",
        len(write_result.changed_paths),
    )
    return CookieCloudSyncResult(
        True,
        cookie_string=cookie_string,
        wrote_file=write_result.wrote_file,
        changed_fields=tuple(write_result.changed_paths),
        observation=observation,
    )


def sub_stale_warning_needed(config: AppConfig, observation: SubObservation | None = None) -> bool:
    """SUB 是否已连续未变化达到告警天数。"""
    days = _warning_days(config)
    if observation is not None and not observation.first_seen:
        return (not observation.rotated) and observation.unchanged_days >= days
    return sub_unchanged_for_days(days)


async def _current_remote_fingerprint(config: AppConfig) -> str:
    """读取 CookieCloud 远端指纹；失败时返回空字符串，不抛出敏感信息。"""
    try:
        return await asyncio.to_thread(
            fetch_cookiecloud_remote_fingerprint,
            config.cookiecloud_url,
            config.cookiecloud_uuid,
        )
    except CookieCloudError as exc:
        logger.info("CookieCloud：读取远端指纹失败：%s", exc)
        return ""
    except Exception as exc:  # noqa: BLE001
        logger.info("CookieCloud：读取远端指纹异常（%s）", type(exc).__name__)
        return ""


async def try_recover_weibo_cookie_from_cookiecloud(
    config: AppConfig | None = None,
    *,
    reason: str = "登录失效",
) -> CookieCloudSyncResult:
    """监控或签到发现 Cookie 失效时按需拉取；带冷却，失败时返回原因。

    冷却期内若远端 payload / update_time / 内容指纹已变化，则立即绕过冷却拉取。
    """
    current = config or get_config(reload=False)
    if not cookiecloud_ready(current):
        return CookieCloudSyncResult(False, error="CookieCloud 未启用或配置不完整")

    async with _RECOVERY_LOCK:
        remaining = recovery_cooldown_remaining(_cooldown_seconds(current))
        remote_fingerprint = await _current_remote_fingerprint(current)
        if remaining > 0:
            previous_fingerprint = last_recovery_fingerprint()
            remote_changed = bool(remote_fingerprint and remote_fingerprint != previous_fingerprint)
            if not remote_changed:
                logger.info(
                    "CookieCloud：按需恢复处于冷却中（剩余 %.0f 秒），跳过本次拉取",
                    remaining,
                )
                return CookieCloudSyncResult(
                    False,
                    error="CookieCloud 按需恢复冷却中",
                    skipped_cooldown=True,
                )
            logger.info("CookieCloud：远端数据已变化，跳过冷却并立即拉取最新 Cookie")
        mark_recovery_attempt()
        if remote_fingerprint:
            mark_recovery_fingerprint(remote_fingerprint)
        logger.info("CookieCloud：检测到微博%s，开始按需拉取最新 Cookie", reason)
        result = await pull_and_apply_cookiecloud(get_config(reload=False))
        latest_fingerprint = await _current_remote_fingerprint(get_config(reload=False))
        if latest_fingerprint:
            mark_recovery_fingerprint(latest_fingerprint)
        return result
