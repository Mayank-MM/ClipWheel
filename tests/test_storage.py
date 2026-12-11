"""Unit tests for SQLite + media storage and encryption at rest."""

from __future__ import annotations

import io
from pathlib import Path
import time

from PIL import Image

from clipwheel.models import ClipType
from clipwheel.storage import ClipboardStorage, ENC_PREFIX


def _make_png(color: tuple[int, int, int], size: tuple[int, int] = (200, 120)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_text_dedup_moves_to_top(tmp_path: Path) -> None:
    storage = ClipboardStorage(tmp_path)
    try:
        a = storage.add_text("alpha", source_app="notepad.exe")
        time.sleep(0.01)
        b = storage.add_text("beta", source_app="code.exe")
        time.sleep(0.01)
        a_again = storage.add_text("alpha", source_app="chrome.exe")

        assert a_again.id == a.id
        items = storage.get_recent(limit=10)
        assert [i.id for i in items] == [a.id, b.id]
        assert items[0].source_app == "chrome.exe"
    finally:
        storage.close()


def test_html_and_image_storage_and_cleanup(tmp_path: Path) -> None:
    storage = ClipboardStorage(tmp_path)
    try:
        rich_text_item = storage.add_text(
            "hello bold",
            html="Version:0.9\r\n<b>hello bold</b>",
            source_app="chrome.exe",
        )
        assert rich_text_item.clip_type == ClipType.TEXT
        assert rich_text_item.html_content == "Version:0.9\r\n<b>hello bold</b>"

        html_only_item = storage.add_text(
            "(HTML content)",
            html="Version:0.9\r\n<div>only html</div>",
            source_app="chrome.exe",
        )
        assert html_only_item.clip_type == ClipType.HTML

        png1 = _make_png((20, 120, 220), (320, 180))
        img_item = storage.add_image(png1, source_app="snippingtool.exe")
        assert img_item.clip_type == ClipType.IMAGE
        assert img_item.image_width == 320
        assert img_item.image_height == 180
        assert Path(img_item.image_path).exists()
        assert Path(img_item.thumbnail_path).exists()

        # Exact duplicate image moves to top without new file
        time.sleep(0.01)
        img_dup = storage.add_image(png1)
        assert img_dup.id == img_item.id
        assert storage.count_items() == 3

        # Delete item removes disk artifacts
        img_path = Path(img_item.image_path)
        thumb_path = Path(img_item.thumbnail_path)
        assert storage.delete_item(img_item.id)
        assert not img_path.exists()
        assert not thumb_path.exists()
    finally:
        storage.close()


def test_pinned_items_survive_pruning_and_clear(tmp_path: Path) -> None:
    storage = ClipboardStorage(tmp_path)
    try:
        pinned = storage.add_text("secret api command")
        storage.toggle_pin(pinned.id)
        for i in range(10):
            time.sleep(0.002)
            storage.add_text(f"item-{i}", max_history=5)

        items = storage.get_recent(limit=50)
        ids = {it.id for it in items}
        assert pinned.id in ids
        # 5 unpinned + 1 pinned = 6 total
        assert len(items) == 6

        removed = storage.clear_history(keep_pinned=True)
        assert removed == 5
        remaining = storage.get_recent(limit=50)
        assert len(remaining) == 1
        assert remaining[0].id == pinned.id
    finally:
        storage.close()


def test_encryption_at_rest_migration(tmp_path: Path) -> None:
    storage = ClipboardStorage(tmp_path, encrypt_db=False)
    try:
        txt = storage.add_text("sensitive snippet", html="<b>sensitive</b>")
        png = _make_png((240, 80, 40), (160, 160))
        img = storage.add_image(png)

        storage.set_encryption_enabled(True)

        # Verify raw DB and files on disk are encrypted
        raw_row = storage._conn.execute(
            "SELECT text_content, html_content FROM clips WHERE id = ?", (txt.id,)
        ).fetchone()
        assert raw_row["text_content"].startswith("CWENC1:")
        assert raw_row["html_content"].startswith("CWENC1:")
        assert Path(img.image_path).read_bytes().startswith(ENC_PREFIX)
        assert Path(img.thumbnail_path).read_bytes().startswith(ENC_PREFIX)

        # Decrypted reads still return original content
        loaded_txt = storage.get_by_id(txt.id)
        assert loaded_txt is not None
        assert loaded_txt.text_content == "sensitive snippet"
        assert loaded_txt.html_content == "<b>sensitive</b>"
        assert storage.load_image_bytes(img) == png

        # Decrypt back to plaintext
        storage.set_encryption_enabled(False)
        raw_row_after = storage._conn.execute(
            "SELECT text_content FROM clips WHERE id = ?", (txt.id,)
        ).fetchone()
        assert raw_row_after["text_content"] == "sensitive snippet"
        assert not Path(img.image_path).read_bytes().startswith(ENC_PREFIX)
    finally:
        storage.close()
