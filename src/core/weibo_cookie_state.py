"""微博 SUB Cookie 观察状态与 CookieCloud 按需恢复冷却。"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.core.paths import get_data_dir

logger = logging.getLogger(__name__)

_STATE_FILENAME = "weibo_cookie_state.json"
_LOCK = threading.RLock()


@dataclass(frozen=True)
class SubObservation:
    sub_hash: str
    rotated: bool
    unchanged_seconds: float
    first_seen: bool

    @property
    def unchanged_days(self) -> float:
        return self.unchanged_seconds / 86400.0


def hash_sub_cookie(cookie_string: str) -> str:
    """计算 SUB 的 SHA-256，日志与状态文件只保存哈希。"""
    sub_value = ""
    for part in str(cookie_string or "").replace("\r", "").replace("\n", "").split(";"):
        name, separator, value = part.strip().partition("=")
        if separator and name.strip() == "SUB":
            sub_value = value.strip()
            break
    if not sub_value:
        return ""
    return hashlib.sha256(sub_value.encode("utf-8")).hexdigest()


def _state_path() -> Path:
    return get_data_dir() / _STATE_FILENAME


def _read_state() -> dict[str, Any]:
    path = _state_path()
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("微博 Cookie 状态文件无法读取，将重新记录 SUB 观察结果")
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_state(state: dict[str, Any]) -> None:
    path = _state_path()
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(path)


def observe_sub_cookie(cookie_string: str, *, now: float | None = None) -> SubObservation:
    """记录当前 SUB 哈希；仅在哈希变化时更新轮换时间。"""
    current = time.time() if now is None else now
    sub_hash = hash_sub_cookie(cookie_string)
    with _LOCK:
        state = _read_state()
        previous_hash = str(state.get("sub_hash") or "")
        last_changed = float(state.get("sub_last_changed_at") or 0)
        first_seen = not previous_hash
        rotated = bool(sub_hash) and bool(previous_hash) and sub_hash != previous_hash
        if not sub_hash:
            unchanged = 0.0 if not last_changed else max(0.0, current - last_changed)
            return SubObservation(previous_hash, False, unchanged, first_seen)
        if first_seen or rotated or last_changed <= 0:
            last_changed = current
        state["sub_hash"] = sub_hash
        state["sub_last_changed_at"] = last_changed
        state["sub_last_seen_at"] = current
        _write_state(state)
        unchanged = 0.0 if rotated or first_seen else max(0.0, current - last_changed)
        return SubObservation(sub_hash, rotated, unchanged, first_seen)


def sub_unchanged_for_days(days: int, *, now: float | None = None) -> bool:
    """当前 SUB 是否已连续未变化达到指定天数。"""
    current = time.time() if now is None else now
    with _LOCK:
        state = _read_state()
        last_changed = float(state.get("sub_last_changed_at") or 0)
        sub_hash = str(state.get("sub_hash") or "")
    if not sub_hash or last_changed <= 0:
        return False
    return (current - last_changed) >= max(1, int(days)) * 86400


def recovery_cooldown_remaining(cooldown_seconds: int, *, now: float | None = None) -> float:
    """距离允许再次按需恢复还剩多少秒。"""
    current = time.time() if now is None else now
    with _LOCK:
        last_attempt = float(_read_state().get("last_recovery_attempt_at") or 0)
    if last_attempt <= 0:
        return 0.0
    remaining = max(1, int(cooldown_seconds)) - (current - last_attempt)
    return remaining if remaining > 0 else 0.0


def mark_recovery_attempt(*, now: float | None = None) -> None:
    """记录一次按需恢复尝试，用于冷却限流。"""
    current = time.time() if now is None else now
    with _LOCK:
        state = _read_state()
        state["last_recovery_attempt_at"] = current
        _write_state(state)


def last_recovery_fingerprint() -> str:
    """读取上次按需恢复时记录的 CookieCloud 远端指纹。"""
    with _LOCK:
        return str(_read_state().get("last_recovery_remote_fingerprint") or "")


def mark_recovery_fingerprint(fingerprint: str) -> None:
    """记录本次看到的 CookieCloud 远端指纹，供冷却期内比对是否变化。"""
    value = str(fingerprint or "").strip()
    with _LOCK:
        state = _read_state()
        state["last_recovery_remote_fingerprint"] = value
        _write_state(state)
