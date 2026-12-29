"""Isolated UI test server: disposable config, no scheduler, no platform requests."""

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def prepare_runtime(runtime: Path) -> None:
    """仅在独立测试进程中、导入 src 前调用。"""
    import yaml

    sample = yaml.safe_load((ROOT / "config/config.yml.sample").read_text(encoding="utf-8"))
    for section in sample.values():
        if isinstance(section, dict):
            if "enable" in section:
                section["enable"] = False
            if "enabled" in section:
                section["enabled"] = False
    sample["push_channel"] = []
    sample["log_cleanup"]["enable"] = True
    (runtime / "config.yml").write_text(
        yaml.safe_dump(sample, allow_unicode=True), encoding="utf-8"
    )
    os.environ["WEBMONITER_DATA_DIR"] = str(runtime / "data")
    os.environ["WEBMONITER_LOG_DIR"] = str(runtime / "logs")
    os.environ["WEBMONITER_CONFIG_FILE"] = str(runtime / "config.yml")
    os.environ["WEBMONITER_ADMIN_USERNAME"] = "admin"
    os.environ["WEBMONITER_SECURE_COOKIE"] = "0"
    os.environ.pop("WEBMONITER_QL_CRON", None)


def main():
    from contextlib import chdir

    import uvicorn

    with tempfile.TemporaryDirectory(prefix="webmoniter-ui-") as directory, chdir(directory):
        prepare_runtime(Path(directory))
        os.environ["WEBMONITER_ADMIN_PASSWORD"] = "ui-test-only-password"
        from src.web.app import create_web_app

        uvicorn.run(create_web_app(), host="127.0.0.1", port=8877, access_log=False)


if __name__ == "__main__":
    main()
