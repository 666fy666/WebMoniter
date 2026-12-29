"""CookieCloud 客户端：拉取、解密并提取微博 Cookie。"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from typing import Any
from urllib.parse import quote, urljoin

import requests
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

logger = logging.getLogger(__name__)

_FETCH_TIMEOUT_SECONDS = 15
_DEFAULT_DOMAINS = ("weibo.com", "sina.com.cn")
_WEIBO_COOKIE_PRIORITY = (
    "SUB",
    "SUBP",
    "XSRF-TOKEN",
    "WBPSESS",
    "SCF",
    "SSOLoginState",
    "ALF",
    "login_sid_t",
)


class CookieCloudError(RuntimeError):
    """可安全输出的 CookieCloud 错误，不包含 Cookie、密码或完整 UUID。"""


def mask_uuid(uuid: str) -> str:
    """脱敏 UUID，仅保留首尾少量字符。"""
    text = str(uuid or "").strip()
    if len(text) <= 4:
        return "***"
    if len(text) <= 8:
        return f"{text[:2]}***"
    return f"{text[:4]}***{text[-2:]}"


def cookiecloud_ready(config: Any) -> bool:
    """CookieCloud 已启用且具备拉取所需的最小配置。"""
    return bool(
        getattr(config, "cookiecloud_enabled", False)
        and str(getattr(config, "cookiecloud_url", "") or "").strip()
        and str(getattr(config, "cookiecloud_uuid", "") or "").strip()
        and str(getattr(config, "cookiecloud_password", "") or "").strip()
    )


def derive_passphrase(uuid: str, password: str) -> str:
    """CookieCloud 密钥：md5(uuid-password) 的前 16 位十六进制字符串。"""
    return hashlib.md5(f"{uuid}-{password}".encode()).hexdigest()[:16]


def _evp_bytes_to_key(
    password: bytes,
    salt: bytes,
    key_len: int = 32,
    iv_len: int = 16,
) -> tuple[bytes, bytes]:
    """OpenSSL EVP_BytesToKey（MD5），与 CryptoJS AES.encrypt(passphrase) 一致。"""
    derived = b""
    previous = b""
    while len(derived) < key_len + iv_len:
        previous = hashlib.md5(previous + password + salt).digest()
        derived += previous
    return derived[:key_len], derived[key_len : key_len + iv_len]


def decrypt_cryptojs_aes(encrypted: str, passphrase: str) -> str:
    """解密 CryptoJS OpenSSL 格式密文（Salted__ + salt + AES-256-CBC）。"""
    try:
        raw = base64.b64decode(encrypted, validate=False)
    except Exception as exc:  # noqa: BLE001
        raise CookieCloudError("CookieCloud 密文不是有效的 Base64") from exc
    if len(raw) < 17 or raw[:8] != b"Salted__":
        raise CookieCloudError("CookieCloud 密文不是 CryptoJS Salted__ 格式")
    salt = raw[8:16]
    ciphertext = raw[16:]
    if not ciphertext or len(ciphertext) % AES.block_size != 0:
        raise CookieCloudError("CookieCloud 密文长度无效")
    key, iv = _evp_bytes_to_key(passphrase.encode("utf-8"), salt)
    try:
        padded = AES.new(key, AES.MODE_CBC, iv).decrypt(ciphertext)
        plain = unpad(padded, AES.block_size)
        return plain.decode("utf-8")
    except Exception as exc:  # noqa: BLE001
        raise CookieCloudError("CookieCloud 解密失败，请检查 UUID 与密码") from exc


def decrypt_aes128_cbc_fixed(encrypted: str, passphrase: str) -> str:
    """解密 CookieCloud 0.3+ 的 AES-128-CBC 固定 IV 格式。"""
    try:
        raw = base64.b64decode(encrypted, validate=False)
        key = passphrase.encode("utf-8")
        if len(key) != 16:
            raise CookieCloudError("CookieCloud AES-128 密钥长度无效")
        padded = AES.new(key, AES.MODE_CBC, b"\x00" * 16).decrypt(raw)
        return unpad(padded, AES.block_size).decode("utf-8")
    except CookieCloudError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise CookieCloudError("CookieCloud 固定 IV 解密失败，请检查 UUID 与密码") from exc


def decrypt_cookiecloud_payload(
    encrypted: str, uuid: str, password: str, crypto_type: str = ""
) -> dict[str, Any]:
    """按服务端声明或密文格式解密 CookieCloud payload。"""
    passphrase = derive_passphrase(uuid, password)
    preferred = str(crypto_type or "").strip().lower()
    errors: list[str] = []

    def _parse(plain: str) -> dict[str, Any]:
        try:
            payload = json.loads(plain)
        except json.JSONDecodeError as exc:
            raise CookieCloudError("CookieCloud 解密结果不是有效 JSON") from exc
        if not isinstance(payload, dict):
            raise CookieCloudError("CookieCloud 解密结果结构无效")
        return payload

    attempts: list[str]
    if preferred == "aes-128-cbc-fixed":
        attempts = ["aes-128-cbc-fixed", "legacy"]
    else:
        attempts = ["legacy", "aes-128-cbc-fixed"]

    raw = b""
    try:
        raw = base64.b64decode(encrypted, validate=False)
    except Exception:  # noqa: BLE001
        raw = b""
    if raw[:8] != b"Salted__" and preferred != "legacy":
        attempts = ["aes-128-cbc-fixed", "legacy"]

    for attempt in attempts:
        try:
            if attempt == "legacy":
                return _parse(decrypt_cryptojs_aes(encrypted, passphrase))
            return _parse(decrypt_aes128_cbc_fixed(encrypted, passphrase))
        except CookieCloudError as exc:
            errors.append(str(exc))
    raise CookieCloudError(errors[0] if errors else "CookieCloud 解密失败")


def _normalize_cookie_data(payload: Any) -> dict[str, list[dict[str, Any]]]:
    """兼容 {cookie_data: ...} 与旧版直接以域名为键的结构。"""
    if not isinstance(payload, dict):
        return {}
    cookie_data = payload.get("cookie_data", payload)
    if isinstance(cookie_data, str):
        try:
            cookie_data = json.loads(cookie_data)
        except json.JSONDecodeError:
            return {}
    if not isinstance(cookie_data, dict):
        return {}
    normalized: dict[str, list[dict[str, Any]]] = {}
    for domain, cookies in cookie_data.items():
        if isinstance(cookies, list):
            normalized[str(domain)] = [item for item in cookies if isinstance(item, dict)]
    return normalized


def _domain_matches(cookie_domain: str, allowed_domains: tuple[str, ...] | list[str]) -> bool:
    host = str(cookie_domain or "").strip().lower().lstrip(".")
    if not host:
        return False
    for allowed in allowed_domains:
        target = str(allowed or "").strip().lower().lstrip(".")
        if not target:
            continue
        if host == target or host.endswith(f".{target}"):
            return True
    return False


def _cookie_expired(cookie: dict[str, Any], now: float) -> bool:
    raw = cookie.get("expirationDate", cookie.get("expiration", cookie.get("expires")))
    if raw in (None, "", 0, "0"):
        return False
    try:
        expires = float(raw)
    except (TypeError, ValueError):
        return False
    if expires > 1e12:
        expires /= 1000.0
    return expires > 0 and expires <= now


def extract_domain_cookies(
    payload: Any,
    domains: tuple[str, ...] | list[str] | None = None,
    *,
    now: float | None = None,
) -> list[tuple[str, str]]:
    """从 CookieCloud payload 提取指定域名 Cookie，忽略过期项并按名称去重。"""
    allowed = tuple(domains or _DEFAULT_DOMAINS)
    cookie_data = _normalize_cookie_data(payload)
    current = time.time() if now is None else now
    selected: dict[str, tuple[str, float, int]] = {}
    sequence = 0
    for domain_key, cookies in cookie_data.items():
        for cookie in cookies:
            name = str(cookie.get("name") or "").strip()
            value = str(cookie.get("value") or "").strip()
            domain = str(cookie.get("domain") or domain_key or "").strip()
            if not name or not value:
                continue
            if not _domain_matches(domain, allowed) and not _domain_matches(domain_key, allowed):
                continue
            if _cookie_expired(cookie, current):
                continue
            expires_raw = cookie.get("expirationDate", cookie.get("expiration", 0)) or 0
            try:
                expires = float(expires_raw)
            except (TypeError, ValueError):
                expires = 0.0
            previous = selected.get(name)
            sequence += 1
            if (
                previous is None
                or expires > previous[1]
                or (expires == previous[1] and sequence >= previous[2])
            ):
                selected[name] = (value, expires, sequence)

    ordered: list[tuple[str, str]] = []
    seen: set[str] = set()
    for name in _WEIBO_COOKIE_PRIORITY:
        if name in selected:
            ordered.append((name, selected[name][0]))
            seen.add(name)
    for name, (value, _, _) in selected.items():
        if name not in seen:
            ordered.append((name, value))
    return ordered


def format_cookie_header(pairs: list[tuple[str, str]]) -> str:
    """格式化为标准 Cookie 请求头。"""
    return "; ".join(f"{name}={value}" for name, value in pairs if name and value)


def extract_weibo_cookie_string(
    payload: Any,
    domains: tuple[str, ...] | list[str] | None = None,
    *,
    now: float | None = None,
) -> str:
    """提取并格式化微博 Cookie 字符串。"""
    return format_cookie_header(extract_domain_cookies(payload, domains, now=now))


def _cookiecloud_get_url(base_url: str, uuid: str) -> str:
    root = str(base_url or "").strip().rstrip("/") + "/"
    return urljoin(root, f"get/{quote(str(uuid).strip(), safe='')}")


def fetch_cookiecloud_raw(
    url: str,
    uuid: str,
    *,
    timeout: float = _FETCH_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """GET {url}/get/{uuid}，返回服务端原始 JSON，不解密。"""
    request_url = _cookiecloud_get_url(url, uuid)
    session = requests.Session()
    try:
        response = session.get(request_url, timeout=timeout)
    except requests.Timeout as exc:
        raise CookieCloudError("CookieCloud 请求超时") from exc
    except requests.RequestException as exc:
        raise CookieCloudError(f"CookieCloud 请求失败（{type(exc).__name__}）") from exc
    finally:
        session.close()

    if response.status_code == 404:
        raise CookieCloudError("CookieCloud 未找到对应 UUID 的数据")
    if response.status_code != 200:
        raise CookieCloudError(f"CookieCloud 返回 HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise CookieCloudError("CookieCloud 返回了非 JSON 响应") from exc
    if not isinstance(payload, dict):
        raise CookieCloudError("CookieCloud 响应结构无效")
    return payload


def cookiecloud_remote_fingerprint(payload: dict[str, Any]) -> str:
    """根据远端 payload / update_time / 密文计算指纹，日志中只使用哈希。"""
    update_time = payload.get("update_time", payload.get("updated_at", payload.get("updated", "")))
    encrypted = payload.get("encrypted")
    if isinstance(encrypted, str) and encrypted.strip():
        material = f"{update_time}\n{encrypted.strip()}"
    else:
        cookie_data = payload.get("cookie_data", payload)
        material = f"{update_time}\n{json.dumps(cookie_data, sort_keys=True, ensure_ascii=False, default=str)}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def fetch_cookiecloud_remote_fingerprint(
    url: str,
    uuid: str,
    *,
    timeout: float = _FETCH_TIMEOUT_SECONDS,
) -> str:
    """拉取 CookieCloud 原始响应并计算远端指纹，无需密码。"""
    return cookiecloud_remote_fingerprint(fetch_cookiecloud_raw(url, uuid, timeout=timeout))


def fetch_cookiecloud_payload(
    url: str,
    uuid: str,
    password: str,
    *,
    timeout: float = _FETCH_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """GET {url}/get/{uuid}，解密 encrypted 或直接读取 cookie_data。"""
    return decode_cookiecloud_response(
        fetch_cookiecloud_raw(url, uuid, timeout=timeout), uuid, password
    )


def decode_cookiecloud_response(
    payload: dict[str, Any], uuid: str, password: str
) -> dict[str, Any]:
    encrypted = payload.get("encrypted")
    if isinstance(encrypted, str) and encrypted.strip():
        decrypted = decrypt_cookiecloud_payload(
            encrypted.strip(),
            uuid,
            password,
            str(payload.get("crypto_type") or ""),
        )
        logger.info("CookieCloud：已解密远端 Cookie 数据（uuid=%s）", mask_uuid(uuid))
        return decrypted

    if payload.get("cookie_data") is not None or any(
        isinstance(value, list) for value in payload.values()
    ):
        logger.info("CookieCloud：读取到未加密 Cookie 数据（uuid=%s）", mask_uuid(uuid))
        return payload
    raise CookieCloudError("CookieCloud 响应缺少 encrypted 或 cookie_data")


def fetch_weibo_cookie_from_cookiecloud(
    url: str,
    uuid: str,
    password: str,
    domains: tuple[str, ...] | list[str] | None = None,
    raw: dict | None = None,
) -> str:
    """拉取 CookieCloud 并返回微博 Cookie 字符串。"""
    payload = (
        fetch_cookiecloud_payload(url, uuid, password)
        if raw is None
        else decode_cookiecloud_response(raw, uuid, password)
    )
    cookie_string = extract_weibo_cookie_string(payload, domains)
    if not cookie_string:
        raise CookieCloudError("CookieCloud 中未找到可用的微博 Cookie")
    if "SUB=" not in cookie_string and not cookie_string.startswith("SUB="):
        names = {part.split("=", 1)[0].strip() for part in cookie_string.split(";") if "=" in part}
        if "SUB" not in names:
            raise CookieCloudError("CookieCloud 微博 Cookie 缺少登录标志 SUB")
    logger.info(
        "CookieCloud：已提取微博 Cookie（字段数 %d，uuid=%s）",
        cookie_string.count("="),
        mask_uuid(uuid),
    )
    return cookie_string
