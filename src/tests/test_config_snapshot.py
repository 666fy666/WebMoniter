import os
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from src.settings import config


def test_config_reuses_validated_snapshot_and_detects_older_file(tmp_path, monkeypatch):
    path = tmp_path / "config.yml"
    path.write_text("a")
    loader = Mock(side_effect=[{}, {"weibo_concurrency": 0}, {"weibo_concurrency": 4}])
    monkeypatch.setattr(config, "CONFIG_YAML_FILE", path)
    monkeypatch.setattr(config, "load_config_from_yml", loader)
    monkeypatch.setattr(config, "_config_cache", None)
    monkeypatch.setattr(config, "_config_fingerprint", None)
    first = config.get_config()
    assert all(config.get_config() is first for _ in range(7))
    assert loader.call_count == 1
    os.utime(path, (100, 100))
    with pytest.raises(ValidationError):
        config.get_config()
    assert config.get_config().weibo_concurrency == 4
    assert loader.call_count == 3


@pytest.mark.parametrize("platform", "weibo huya douyin douyu bilibili xhs kuaishou".split())
def test_invalid_monitor_limits(platform):
    for key in ("concurrency", "monitor_interval_seconds", "request_timeout_seconds"):
        with pytest.raises(ValidationError):
            config.AppConfig(**{f"{platform}_{key}": 0})


def test_watched_config_only_publishes_after_validation(monkeypatch):
    original = config.AppConfig()
    monkeypatch.setattr(config, "_config_cache", original)
    monkeypatch.setattr(config, "_watching", True)
    monkeypatch.setattr(config, "_config_fingerprint", None)
    monkeypatch.setattr(config, "load_config_from_yml", lambda: {"queue_timeout_seconds": 0})
    assert config.get_config() is original
    with pytest.raises(ValidationError):
        config.get_config(check_file=True)
    assert config.get_config() is original


def test_same_timestamp_same_size_does_not_mask_edits(tmp_path):
    path = tmp_path / "config.yml"
    path.write_bytes(b"first")
    initial = config.file_fingerprint(path)
    timestamp = path.stat().st_mtime_ns
    path.write_bytes(b"other")
    os.utime(path, ns=(timestamp, timestamp))
    assert config.file_fingerprint(path) != initial
