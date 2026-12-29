"""微博列表的有界头像路径缓存，单条查询仍检查磁盘。"""

import os
import re
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.parse import quote

_LIMIT = 2048
_enabled = os.getenv("WEBMONITER_AVATAR_CACHE", "1") != "0"
_lock = Lock()
_cache: OrderedDict[Path, tuple[float, str]] = OrderedDict()
_revision = 0
_hits = _misses = 0


def user_directory(username: object) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", str(username or "")).strip(" .") or "unknown_user"


def invalidate_avatar(directory: Path) -> None:
    global _revision
    with _lock:
        _revision += 1
        _cache.pop(directory, None)


def cache_stats() -> dict:
    with _lock:
        return {"hits": _hits, "misses": _misses, "entries": len(_cache)}


def _lookup(root: Path, directory: str) -> str:
    root = root.resolve()
    folder = (root / directory).resolve()
    if not folder.is_relative_to(root) or not folder.is_dir():
        return ""
    for name in ("profile_image.jpg", "avatar_large.jpg", "avatar_hd.jpg"):
        candidate = (folder / name).resolve()
        if candidate.is_relative_to(root) and candidate.is_file() and candidate.stat().st_size:
            return f"/weibo_img/{quote(directory, safe='')}/{name}"
    return ""


def avatar_url(root: Path, username: object, *, cached: bool = False) -> str:
    global _hits, _misses
    if str(username).strip() in {".", ".."}:
        return ""
    directory = user_directory(username)
    key = root / directory
    use_cache = cached and _enabled and len(directory) <= 255
    if use_cache:
        with _lock:
            entry = _cache.get(key)
            if entry and entry[0] > monotonic():
                _cache.move_to_end(key)
                _hits += 1
                return entry[1]
            revision = _revision
            _misses += 1
    try:
        url = _lookup(root, directory)
    except (OSError, RuntimeError, ValueError):
        return ""
    if use_cache:
        with _lock:
            # 查询期间有头像落盘时，不把旧结果写回缓存。
            if revision == _revision:
                _cache[key] = (monotonic() + (300 if url else 30), url)
                _cache.move_to_end(key)
                if len(_cache) > _LIMIT:
                    _cache.popitem(last=False)
    return url
