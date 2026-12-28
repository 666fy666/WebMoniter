"""从 CookieCloud 同步微博 Cookie，并在登录失效时按需恢复。"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from src.core.cookiecloud import (
    CookieCloudError,
    cookiecloud_ready,
    fetch_weibo_cookie_from_cookiecloud,
)
from src.core.paths import CONFIG_YAML_FILE
from src.core.weibo_cookie_state import (
    SubObservation,
    mark_recovery_attempt,
    observe_sub_cookie,
    recovery_cooldown_remaining,
    sub_unchanged_for_days,
)
from src.settings.config import AppConfig, get_config
from src.settings.config_writer import (
    ConfigUpdateResult,
    ConfigValueUpdate,
    ConfigWriteError,
    apply_config_updates,
)

logger = logging.getLogger(__name__)

_RECOVERY_LOCK = asyncio.Lock()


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

    requirements = CookieValidationRequirements(
        validate_weibo=bool(str(config.weibo_cookie or "").strip() or config.weibo_enable),
        validate_chaohua=bool(_chaohua_cookie_values(config) or config.weibo_chaohua_enable),
    )
    if not requirements.validate_weibo and not requirements.validate_chaohua:
        requirements = CookieValidationRequirements(validate_weibo=True)
    return await asyncio.to_thread(
        _validate_cookie_sync,
        cookie_string,
        requirements,
        _first_validation_uid(config),
    )


async def pull_and_apply_cookiecloud(config: AppConfig | None = None) -> CookieCloudSyncResult:
    """拉取 CookieCloud 微博 Cookie，校验通过后写回 config.yml。"""
    current = config or get_config(reload=True)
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

    validation_error = await _validate_pulled_cookie(current, cookie_string)
    if validation_error:
        logger.error("CookieCloud：候选 Cookie 未通过微博接口校验：%s", validation_error)
        return CookieCloudSyncResult(False, cookie_string="", error=validation_error)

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

    get_config(reload=True)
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


async def try_recover_weibo_cookie_from_cookiecloud(
    config: AppConfig | None = None,
    *,
    reason: str = "登录失效",
) -> CookieCloudSyncResult:
    """监控或签到发现 Cookie 失效时按需拉取；带冷却，失败时返回原因。"""
    current = config or get_config(reload=True)
    if not cookiecloud_ready(current):
        return CookieCloudSyncResult(False, error="CookieCloud 未启用或配置不完整")

    async with _RECOVERY_LOCK:
        remaining = recovery_cooldown_remaining(_cooldown_seconds(current))
        if remaining > 0:
            logger.info(
                "CookieCloud：按需恢复处于冷却中（剩余 %.0f 秒），跳过本次拉取",
                remaining,
            )
            return CookieCloudSyncResult(
                False,
                error="CookieCloud 按需恢复冷却中",
                skipped_cooldown=True,
            )
        mark_recovery_attempt()
        logger.info("CookieCloud：检测到微博%s，开始按需拉取最新 Cookie", reason)
        return await pull_and_apply_cookiecloud(get_config(reload=True))
