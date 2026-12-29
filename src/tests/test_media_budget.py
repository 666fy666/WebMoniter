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
