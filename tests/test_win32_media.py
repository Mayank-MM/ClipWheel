"""Unit tests for Win32 DIB <-> PNG conversion and browser image+HTML precedence."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from clipwheel.config import Settings
from clipwheel.models import ClipType
from clipwheel.platform.base import ClipboardSnapshot
from clipwheel.platform.win32 import _dib_to_png_bytes, _png_bytes_to_dib
from clipwheel.storage import ClipboardStorage
from clipwheel.watcher import ClipboardWatcher
from tests.test_watcher import FakePlatform


def test_png_dib_roundtrip() -> None:
    img = Image.new("RGBA", (64, 48), (30, 144, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png_in = buf.getvalue()

    dib = _png_bytes_to_dib(png_in)
    assert dib is not None and len(dib) > 40

    decoded = _dib_to_png_bytes(dib)
    assert decoded is not None
    png_out, w, h = decoded
    assert (w, h) == (64, 48)
    with Image.open(io.BytesIO(png_out)) as out_im:
        assert out_im.size == (64, 48)


def test_browser_copied_image_with_html_wrapper_saved_as_image(tmp_path: Path) -> None:
    img = Image.new("RGB", (100, 80), (200, 50, 50))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    storage = ClipboardStorage(tmp_path)
    watcher = ClipboardWatcher(FakePlatform(), storage, lambda: Settings())
    try:
        snap = ClipboardSnapshot(
            sequence_number=99,
            text=None,
            html='Version:0.9\r\n<img src="https://example.com/a.png"/>',
            image_png_bytes=png_bytes,
            image_width=100,
            image_height=80,
            foreground_process="chrome.exe",
        )
        saved = watcher.process_snapshot(snap, Settings())
        assert saved is not None
        assert saved.clip_type == ClipType.IMAGE
    finally:
        storage.close()
