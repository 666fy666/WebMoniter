#!/usr/bin/env python3
"""Local-only receiver for the XHS / Weibo cookie Chrome extension.

- Binds 127.0.0.1 only.
- Requires X-Sync-Token header for /sync and /status.
- Validates each site separately with a read-only probe before atomically
  replacing only that site's cookie in config.yml.
- Never writes cookie values to logs, status file, or responses.
"""
from __future__ import annotations

import datetime
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.yml"
LOG_DIR = ROOT / "logs"
DATA_DIR = ROOT / "data"
TOKEN_PATH = DATA_DIR / "xhs_cookie_sync.token"
STATUS_PATH = DATA_DIR / "xhs_cookie_sync_status.json"
LOG_PATH = LOG_DIR / "xhs_cookie_receiver.log"
HOST = "127.0.0.1"
PORT = int(os.environ.get("XHS_COOKIE_RECEIVER_PORT", "8766"))
PROBE_URL = "https://www.xiaohongshu.com/user/profile/64d9d216000000000100646b"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
WEIBO_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36"
)
WEIBO_SPA_CONFIG_URL = "https://weibo.com/ajax/getSpaConfig"
WEIBO_MONITOR_URL = "https://www.weibo.com/ajax/statuses/mymblog"
SITES = {
    "xhs": {"label": "小红书", "section": "xhs"},
    "weibo": {"label": "微博", "section": "weibo"},
}
TZ = datetime.timezone(datetime.timedelta(hours=8))
MAX_BODY = 32768
SYNC_LOCK = threading.Lock()

LOG_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger("xhs_cookie_receiver")
logger.setLevel(logging.INFO)
fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
fh = logging.FileHandler(LOG_PATH, encoding="utf-8")
fh.setFormatter(fmt)
sh = logging.StreamHandler()
sh.setFormatter(fmt)
logger.handlers = [fh, sh]


def now_iso() -> str:
    return datetime.datetime.now(TZ).isoformat(timespec="seconds")


def load_or_create_token() -> str:
    env_token = os.environ.get("XHS_COOKIE_SYNC_TOKEN", "").strip()
    if env_token:
        return env_token
    try:
        token = TOKEN_PATH.read_text(encoding="utf-8").strip()
        if token:
            return token
    except FileNotFoundError:
        pass
    token = secrets.token_urlsafe(32)
    TOKEN_PATH.write_text(token + "\n", encoding="utf-8")
    try:
        os.chmod(TOKEN_PATH, 0o600)
    except OSError:
        pass
    return token


TOKEN = load_or_create_token()


def _default_site_status(site: str) -> dict:
    return {
        "site": site,
        "ok": False,
        "at": None,
        "message": "暂无同步记录",
        "source": "",
        "changed": False,
        "candidate_len": 0,
        "last_success_at": None,
    }


def read_status_all() -> dict:
    """Return statuses for all sites; migrates old flat XHS status safely."""
    raw = {}
    try:
        data = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            raw = data
    except Exception:
        raw = {}
    if isinstance(raw.get("sites"), dict):
        loaded = raw["sites"]
    elif any(k in raw for k in ("ok", "at", "message", "last_success_at")):
        loaded = {"xhs": raw}
    else:
        loaded = {}
    result = {}
    for site in SITES:
        entry = _default_site_status(site)
        old = loaded.get(site)
        if isinstance(old, dict):
            for key in ("ok", "at", "message", "source", "changed", "candidate_len", "last_success_at"):
                if key in old:
                    entry[key] = old[key]
        entry["site"] = site
        result[site] = entry
    return result


def write_status(site: str, ok: bool, message: str, source: str, changed: bool,
                 candidate_len: int) -> dict:
    sites = read_status_all()
    prev = sites.get(site) or _default_site_status(site)
    entry = {
        "site": site,
        "ok": bool(ok),
        "at": now_iso(),
        "message": str(message)[:200],
        "source": str(source)[:32],
        "changed": bool(changed),
        "candidate_len": int(candidate_len),
        "last_success_at": prev.get("last_success_at"),
    }
    if ok:
        entry["last_success_at"] = entry["at"]
    sites[site] = entry
    payload = {"version": 2, "sites": sites}
    tmp = STATUS_PATH.with_name(STATUS_PATH.name + ".tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, STATUS_PATH)
    except Exception as exc:
        logger.error("写入状态失败: %s", type(exc).__name__)
    return entry


def _extract_initial_state(html: str) -> str:
    prefix = "window.__INITIAL_STATE__="
    idx = html.find(prefix)
    if idx < 0:
        return ""
    start = idx + len(prefix)
    depth = 0
    in_string = False
    escape = False
    for i, c in enumerate(html[start:], start):
        if escape:
            escape = False
            continue
        if c == "\\" and in_string:
            escape = True
            continue
        if c == '"' and not escape:
            in_string = not in_string
            continue
        if in_string:
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return html[start:i + 1]
    return ""


def probe_xhs_cookie(candidate: str) -> tuple[bool, str]:
    """Read-only probe against ONER profile. Never returns/logs cookie."""
    if not candidate or len(candidate) > 16384 or "\r" in candidate or "\n" in candidate:
        return False, "候选 Cookie 格式无效"
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": "https://www.xiaohongshu.com/",
        "Cookie": candidate,
    }
    try:
        req = urllib.request.Request(PROBE_URL, headers=headers)
        with urllib.request.urlopen(req, timeout=15) as resp:
            status = getattr(resp, "status", 200)
            final_url = resp.geturl()
            html = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return False, f"探测请求失败（HTTP {exc.code}）"
    except Exception as exc:
        logger.warning("Cookie 探测请求异常: %s", type(exc).__name__)
        return False, "探测请求异常"
    if status != 200:
        return False, f"探测请求失败（HTTP {status}）"
    if "/login" in final_url or "redirectPath=" in final_url:
        return False, "探测被重定向到登录页"
    raw = _extract_initial_state(html)
    if not raw:
        return False, "探测页面缺少初始数据"
    raw = raw.replace("undefined", "null")
    raw = re.sub(r"new Set\(\[(.*?)\]\)", r"[\1]", raw, flags=re.S)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return False, "探测页面数据解析失败"
    user = data.get("user") or {}
    if not isinstance(user, dict) or user.get("loggedIn") is False:
        return False, "候选 Cookie 未登录"
    basic = ((user.get("userPageData") or {}).get("basicInfo") or {})
    nickname = str(basic.get("nickname") or "").strip()
    notes = user.get("notes")
    if isinstance(notes, list):
        notes_list = notes[0] if notes else []
    elif isinstance(notes, dict):
        first = next(iter(notes.keys()), None)
        notes_list = notes.get(first, []) if first else []
    else:
        notes_list = []
    if not nickname or not isinstance(notes_list, list) or not notes_list:
        return False, "候选 Cookie 未获取到登录态笔记"
    return True, f"探测通过（{nickname}，{len(notes_list)} 条笔记）"


def _cookie_names(cookie: str) -> set[str]:
    names = set()
    for part in str(cookie or "").split(";"):
        name, sep, value = part.strip().partition("=")
        if sep and name and value:
            names.add(name.strip())
    return names


def _weibo_get_json(url: str, cookie: str) -> tuple[dict | None, str]:
    headers = {
        "User-Agent": WEIBO_UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Referer": "https://weibo.com/",
        "Cookie": cookie,
        "X-Requested-With": "XMLHttpRequest",
    }
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=15) as resp:
            status = getattr(resp, "status", 200)
            final_url = str(resp.geturl() or "")
            body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return None, f"探测请求失败（HTTP {exc.code}）"
    except Exception as exc:
        logger.warning("微博 Cookie 探测请求异常: %s", type(exc).__name__)
        return None, "探测请求异常"
    if status != 200:
        return None, f"探测请求失败（HTTP {status}）"
    if "passport.weibo.com" in final_url or "login.sina.com" in final_url:
        return None, "探测被重定向到登录页"
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return None, "探测接口返回非 JSON"
    if not isinstance(payload, dict) or payload.get("ok") != 1:
        return None, "探测接口返回未登录状态"
    return payload, ""


def probe_weibo_cookie(candidate: str) -> tuple[bool, str]:
    """Read-only probe against Weibo desktop APIs. Never returns/logs cookie."""
    if not candidate or len(candidate) > 32768 or "\r" in candidate or "\n" in candidate:
        return False, "候选 Cookie 格式无效"
    if "SUB" not in _cookie_names(candidate):
        return False, "候选 Cookie 缺少微博登录标志"
    payload, error = _weibo_get_json(WEIBO_SPA_CONFIG_URL, candidate)
    if error:
        return False, error
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return False, "微博登录接口返回结构无效"
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    uid = str(data.get("uid") or user.get("idstr") or user.get("id") or "").strip()
    if not uid.isdigit() or not 5 <= len(uid) <= 20:
        return False, "微博登录接口未识别到完整账号"
    query = urllib.parse.urlencode({"uid": uid, "page": "1", "feature": "0"})
    monitor_payload, error = _weibo_get_json(f"{WEIBO_MONITOR_URL}?{query}", candidate)
    if error:
        return False, error
    monitor_data = monitor_payload.get("data") if isinstance(monitor_payload, dict) else None
    if not isinstance(monitor_data, dict) or not isinstance(monitor_data.get("list"), list):
        return False, "微博监控接口返回结构无效"
    return True, f"探测通过（微博已登录，最近 {len(monitor_data.get('list'))} 条微博）"


def _section_re(site: str) -> re.Pattern:
    return re.compile(rf"^{re.escape(site)}:\n(.*?)(?=^[a-zA-Z0-9_]+:|\Z)", re.M | re.S)


def read_config_cookie(text: str, site: str) -> str:
    label = SITES.get(site, {}).get("label", site)
    m = _section_re(site).search(text)
    if not m:
        raise ValueError(f"config.yml 缺少 {site} 配置段")
    cm = re.search(
        r'^\s+cookie:\s*("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|.*)$',
        m.group(1), re.M,
    )
    if not cm:
        raise ValueError(f"config.yml 的 {label} 段缺少 cookie")
    raw = cm.group(1).strip()
    if raw.startswith('"'):
        return json.loads(raw)
    if raw.startswith("'"):
        return raw[1:-1]
    return raw


def replace_config_cookie(site: str, candidate: str) -> bool:
    """Atomically replace only one site's cookie line. Returns True if changed."""
    label = SITES.get(site, {}).get("label", site)
    text = CONFIG_PATH.read_text(encoding="utf-8")
    old_cookie = read_config_cookie(text, site)
    if old_cookie == candidate:
        return False
    m = _section_re(site).search(text)
    if not m:
        raise ValueError(f"config.yml 缺少 {site} 配置段")
    block = m.group(1)
    lines = block.splitlines(keepends=True)
    replaced = False
    for i, line in enumerate(lines):
        cm = re.match(r"^(\s*cookie:\s*).*$", line.rstrip("\n"))
        if cm:
            lines[i] = f"{cm.group(1)}{json.dumps(candidate, ensure_ascii=False)}\n"
            replaced = True
            break
    if not replaced:
        raise ValueError(f"config.yml 的 {label} 段缺少 cookie 行")
    header = text[m.start():m.start(1)]
    new_text = text[:m.start()] + header + "".join(lines) + text[m.end():]
    if read_config_cookie(new_text, site) != candidate:
        raise ValueError("生成的新配置校验失败")
    mode = CONFIG_PATH.stat().st_mode & 0o777
    fd, tmp_name = tempfile.mkstemp(prefix=".config.yml.", dir=str(CONFIG_PATH.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh_out:
            fh_out.write(new_text)
            fh_out.flush()
            os.fsync(fh_out.fileno())
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, CONFIG_PATH)
        dir_fd = os.open(str(CONFIG_PATH.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return True


def _docker_path() -> str | None:
    for p in ("/Users/yana/.orbstack/bin/docker", shutil.which("docker")):
        if p and os.path.exists(p):
            return p
    return None


def reload_webmoniter_if_running() -> tuple[bool, str]:
    docker = _docker_path()
    if not docker:
        return False, "未找到 docker"
    try:
        r = subprocess.run(
            [docker, "inspect", "--format", "{{.State.Running}}", "webmoniter-web-monitor-1"],
            capture_output=True, text=True, timeout=8,
        )
        if r.returncode != 0 or r.stdout.strip() != "true":
            return False, "WebMoniter 容器未运行"
        rr = subprocess.run(
            [docker, "restart", "webmoniter-web-monitor-1"],
            capture_output=True, text=True, timeout=30,
        )
        if rr.returncode != 0:
            logger.warning("WebMoniter 容器重启失败: exit=%s", rr.returncode)
            return False, "WebMoniter 容器重启失败"
        deadline = time.time() + 25
        while time.time() < deadline:
            try:
                with urllib.request.urlopen("http://127.0.0.1:8866/health/live", timeout=2) as resp:
                    if getattr(resp, "status", 200) == 200:
                        return True, "WebMoniter 已重载"
            except Exception:
                time.sleep(0.5)
        return False, "WebMoniter 重启后未就绪"
    except Exception as exc:
        logger.warning("重载 WebMoniter 异常: %s", type(exc).__name__)
        return False, "WebMoniter 重载异常"


def handle_sync(site: str, candidate: str, source: str) -> dict:
    label = SITES[site]["label"]
    candidate = str(candidate or "").strip()
    if not candidate:
        entry = write_status(site, False, "未提供候选 Cookie，保留旧值", source, False, 0)
        logger.warning("同步失败 site=%s source=%s 原因=空候选，保留旧值", site, source)
        return entry
    with SYNC_LOCK:
        try:
            config_text = CONFIG_PATH.read_text(encoding="utf-8")
            old_cookie = read_config_cookie(config_text, site)
        except Exception as exc:
            entry = write_status(site, False, "读取 config.yml 失败，保留旧值", source, False, len(candidate))
            logger.error("读取 config.yml 失败 site=%s: %s", site, type(exc).__name__)
            return entry
        if candidate == old_cookie:
            entry = write_status(site, True, "Cookie 无变化，无需替换", source, False, len(candidate))
            logger.info("同步完成 site=%s source=%s 结果=无变化", site, source)
            return entry
        probe_fn = probe_xhs_cookie if site == "xhs" else probe_weibo_cookie
        ok, detail = probe_fn(candidate)
        if not ok:
            entry = write_status(site, False, f"{detail}，保留旧值", source, False, len(candidate))
            logger.warning("同步失败 site=%s source=%s 原因=%s 保留旧值", site, source, detail)
            return entry
        try:
            replace_config_cookie(site, candidate)
        except Exception as exc:
            entry = write_status(site, False, "替换 config.yml 失败，保留旧值", source, False, len(candidate))
            logger.error("替换 config.yml 失败 site=%s: %s", site, type(exc).__name__)
            return entry
        logger.info("同步成功 site=%s source=%s 候选=%s 配置已原子替换", site, source, detail)
        reloaded, reload_msg = reload_webmoniter_if_running()
        if reloaded:
            message = f"{detail}，配置已更新并重载"
        else:
            message = f"{detail}，配置已更新（{reload_msg}）"
            logger.warning("配置已更新但重载未完成 site=%s: %s", site, reload_msg)
        entry = write_status(site, True, message, source, True, len(candidate))
        return entry


class Handler(BaseHTTPRequestHandler):
    server_version = "CookieReceiver/2.0"

    def log_message(self, fmt_str, *args):
        # Suppress default access log; never log headers/body.
        return

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Sync-Token")
        self.send_header("Cache-Control", "no-store")

    def _send_json(self, code: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        supplied = self.headers.get("X-Sync-Token", "")
        return bool(supplied) and hmac.compare_digest(supplied.encode(), TOKEN.encode())

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path == "/health":
            self._send_json(200, {"ok": True})
            return
        if path == "/status":
            if not self._authorized():
                self._send_json(401, {"ok": False, "message": "未授权"})
                return
            query = urllib.parse.parse_qs(parsed.query)
            wanted = (query.get("site") or [""])[0].strip().lower()
            sites = read_status_all()
            if wanted:
                if wanted not in sites:
                    self._send_json(400, {"ok": False, "message": "未知站点"})
                    return
                self._send_json(200, sites[wanted])
                return
            self._send_json(200, {"ok": True, "sites": sites})
            return
        self._send_json(404, {"ok": False, "message": "not found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path != "/sync":
            self._send_json(404, {"ok": False, "message": "not found"})
            return
        if not self._authorized():
            logger.warning("拒绝未授权同步请求")
            self._send_json(401, {"ok": False, "message": "未授权"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            self._send_json(400, {"ok": False, "message": "请求体无效，保留旧值"})
            logger.warning("同步请求体大小无效: %s", length)
            return
        try:
            raw = self.rfile.read(length)
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("not dict")
        except Exception:
            self._send_json(400, {"ok": False, "message": "请求体解析失败，保留旧值"})
            logger.warning("同步请求体解析失败")
            return
        site = str(payload.get("site") or "xhs").strip().lower()
        if site not in SITES:
            logger.warning("拒绝未知站点同步请求")
            self._send_json(400, {"ok": False, "message": "未知站点"})
            return
        source = re.sub(r"[^A-Za-z0-9_-]", "", str(payload.get("source") or "unknown"))[:24] or "unknown"
        candidate = payload.get("cookie", "")
        if not isinstance(candidate, str):
            candidate = ""
        entry = handle_sync(site, candidate, source)
        self._send_json(200, entry)


def main():
    logger.info("启动 Cookie 接收口 %s:%s 站点=xhs,weibo token=%s", HOST, PORT,
                "已配置" if TOKEN else "缺失")
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True

    def stop(signum, frame):
        logger.info("收到信号 %s，准备停止", signum)
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
        logger.info("接收口已停止")


if __name__ == "__main__":
    main()