#!/usr/bin/env python3
"""Manually clean old GitHub Releases, git tags, and Docker Hub image tags.

Invoked only by the workflow_dispatch job in
.github/workflows/cleanup-old-releases.yml. Secrets are read from the
environment and never written to logs.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

LOGGER = logging.getLogger("cleanup_old_releases")

KEEP_VERSION_RE = re.compile(r"^v([0-9]+)\.([0-9]+)\.([0-9]+)$")
GITHUB_API = "https://api.github.com"
DOCKER_HUB_LOGIN_URL = "https://hub.docker.com/v2/users/login"
DOCKER_HUB_API = "https://hub.docker.com/v2"
DOCKER_IMAGE_NAME = "webmoniter"
USER_AGENT = "WebMoniter-cleanup-old-releases"
MAX_RETRIES = 5
TRUE_VALUES = {"1", "true", "yes", "on"}
FALSE_VALUES = {"0", "false", "no", "off", ""}

SECRET_ENV_NAMES = ("GITHUB_TOKEN", "GH_TOKEN", "DOCKER_PASSWORD", "DOCKER_HUB_JWT")


class CleanupError(Exception):
    """Raised when cleanup must stop without deleting further resources."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Keep POST bodies on Docker Hub login redirects."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def parse_bool(value: str | None, *, default: bool) -> bool:
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in TRUE_VALUES:
        return True
    if normalized in FALSE_VALUES:
        return False
    raise CleanupError(f"Invalid boolean value: {value!r}")


def parse_keep_version(keep_version: str) -> tuple[str, str, str]:
    match = KEEP_VERSION_RE.fullmatch(keep_version.strip())
    if match is None:
        raise CleanupError(
            "keep_version must match ^v[0-9]+\\.[0-9]+\\.[0-9]+$, " f"got {keep_version!r}"
        )
    return match.group(1), match.group(2), match.group(3)


def docker_keep_tags(keep_version: str) -> set[str]:
    major, minor, patch = parse_keep_version(keep_version)
    version = f"{major}.{minor}.{patch}"
    minor_tag = f"{major}.{minor}"
    return {
        "latest",
        "full",
        major,
        f"{major}-full",
        minor_tag,
        f"{minor_tag}-full",
        version,
        f"{version}-full",
    }


def should_keep_docker_tag(tag: str, keep_version: str) -> bool:
    return tag in docker_keep_tags(keep_version) or tag.startswith("buildcache-")


def _secret_values() -> list[str]:
    values: list[str] = []
    for name in SECRET_ENV_NAMES:
        value = os.environ.get(name, "")
        if value:
            values.append(value)
    extra = os.environ.get("DOCKER_HUB_JWT", "")
    if extra:
        values.append(extra)
    return values


def redact(text: str) -> str:
    redacted = text
    for secret in _secret_values():
        if secret:
            redacted = redacted.replace(secret, "***")
    return redacted


def parse_link_next(link_header: str | None) -> str | None:
    if not link_header:
        return None
    for part in link_header.split(","):
        section = part.strip()
        if 'rel="next"' not in section and "rel=next" not in section:
            continue
        start = section.find("<")
        end = section.find(">")
        if start != -1 and end != -1 and end > start:
            return section[start + 1 : end]
    return None


def _retry_delay(headers: dict[str, str], attempt: int) -> float:
    retry_after = headers.get("Retry-After") or headers.get("retry-after")
    if retry_after:
        try:
            return max(float(retry_after), 1.0)
        except ValueError:
            pass
    return float(min(2**attempt, 30))


def request_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    expected: set[int] | None = None,
    allow_redirect: bool = False,
) -> tuple[int, dict[str, str], Any]:
    expected_codes = expected or {200}
    request_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        request_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        request_headers.setdefault("Content-Type", "application/json")

    opener = urllib.request.build_opener()
    if not allow_redirect:
        opener = urllib.request.build_opener(_NoRedirect)

    last_error: Exception | None = None
    for attempt in range(1, MAX_RETRIES + 1):
        req = urllib.request.Request(url, data=data, headers=request_headers, method=method)
        try:
            with opener.open(req, timeout=60) as response:
                status = getattr(response, "status", 200)
                raw = response.read()
                response_headers = {k: v for k, v in response.headers.items()}
        except urllib.error.HTTPError as exc:
            status = exc.code
            raw = exc.read() if exc.fp is not None else b""
            response_headers = {k: v for k, v in exc.headers.items()} if exc.headers else {}
            if status in {301, 302, 307, 308} and not allow_redirect:
                location = response_headers.get("Location") or response_headers.get("location")
                if location:
                    next_url = urllib.parse.urljoin(url, location)
                    return request_json(
                        method,
                        next_url,
                        headers=headers,
                        payload=payload,
                        expected=expected,
                        allow_redirect=True,
                    )
            if status == 429 and attempt < MAX_RETRIES:
                delay = _retry_delay(response_headers, attempt)
                LOGGER.warning("Rate limited on %s %s; retrying in %.1fs", method, url, delay)
                time.sleep(delay)
                continue
            body = _decode_body(raw)
            if status not in expected_codes:
                raise CleanupError(redact(f"{method} {url} failed with HTTP {status}")) from None
            return status, response_headers, body
        except urllib.error.URLError as exc:
            last_error = exc
            if attempt < MAX_RETRIES:
                delay = _retry_delay({}, attempt)
                LOGGER.warning("Network error on %s %s; retrying in %.1fs", method, url, delay)
                time.sleep(delay)
                continue
            raise CleanupError(redact(f"{method} {url} failed: {exc.reason}")) from None

        body = _decode_body(raw)
        if status not in expected_codes:
            raise CleanupError(redact(f"{method} {url} failed with HTTP {status}"))
        return status, response_headers, body

    raise CleanupError(redact(f"{method} {url} failed after retries: {last_error}"))


def _decode_body(raw: bytes) -> Any:
    if not raw:
        return None
    text = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def github_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def github_paginate(token: str, path: str) -> list[Any]:
    url: str | None = f"{GITHUB_API}{path}"
    items: list[Any] = []
    while url:
        _status, headers, body = request_json(
            "GET",
            url,
            headers=github_headers(token),
            expected={200},
        )
        if not isinstance(body, list):
            raise CleanupError(f"Unexpected GitHub list response for {path}")
        items.extend(body)
        url = parse_link_next(headers.get("Link") or headers.get("link"))
    return items


def verify_keep_tag_exists(token: str, repository: str, keep_version: str) -> None:
    encoded = urllib.parse.quote(keep_version, safe="")
    url = f"{GITHUB_API}/repos/{repository}/git/ref/tags/{encoded}"
    try:
        request_json("GET", url, headers=github_headers(token), expected={200})
    except CleanupError as exc:
        message = str(exc)
        if "HTTP 404" in message:
            raise CleanupError(
                f"keep_version tag {keep_version} does not exist on GitHub; aborting"
            ) from None
        raise
    LOGGER.info("Verified GitHub tag %s exists", keep_version)


def _print_summary(title: str, kept: list[str], deleted: list[str], *, dry_run: bool) -> None:
    action = "Would delete" if dry_run else "Deleted"
    LOGGER.info("%s summary:", title)
    LOGGER.info("  Kept (%d): %s", len(kept), ", ".join(kept) if kept else "(none)")
    LOGGER.info(
        "  %s (%d): %s",
        action,
        len(deleted),
        ", ".join(deleted) if deleted else "(none)",
    )


def clean_github(token: str, repository: str, keep_version: str, *, dry_run: bool) -> None:
    releases = github_paginate(token, f"/repos/{repository}/releases?per_page=100")
    kept_releases: list[str] = []
    deleted_releases: list[str] = []
    for release in releases:
        if not isinstance(release, dict):
            raise CleanupError("Unexpected GitHub release payload")
        tag_name = str(release.get("tag_name") or "")
        release_id = release.get("id")
        label = tag_name or f"id:{release_id}"
        if tag_name == keep_version:
            kept_releases.append(label)
            continue
        if release_id is None:
            raise CleanupError(f"GitHub release {label} is missing an id")
        deleted_releases.append(label)
        if dry_run:
            LOGGER.info("Dry run: would delete GitHub release %s", label)
            continue
        request_json(
            "DELETE",
            f"{GITHUB_API}/repos/{repository}/releases/{release_id}",
            headers=github_headers(token),
            expected={204},
        )
        LOGGER.info("Deleted GitHub release %s", label)

    # /tags is paginated and only returns refs/tags/*, never branches.
    tags = github_paginate(token, f"/repos/{repository}/tags?per_page=100")
    kept_tags: list[str] = []
    deleted_tags: list[str] = []
    for item in tags:
        if not isinstance(item, dict):
            raise CleanupError("Unexpected GitHub tag payload")
        tag_name = str(item.get("name") or "")
        if not tag_name:
            raise CleanupError("GitHub tag payload is missing a name")
        if tag_name == keep_version:
            kept_tags.append(tag_name)
            continue
        deleted_tags.append(tag_name)
        if dry_run:
            LOGGER.info("Dry run: would delete git tag %s", tag_name)
            continue
        encoded = urllib.parse.quote(tag_name, safe="")
        request_json(
            "DELETE",
            f"{GITHUB_API}/repos/{repository}/git/refs/tags/{encoded}",
            headers=github_headers(token),
            expected={204},
        )
        LOGGER.info("Deleted git tag %s", tag_name)

    _print_summary("GitHub Releases", kept_releases, deleted_releases, dry_run=dry_run)
    _print_summary("GitHub git tags", kept_tags, deleted_tags, dry_run=dry_run)


def docker_login(username: str, password: str) -> str:
    try:
        _status, _headers, body = request_json(
            "POST",
            DOCKER_HUB_LOGIN_URL,
            payload={"username": username, "password": password},
            expected={200},
        )
    except CleanupError as exc:
        message = str(exc)
        if "HTTP 401" in message or "HTTP 403" in message:
            raise CleanupError(
                "Docker Hub login failed. DOCKER_PASSWORD must be a password or PAT "
                "that can obtain a JWT via POST /v2/users/login, and the token needs "
                "Delete/Admin permission on Docker Hub to remove tags."
            ) from None
        raise CleanupError(
            "Docker Hub login failed. Check DOCKER_USERNAME / DOCKER_PASSWORD and "
            "ensure the token needs Delete/Admin permission on Docker Hub."
        ) from None

    token = body.get("token") if isinstance(body, dict) else None
    if not isinstance(token, str) or not token:
        raise CleanupError(
            "Docker Hub login did not return a JWT token. "
            "DOCKER_PASSWORD must be a password or PAT accepted by /v2/users/login."
        )
    os.environ["DOCKER_HUB_JWT"] = token
    LOGGER.info("Authenticated to Docker Hub")
    return token


def docker_headers(jwt: str) -> dict[str, str]:
    return {"Authorization": f"JWT {jwt}"}


def list_docker_tags(username: str, jwt: str) -> list[str]:
    encoded_user = urllib.parse.quote(username, safe="")
    url: str | None = (
        f"{DOCKER_HUB_API}/repositories/{encoded_user}/{DOCKER_IMAGE_NAME}/tags/?page_size=100"
    )
    tags: list[str] = []
    while url:
        _status, _headers, body = request_json(
            "GET",
            url,
            headers=docker_headers(jwt),
            expected={200},
        )
        if not isinstance(body, dict):
            raise CleanupError("Unexpected Docker Hub tag list response")
        results = body.get("results")
        if not isinstance(results, list):
            raise CleanupError("Docker Hub tag list is missing results")
        for item in results:
            if isinstance(item, dict) and item.get("name"):
                tags.append(str(item["name"]))
        next_url = body.get("next")
        url = str(next_url) if next_url else None
    return tags


def delete_docker_tag(username: str, jwt: str, tag: str) -> None:
    encoded_user = urllib.parse.quote(username, safe="")
    encoded_tag = urllib.parse.quote(tag, safe="")
    url = f"{DOCKER_HUB_API}/repositories/{encoded_user}/{DOCKER_IMAGE_NAME}/tags/{encoded_tag}/"
    try:
        request_json(
            "DELETE",
            url,
            headers=docker_headers(jwt),
            expected={200, 202, 204, 404},
        )
    except CleanupError as exc:
        message = str(exc)
        if "HTTP 401" in message or "HTTP 403" in message:
            raise CleanupError(
                f"Docker Hub refused to delete tag {tag}. "
                "The token needs Delete/Admin permission on Docker Hub."
            ) from None
        raise


def clean_docker_hub(username: str, password: str, keep_version: str, *, dry_run: bool) -> None:
    if not username or not password:
        raise CleanupError("DOCKER_USERNAME / DOCKER_PASSWORD secrets must be set")
    jwt = docker_login(username, password)
    tags = list_docker_tags(username, jwt)
    kept: list[str] = []
    deleted: list[str] = []
    for tag in tags:
        if should_keep_docker_tag(tag, keep_version):
            kept.append(tag)
            continue
        deleted.append(tag)
        if dry_run:
            LOGGER.info("Dry run: would delete Docker Hub tag %s", tag)
            continue
        delete_docker_tag(username, jwt, tag)
        LOGGER.info("Deleted Docker Hub tag %s", tag)
    _print_summary(
        f"Docker Hub tags for {username}/{DOCKER_IMAGE_NAME}",
        kept,
        deleted,
        dry_run=dry_run,
    )


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s: %(message)s",
        stream=sys.stdout,
    )


def main() -> int:
    configure_logging()
    try:
        keep_version = os.environ.get("KEEP_VERSION", "").strip()
        parse_keep_version(keep_version)
        clean_github_flag = parse_bool(os.environ.get("CLEAN_GITHUB"), default=True)
        clean_docker_flag = parse_bool(os.environ.get("CLEAN_DOCKER_HUB"), default=True)
        dry_run = parse_bool(os.environ.get("DRY_RUN"), default=False)
        repository = os.environ.get("GITHUB_REPOSITORY", "").strip()
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""

        if not repository or "/" not in repository:
            raise CleanupError("GITHUB_REPOSITORY must be set to owner/repo")
        if not token:
            raise CleanupError("GITHUB_TOKEN is required to verify and clean GitHub tags")

        LOGGER.info(
            "Cleanup start: keep_version=%s clean_github=%s clean_docker_hub=%s dry_run=%s",
            keep_version,
            clean_github_flag,
            clean_docker_flag,
            dry_run,
        )
        verify_keep_tag_exists(token, repository, keep_version)

        if clean_github_flag:
            clean_github(token, repository, keep_version, dry_run=dry_run)
        else:
            LOGGER.info("Skipping GitHub Releases and git tags")

        if clean_docker_flag:
            clean_docker_hub(
                os.environ.get("DOCKER_USERNAME", "").strip(),
                os.environ.get("DOCKER_PASSWORD", ""),
                keep_version,
                dry_run=dry_run,
            )
        else:
            LOGGER.info("Skipping Docker Hub tags")

        LOGGER.info("Cleanup finished")
        return 0
    except CleanupError as exc:
        LOGGER.error("%s", redact(str(exc)))
        return 1
    finally:
        os.environ.pop("DOCKER_HUB_JWT", None)


if __name__ == "__main__":
    sys.exit(main())
