"""Web 认证状态与凭据读写。"""

import json
import logging
import os
import secrets
import tempfile
import time
from pathlib import Path
from threading import RLock

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from src.core.paths import AUTH_FILE, WEB_SESSION_FILE

logger = logging.getLogger(__name__)
DEFAULT_USERNAME = "admin"
WEB_SESSION_MAX_AGE_SECONDS = 7 * 24 * 60 * 60
WEB_SESSION_RENEW_WITHIN_SECONDS = 24 * 60 * 60
_password_hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)

# 当前进程内的登录会话缓存；权威数据持久化在 data/web_sessions.json。
active_sessions: set[str] = set()
_session_lock = RLock()
_session_file_fingerprint: tuple | None = None
_session_file_payload: object = None


def _now_ts() -> int:
    return int(time.time())


def hash_password(password: str) -> str:
    """使用 Argon2id 哈希密码。"""
    return _password_hasher.hash(password)


def _initial_password() -> str:
    password = os.environ.get("WEBMONITER_ADMIN_PASSWORD")
    if password:
        return password
    # 只在首装生成，文件独占创建，不覆盖现有文件或向日志写入凭据。
    path = AUTH_FILE.with_name("initial_password.txt")
    path.parent.mkdir(parents=True, exist_ok=True)
    password = secrets.token_urlsafe(24)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise RuntimeError("已有初始密码文件，请检查 auth.json 或显式设置初始密码") from exc
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(password + "\n")
    logger.warning("首次启动，请读取 data/initial_password.txt 并登录改密")
    return password


def load_auth() -> dict:
    """加载有效凭据；首次生成独立密码或使用环境覆盖，损坏时拒绝启动。"""
    if AUTH_FILE.exists():
        try:
            with open(AUTH_FILE, encoding="utf-8") as f:
                credentials = json.load(f)
            if (
                not isinstance(credentials, dict)
                or not isinstance(credentials.get("username"), str)
                or not 1 <= len(credentials["username"]) <= 128
                or not isinstance(credentials.get("password_hash"), str)
                or not credentials["password_hash"].startswith("$argon2id$")
            ):
                raise ValueError("认证文件格式无效")
            return credentials
        except Exception as e:
            logger.error("加载认证文件失败: %s", e)
        raise RuntimeError("认证文件不可用，请从备份恢复")
    username = os.environ.get("WEBMONITER_ADMIN_USERNAME", DEFAULT_USERNAME)
    if not 1 <= len(username) <= 128:
        raise RuntimeError("管理员用户名须为 1–128 个字符")
    password = _initial_password()
    if len(password) > 1024:
        raise RuntimeError("管理员密码不能超过 1024 个字符")
    credentials = {
        "username": username,
        "password_hash": hash_password(password),
    }
    if not save_auth(credentials):
        raise RuntimeError("无法初始化管理员凭据")
    return credentials


def change_password(credentials: dict, session_id: str) -> bool:
    if not save_auth(credentials):
        return False
    replace_sessions_with(session_id)
    try:
        AUTH_FILE.with_name("initial_password.txt").unlink(missing_ok=True)
    except OSError:
        logger.warning("初始密码已失效，请手动清理初始密码文件")
    return True


def save_auth(auth_data: dict) -> bool:
    """保存认证信息到文件。"""
    temp_path: Path | None = None
    try:
        AUTH_FILE.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=AUTH_FILE.parent, delete=False
        ) as f:
            temp_path = Path(f.name)
            json.dump(auth_data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, AUTH_FILE)
        return True
    except Exception as e:
        logger.error("保存认证文件失败: %s", e)
        return False
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("清理认证临时文件失败: %s", type(exc).__name__)


def verify_password(password: str, password_hash: object) -> bool:
    """验证密码。"""
    if not isinstance(password_hash, str) or not password_hash.isascii():
        return False
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def _session_expires_at(now: int | None = None) -> int:
    return (now if now is not None else _now_ts()) + WEB_SESSION_MAX_AGE_SECONDS


def _normalize_session_records(raw_data: object, now: int) -> dict[str, dict[str, int]]:
    if not isinstance(raw_data, dict):
        return {}

    raw_sessions = raw_data.get("sessions", raw_data)
    if not isinstance(raw_sessions, dict):
        return {}

    records: dict[str, dict[str, int]] = {}
    for session_id, record in raw_sessions.items():
        if not isinstance(session_id, str) or not session_id:
            continue

        expires_at: int | None = None
        if isinstance(record, dict):
            raw_expires_at = record.get("expires_at")
        else:
            raw_expires_at = record

        try:
            expires_at = int(raw_expires_at)
        except (TypeError, ValueError):
            expires_at = None

        if expires_at is not None and expires_at > now:
            records[session_id] = {"expires_at": expires_at}
    return records


def _save_session_records_locked(records: dict[str, dict[str, int]]) -> None:
    global _session_file_fingerprint
    WEB_SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "max_age_seconds": WEB_SESSION_MAX_AGE_SECONDS,
        "sessions": records,
    }
    temp_file = WEB_SESSION_FILE.with_suffix(WEB_SESSION_FILE.suffix + ".tmp")
    temp_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp_file.replace(WEB_SESSION_FILE)
    _session_file_fingerprint = None


def _load_session_records_locked(*, persist_purge: bool = True) -> dict[str, dict[str, int]]:
    global _session_file_fingerprint, _session_file_payload
    now = _now_ts()
    try:
        file_stat = WEB_SESSION_FILE.stat()
    except FileNotFoundError:
        _session_file_fingerprint = None
        _session_file_payload = None
        active_sessions.clear()
        return {}
    except OSError as e:
        logger.error("读取 Web 登录会话状态失败: %s", e)
        active_sessions.clear()
        return {}

    try:
        fingerprint = (
            str(WEB_SESSION_FILE),
            file_stat.st_dev,
            file_stat.st_ino,
            file_stat.st_size,
            file_stat.st_mtime_ns,
            file_stat.st_ctime_ns,
        )
        if fingerprint != _session_file_fingerprint:
            _session_file_payload = json.loads(WEB_SESSION_FILE.read_text(encoding="utf-8"))
            _session_file_fingerprint = fingerprint
        raw_data = _session_file_payload
    except Exception as e:
        _session_file_fingerprint = None
        _session_file_payload = None
        logger.error("加载 Web 登录会话失败: %s", e)
        active_sessions.clear()
        return {}

    records = _normalize_session_records(raw_data, now)
    raw_sessions = raw_data.get("sessions", raw_data) if isinstance(raw_data, dict) else None
    raw_count = len(raw_sessions) if isinstance(raw_sessions, dict) else len(records)
    if persist_purge and raw_count != len(records):
        try:
            _save_session_records_locked(records)
        except Exception as e:
            logger.error("清理过期 Web 登录会话失败: %s", e)

    active_sessions.clear()
    active_sessions.update(records)
    return records


def register_session(session_id: str) -> int:
    """登记并持久化一个登录会话，返回过期时间戳。"""
    with _session_lock:
        records = _load_session_records_locked()
        expires_at = _session_expires_at()
        records[session_id] = {"expires_at": expires_at}
        _save_session_records_locked(records)
        active_sessions.add(session_id)
        return expires_at


def revoke_session(session_id: str | None) -> None:
    """撤销一个登录会话。"""
    if not session_id:
        return
    with _session_lock:
        records = _load_session_records_locked()
        records.pop(session_id, None)
        _save_session_records_locked(records)
        active_sessions.discard(session_id)


def replace_sessions_with(session_id: str) -> int:
    """清空其它会话，仅保留当前会话；用于修改密码后收敛旧登录态。"""
    with _session_lock:
        expires_at = _session_expires_at()
        records = {session_id: {"expires_at": expires_at}}
        _save_session_records_locked(records)
        active_sessions.clear()
        active_sessions.add(session_id)
        return expires_at


def check_login(session_id: str | None) -> bool:
    """检查用户是否已登录。"""
    if not session_id:
        return False

    with _session_lock:
        records = _load_session_records_locked()
        record = records.get(session_id)
        if not record:
            active_sessions.discard(session_id)
            return False

        now = _now_ts()
        remaining = record["expires_at"] - now
        if remaining <= 0:
            records.pop(session_id, None)
            _save_session_records_locked(records)
            active_sessions.discard(session_id)
            return False

        if remaining < WEB_SESSION_RENEW_WITHIN_SECONDS:
            record["expires_at"] = _session_expires_at(now)
            _save_session_records_locked(records)

        active_sessions.add(session_id)
        return True
