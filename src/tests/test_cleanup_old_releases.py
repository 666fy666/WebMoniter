"""Unit tests for the manual release cleanup workflow and helper script."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "cleanup-old-releases.yml"
SCRIPT = REPO_ROOT / "scripts" / "cleanup_old_releases.py"


def load_cleanup_module():
    spec = importlib.util.spec_from_file_location("cleanup_old_releases", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cleanup = load_cleanup_module()


def workflow():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def workflow_triggers(data):
    # PyYAML 1.1 treats the GitHub Actions key "on" as boolean True.
    return data.get("on", data.get(True))


def test_workflow_is_manual_only_with_required_inputs():
    data = workflow()
    assert workflow_triggers(data) == {
        "workflow_dispatch": {
            "inputs": {
                "keep_version": {
                    "type": "string",
                    "required": True,
                    "default": "v2.5.6",
                    "description": "Version tag to keep, e.g. v2.5.6",
                },
                "clean_github": {
                    "type": "boolean",
                    "required": False,
                    "default": True,
                    "description": "Delete old GitHub Releases and git tags",
                },
                "clean_docker_hub": {
                    "type": "boolean",
                    "required": False,
                    "default": True,
                    "description": "Delete old Docker Hub version tags",
                },
                "dry_run": {
                    "type": "boolean",
                    "required": False,
                    "default": False,
                    "description": "Preview what would be deleted without deleting",
                },
            }
        }
    }
    assert data["permissions"] == {"contents": "write"}
    job = data["jobs"]["cleanup"]
    step = job["steps"][-1]
    assert step["run"] == "python scripts/cleanup_old_releases.py"
    env = step["env"]
    assert env["DOCKER_USERNAME"] == "${{ secrets.DOCKER_USERNAME }}"
    assert env["DOCKER_PASSWORD"] == "${{ secrets.DOCKER_PASSWORD }}"
    assert env["GITHUB_TOKEN"] == "${{ secrets.GITHUB_TOKEN }}"


@pytest.mark.parametrize(
    "value",
    ["v2.5.6", "v0.0.1", "v10.20.30"],
)
def test_parse_keep_version_accepts_semver_tags(value):
    major, minor, patch = cleanup.parse_keep_version(value)
    assert value == f"v{major}.{minor}.{patch}"


@pytest.mark.parametrize(
    "value",
    ["2.5.6", "v2.5", "v2.5.6-full", "latest", ""],
)
def test_parse_keep_version_rejects_invalid_tags(value):
    with pytest.raises(cleanup.CleanupError, match="keep_version"):
        cleanup.parse_keep_version(value)


def test_docker_keep_set_matches_release_tag_scheme():
    keep = cleanup.docker_keep_tags("v2.5.6")
    assert keep == {
        "latest",
        "full",
        "2",
        "2-full",
        "2.5",
        "2.5-full",
        "2.5.6",
        "2.5.6-full",
    }
    assert cleanup.should_keep_docker_tag("buildcache-slim-amd64", "v2.5.6")
    assert cleanup.should_keep_docker_tag("2.5.6", "v2.5.6")
    assert not cleanup.should_keep_docker_tag("2.5.5", "v2.5.6")
    assert not cleanup.should_keep_docker_tag("2.4", "v2.5.6")


def test_parse_link_next_reads_github_pagination():
    header = (
        '<https://api.github.com/repositories/1/releases?page=2>; rel="next", '
        '<https://api.github.com/repositories/1/releases?page=3>; rel="last"'
    )
    assert cleanup.parse_link_next(header) == (
        "https://api.github.com/repositories/1/releases?page=2"
    )
    assert cleanup.parse_link_next(None) is None


def test_redact_hides_secrets(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "gh-secret-token")
    monkeypatch.setenv("DOCKER_PASSWORD", "docker-secret")
    monkeypatch.setenv("DOCKER_HUB_JWT", "jwt-secret")
    text = "token=gh-secret-token password=docker-secret jwt=jwt-secret"
    assert cleanup.redact(text) == "token=*** password=*** jwt=***"


def test_verify_keep_tag_fails_fast_when_missing(monkeypatch):
    def fake_request(method, url, **kwargs):
        raise cleanup.CleanupError(f"{method} {url} failed with HTTP 404: missing")

    monkeypatch.setattr(cleanup, "request_json", fake_request)
    with pytest.raises(cleanup.CleanupError, match="does not exist"):
        cleanup.verify_keep_tag_exists("token", "666fy666/WebMoniter", "v2.5.6")


def test_github_cleanup_paginates_and_honors_dry_run(monkeypatch):
    calls: list[tuple[str, str]] = []

    def fake_paginate(token, path):
        calls.append(("paginate", path))
        if "releases" in path:
            return [
                {"id": 1, "tag_name": "v2.5.6"},
                {"id": 2, "tag_name": "v2.5.5"},
            ]
        return [
            {"name": "v2.5.6"},
            {"name": "v2.5.5"},
        ]

    def fake_request(method, url, **kwargs):
        calls.append((method, url))
        return 204, {}, None

    monkeypatch.setattr(cleanup, "github_paginate", fake_paginate)
    monkeypatch.setattr(cleanup, "request_json", fake_request)

    cleanup.clean_github("token", "666fy666/WebMoniter", "v2.5.6", dry_run=True)
    assert calls == [
        ("paginate", "/repos/666fy666/WebMoniter/releases?per_page=100"),
        ("paginate", "/repos/666fy666/WebMoniter/tags?per_page=100"),
    ]

    calls.clear()
    cleanup.clean_github("token", "666fy666/WebMoniter", "v2.5.6", dry_run=False)
    deleted = [item for item in calls if item[0] == "DELETE"]
    assert deleted == [
        ("DELETE", "https://api.github.com/repos/666fy666/WebMoniter/releases/2"),
        ("DELETE", "https://api.github.com/repos/666fy666/WebMoniter/git/refs/tags/v2.5.5"),
    ]


def test_docker_cleanup_keeps_current_scheme_and_buildcache(monkeypatch):
    deleted: list[str] = []

    monkeypatch.setattr(cleanup, "docker_login", lambda username, password: "jwt-secret")
    monkeypatch.setattr(
        cleanup,
        "list_docker_tags",
        lambda username, jwt: [
            "latest",
            "full",
            "2",
            "2-full",
            "2.5",
            "2.5-full",
            "2.5.6",
            "2.5.6-full",
            "buildcache-slim-amd64",
            "2.5.5",
            "2.4-full",
        ],
    )
    monkeypatch.setattr(
        cleanup,
        "delete_docker_tag",
        lambda username, jwt, tag: deleted.append(tag),
    )

    cleanup.clean_docker_hub("fengyu666", "secret", "v2.5.6", dry_run=False)
    assert deleted == ["2.5.5", "2.4-full"]


def test_docker_login_explains_delete_permission(monkeypatch):
    def fake_request(method, url, **kwargs):
        raise cleanup.CleanupError(f"{method} {url} failed with HTTP 401: unauthorized")

    monkeypatch.setattr(cleanup, "request_json", fake_request)
    with pytest.raises(cleanup.CleanupError, match="Delete/Admin permission"):
        cleanup.docker_login("fengyu666", "bad-secret")


def test_main_validates_before_any_deletion(monkeypatch):
    monkeypatch.setenv("KEEP_VERSION", "2.5.6")
    monkeypatch.setenv("GITHUB_REPOSITORY", "666fy666/WebMoniter")
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    deleted = {"called": False}

    def boom(*args, **kwargs):
        deleted["called"] = True
        raise AssertionError("deletion must not start")

    monkeypatch.setattr(cleanup, "clean_github", boom)
    monkeypatch.setattr(cleanup, "clean_docker_hub", boom)
    assert cleanup.main() == 1
    assert deleted["called"] is False


def test_github_paginate_follows_link_header(monkeypatch):
    pages = {
        "https://api.github.com/repos/666fy666/WebMoniter/releases?per_page=100": (
            200,
            {
                "Link": (
                    "<https://api.github.com/repos/666fy666/WebMoniter/releases"
                    '?per_page=100&page=2>; rel="next"'
                )
            },
            [{"id": 1}],
        ),
        "https://api.github.com/repos/666fy666/WebMoniter/releases?per_page=100&page=2": (
            200,
            {},
            [{"id": 2}],
        ),
    }

    def fake_request(method, url, **kwargs):
        return pages[url]

    monkeypatch.setattr(cleanup, "request_json", fake_request)
    items = cleanup.github_paginate("token", "/repos/666fy666/WebMoniter/releases?per_page=100")
    assert items == [{"id": 1}, {"id": 2}]


def test_list_docker_tags_follows_next(monkeypatch):
    pages = {
        "https://hub.docker.com/v2/repositories/fengyu666/webmoniter/tags/?page_size=100": {
            "results": [{"name": "latest"}],
            "next": "https://hub.docker.com/v2/repositories/fengyu666/webmoniter/tags/?page=2",
        },
        "https://hub.docker.com/v2/repositories/fengyu666/webmoniter/tags/?page=2": {
            "results": [{"name": "2.5.5"}],
            "next": None,
        },
    }

    def fake_request(method, url, **kwargs):
        return 200, {}, pages[url]

    monkeypatch.setattr(cleanup, "request_json", fake_request)
    assert cleanup.list_docker_tags("fengyu666", "jwt") == ["latest", "2.5.5"]
