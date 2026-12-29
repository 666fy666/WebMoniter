from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from src.services import media


@pytest.mark.asyncio
async def test_stream_and_pixel_budget_preserve_existing_file(tmp_path, monkeypatch):
    buf = BytesIO()
    Image.new("RGB", (12, 12)).save(buf, "PNG")
    data = buf.getvalue()

    async def chunks(size):
        yield data[:10]
        yield data[10:]

    resp = SimpleNamespace(content_length=None, content=SimpleNamespace(iter_chunked=chunks))
    dest = tmp_path / "img"
    temp = tmp_path / ".tmp"
    dest.write_bytes(b"old")
    budget = media.MediaBudget(1)
    with monkeypatch.context() as m:
        m.setattr(media, "MAX_BYTES", 11)
        assert not await budget.save(resp, tmp_path, temp, dest)
    with monkeypatch.context() as m:
        m.setattr(media, "MAX_PIXELS", 100)
        with pytest.raises(ValueError):
            await budget.save(resp, tmp_path, temp, dest)
    assert not temp.exists() and dest.read_bytes() == b"old"
    assert await budget.save(resp, tmp_path, temp, dest)
    budget.limit = 1
    assert not await budget.save(resp, tmp_path, temp, dest)
    assert dest.read_bytes() == data


@pytest.mark.asyncio
async def test_thumbnail_work_is_off_loop():
    import threading

    assert await media.media_io(threading.get_ident) != threading.get_ident()


@pytest.mark.asyncio
async def test_media_queue_deduplicates_cancels_and_stops():
    import asyncio

    from src.services.media import MediaRetries

    queue = MediaRetries()
    started = asyncio.Event()
    finished = asyncio.Event()
    calls = []

    async def slow():
        calls.append(True)
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            finished.set()

    assert not queue.submit("uid", slow)
    queue.start()
    assert queue.submit("uid", slow)
    await started.wait()
    assert queue.submit("uid", slow)
    await queue.cancel("uid")
    assert finished.is_set() and len(calls) == 1
    await queue.stop()
    assert not queue.tasks


@pytest.mark.asyncio
@pytest.mark.parametrize("current", ["post", "newer"])
async def test_recovery_updates_only_current_post(monkeypatch, current):
    from unittest.mock import AsyncMock

    from src.monitors.weibo import monitor
    from src.settings.config import AppConfig

    cfg = AppConfig(weibo_enable=True, weibo_uids="1")
    db = AsyncMock()
    db.__aenter__.return_value = db
    db.execute_query.return_value = [(current, "{}")]
    monkeypatch.setattr(monitor, "get_config", lambda: cfg)
    monkeypatch.setattr(monitor, "AsyncDatabase", lambda: db)

    async def save(self, data, keep_existing):
        data["图片"] = '["/weibo_img/local.jpg"]'

    monkeypatch.setattr(monitor.WeiboMonitor, "_save_post_images", save)
    data = {
        "UID": "1",
        "mid": "post",
        "图片": "[]",
        "转发微博": "{}",
        "视频封面": "",
        "_pic_url_candidates": [["https://example.org"]],
    }
    await monitor.WeiboMonitor._recover_media(
        data, (None,) * 7 + ("post", "[]"), media.MediaBudget(1)
    )
    if current == "post":
        db.execute_update.assert_awaited_once()
        assert "mid=:mid" in db.execute_update.await_args.args[0]
    else:
        db.execute_update.assert_not_awaited()


def test_media_sample_does_not_override_actual_quota_scan(tmp_path):
    path = tmp_path / "sample"
    path.write_bytes(b"abc")
    assert media.directory_bytes(tmp_path) == 3
    path.write_bytes(b"changed")
    assert media.sampled_directory_bytes(tmp_path) == 3
    assert media.directory_bytes(tmp_path) == 7
    assert media.sampled_directory_bytes(tmp_path) == 7
