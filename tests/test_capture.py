"""Tests for screenshot capture, outer wheel capture arcs, HUD, and settings."""

from __future__ import annotations

import os
from pathlib import Path
import time

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication

from clipwheel.capture import (
    CaptureManager,
    RecordingHudWidget,
    RegionSnipOverlay,
    format_rec_duration,
    pixmap_to_png_bytes,
    resolve_capture_dir,
    unique_capture_path,
)
from clipwheel.config import Settings
from clipwheel.models import ClipItem, ClipType
from clipwheel.platform.base import MonitorRect, PlatformBackend
from clipwheel.storage import ClipboardStorage
from clipwheel.ui.settings_dialog import SettingsDialog
from clipwheel.ui.wheel import RadialWheelWidget
from clipwheel.ui.wheel_math import slice_point
from clipwheel.watcher import ClipboardWatcher


class _StubPlatform(PlatformBackend):
    def __init__(self) -> None:
        self.clipboard_pngs: list[bytes] = []

    def get_clipboard_sequence_number(self) -> int:
        return 1

    def read_clipboard(self, max_retries: int = 5):
        return None

    def write_clipboard(self, text=None, html=None, image_png_bytes=None, max_retries: int = 5) -> bool:
        if image_png_bytes:
            self.clipboard_pngs.append(image_png_bytes)
        return True

    def snapshot_raw_clipboard(self, max_retries: int = 5):
        return None

    def restore_raw_clipboard(self, raw, max_retries: int = 5) -> bool:
        return False

    def get_foreground_window_handle(self) -> int:
        return 0

    def restore_foreground_window(self, hwnd: int) -> bool:
        return False

    def get_foreground_process_name(self) -> str:
        return ""

    def get_cursor_pos(self) -> tuple[int, int]:
        return (0, 0)

    def get_monitor_for_point(self, x: int, y: int) -> MonitorRect:
        return MonitorRect(0, 0, 1920, 1080)

    def send_paste_shortcut(self) -> bool:
        return False

    def send_copy_shortcut(self) -> bool:
        return False

    def send_middle_click(self, x: int, y: int, extra_info: int = 0) -> bool:
        return False

    def set_window_no_activate(self, win_id: int) -> None:
        return None

    def start_clipboard_listener(self, on_change) -> object:
        return object()

    def stop_clipboard_listener(self, handle: object) -> None:
        return None

    def protect_bytes(self, data: bytes) -> bytes:
        return data

    def unprotect_bytes(self, data: bytes) -> bytes:
        return data

    def set_start_on_boot(self, enabled: bool, app_name: str, command: str) -> bool:
        return False

    def is_start_on_boot(self, app_name: str) -> bool:
        return False


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    qapp = QApplication.instance()
    return qapp if isinstance(qapp, QApplication) else QApplication([])


def test_capture_paths_and_duration(tmp_path: Path) -> None:
    assert format_rec_duration(-1) == "0:00"
    assert format_rec_duration(74) == "1:14"

    custom = resolve_capture_dir("screenshots", str(tmp_path))
    assert custom == tmp_path

    p1 = unique_capture_path(tmp_path, "ClipWheel", "png")
    p1.write_bytes(b"first")
    p2 = unique_capture_path(tmp_path, "ClipWheel", "png")
    assert p1 != p2
    assert p2.parent == tmp_path


def test_region_snip_overlay_crop_and_fullscreen() -> None:
    _ensure_qapp()
    pix = QPixmap(200, 120)
    pix.fill(QColor(25, 110, 210))

    overlay = RegionSnipOverlay(pix, QRect(0, 0, 200, 120))
    results: list[tuple[int, int, int]] = []
    overlay.captured.connect(lambda b, w, h: results.append((len(b), w, h)))
    overlay._emit_cropped(QRectF(10.0, 20.0, 80.0, 50.0))
    assert len(results) == 1
    assert results[0][0] > 0
    assert results[0][1:] == (80, 50)

    overlay2 = RegionSnipOverlay(pix, QRect(0, 0, 200, 120))
    full_results: list[tuple[int, int, int]] = []
    overlay2.captured.connect(lambda b, w, h: full_results.append((len(b), w, h)))
    overlay2._emit_full_screen()
    assert len(full_results) == 1
    assert full_results[0][1:] == (200, 120)


def test_capture_manager_saves_screenshot_to_clipboard_and_disk(tmp_path: Path) -> None:
    _ensure_qapp()
    plat = _StubPlatform()
    storage = ClipboardStorage(tmp_path / "storage")
    cap_dir = tmp_path / "captures"
    settings = Settings(save_captures_to_disk=True, capture_dir=str(cap_dir))
    watcher = ClipboardWatcher(plat, storage, lambda: settings)
    mgr = CaptureManager(plat, storage, watcher, lambda: settings)

    saved_events: list[tuple[ClipItem, str]] = []
    mgr.screenshot_saved.connect(lambda it, path: saved_events.append((it, path)))

    try:
        pix = QPixmap(120, 90)
        pix.fill(QColor(40, 180, 120))
        png = pixmap_to_png_bytes(pix)
        assert png is not None

        mgr._finalize_screenshot(png)
        assert len(plat.clipboard_pngs) == 1
        assert len(saved_events) == 1
        item, disk_path = saved_events[0]
        assert item.clip_type == ClipType.IMAGE
        assert (item.image_width, item.image_height) == (120, 90)
        assert Path(disk_path).exists()
        recent = storage.get_recent(limit=5)
        assert recent[0].id == item.id
    finally:
        mgr.shutdown()
        storage.close()


def test_wheel_capture_dock_selection_hud_and_settings(tmp_path: Path) -> None:
    _ensure_qapp()
    plat = _StubPlatform()
    items = [
        ClipItem(id=1, clip_type=ClipType.TEXT, content_hash="a", text_content="Sample item"),
    ]
    for theme in ("dark", "light"):
        settings = Settings(animation_enabled=False, theme=theme, wheel_size=400, capture_dock_enabled=True)
        wheel = RadialWheelWidget(lambda s=settings: s)
        cap_events: list[str] = []
        cancel_events: list[str] = []
        pasted: list[ClipItem] = []
        wheel.capture_action_triggered.connect(cap_events.append)
        wheel.cancelled.connect(lambda: cancel_events.append("cancel"))
        wheel.item_selected.connect(pasted.append)

        wheel.open_at_cursor(items, hold_mode=True, mode="clipboard")
        # Move cursor outside top perimeter onto Screenshot arc
        wheel._cursor_local = QPointF(wheel._center.x(), wheel._center.y() - 236.0)
        wheel._recompute_hover()
        assert wheel.hovered_capture == "screenshot"
        assert wheel.hovered_index == -1
        assert not wheel.grab().isNull()

        wheel.confirm_selection()
        assert cap_events == ["screenshot"]
        assert cancel_events == []
        assert pasted == []

        # Re-open in active recording state and hover Record arc
        wheel.set_recording_state(True, started_monotonic=time.monotonic() - 12.0)
        wheel.open_at_cursor(items, hold_mode=True, mode="clipboard")
        dx, dy = slice_point(0.0, 0.0, 236.0, 43.0)
        wheel._cursor_local = QPointF(wheel._center.x() + dx, wheel._center.y() + dy)
        wheel._recompute_hover()
        assert wheel.hovered_capture == "record"
        assert not wheel.grab().isNull()

        wheel.confirm_selection()
        assert cap_events == ["screenshot", "record"]
        assert cancel_events == []

    hud = RecordingHudWidget(lambda: Settings())
    hud.show_recording()
    hud.set_elapsed(15)
    assert not hud.grab().isNull()
    hud.hide_hud()

    st = ClipboardStorage(tmp_path / "dlg")
    try:
        s = Settings(
            capture_dock_enabled=False,
            screenshot_mode="fullscreen",
            save_captures_to_disk=False,
            record_audio=True,
        )
        dlg = SettingsDialog(lambda: s, st)
        built = dlg._build_settings()
        assert built is not None
        assert built.capture_dock_enabled is False
        assert built.screenshot_mode == "fullscreen"
        assert built.save_captures_to_disk is False
        assert built.record_audio is True
        dlg.close()
    finally:
        st.close()
