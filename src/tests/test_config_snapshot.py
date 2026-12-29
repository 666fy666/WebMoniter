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
    for key in ("concurrency", "monitor_interval_seconds"):
        with pytest.raises(ValidationError):
            config.AppConfig(**{f"{platform}_{key}": 0})
