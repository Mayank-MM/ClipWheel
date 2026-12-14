"""Tests for screenshot capture, outer wheel capture arcs, HUD, and settings."""

from __future__ import annotations

import os
from pathlib import Path
import time

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtMultimedia import QVideoFrame
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from clipwheel.capture import (
    CaptureManager,
    RecordingHudWidget,
    RecordingRegionOverlay,
    RegionSnipOverlay,
    crop_video_frame_to_argb32,
    format_rec_duration,
    normalize_even_crop_rect,
    pixmap_to_png_bytes,
    resolve_capture_dir,
    unique_capture_path,
)
from clipwheel.config import Settings
from clipwheel.models import ClipItem, ClipType
from clipwheel.platform.base import MonitorRect, PlatformBackend
from clipwheel.storage import ClipboardStorage
from clipwheel.ui.settings_dialog import SettingsDialog
from clipwheel.ui.tray import ClipWheelTray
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
            recording_mode="fullscreen",
            save_captures_to_disk=False,
            record_audio=True,
        )
        dlg = SettingsDialog(lambda: s, st)
        built = dlg._build_settings()
        assert built is not None
        assert built.capture_dock_enabled is False
        assert built.screenshot_mode == "fullscreen"
        assert built.recording_mode == "fullscreen"
        assert built.save_captures_to_disk is False
        assert built.record_audio is True
        dlg.close()

        clamped = Settings.from_dict({"recording_mode": "invalid"})
        assert clamped.recording_mode == "region"
    finally:
        st.close()


def test_normalize_even_crop_rect_and_frame_crop() -> None:
    _ensure_qapp()
    # Odd dimensions snap down to even
    r1 = normalize_even_crop_rect(QRectF(10.0, 15.0, 319.0, 241.0), dpr=1.0, max_w=1920, max_h=1080)
    assert r1 == QRect(10, 15, 318, 240)
    assert r1.width() % 2 == 0 and r1.height() % 2 == 0

    # Tiny selection near bottom-right clamps cleanly to >= 16x16 even inside bounds
    r2 = normalize_even_crop_rect(QRectF(995.0, 796.0, 7.0, 8.0), dpr=1.0, max_w=1000, max_h=800)
    assert r2.width() >= 16 and r2.height() >= 16
    assert r2.width() % 2 == 0 and r2.height() % 2 == 0
    assert r2.right() < 1000 and r2.bottom() < 800

    # HiDPI scaling maps logical selection to physical pixels
    r3 = normalize_even_crop_rect(QRectF(100.0, 80.0, 200.0, 100.0), dpr=1.5, max_w=2880, max_h=1620)
    assert r3 == QRect(150, 120, 300, 150)

    # Crop QVideoFrame sub-rectangle preserving color & ARGB32 format
    img = QImage(200, 120, QImage.Format.Format_ARGB32)
    img.fill(QColor(20, 30, 40))
    painter = QPainter(img)
    painter.fillRect(QRect(40, 30, 64, 48), QColor(220, 60, 80))
    painter.end()

    frame = QVideoFrame(img)
    cropped = crop_video_frame_to_argb32(frame, QRect(40, 30, 64, 48))
    assert cropped is not None
    assert (cropped.width(), cropped.height()) == (64, 48)
    assert cropped.format() == QImage.Format.Format_ARGB32
    px = cropped.pixelColor(10, 10)
    assert (px.red(), px.green(), px.blue()) == (220, 60, 80)

    # Scaled reference_size maps crop rect proportionally
    cropped_scaled = crop_video_frame_to_argb32(
        frame,
        QRect(80, 60, 128, 96),
        reference_size=QSize(400, 240),
    )
    assert cropped_scaled is not None
    assert (cropped_scaled.width(), cropped_scaled.height()) == (128, 96)
    px2 = cropped_scaled.pixelColor(20, 20)
    assert (px2.red(), px2.green(), px2.blue()) == (220, 60, 80)


def test_record_region_selection_overlay_and_manager(tmp_path: Path) -> None:
    qapp = _ensure_qapp()
    pix = QPixmap(640, 480)
    pix.fill(QColor(18, 28, 45))

    overlay = RegionSnipOverlay(pix, QRect(0, 0, 640, 480), mode="record")
    selections: list[object] = []
    captured_bytes: list[tuple] = []
    overlay.region_selected.connect(selections.append)
    overlay.captured.connect(lambda b, w, h: captured_bytes.append((b, w, h)))
    # Dragging a region in record mode locks selection + shows Start/Cancel without auto-starting
    QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=QPoint(50, 90))
    QTest.mouseMove(overlay, pos=QPoint(351, 293))
    QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=QPoint(351, 293))
    assert selections == []
    assert not overlay._selected_rect.isEmpty()
    assert not overlay._start_btn_rect.isEmpty()
    assert not overlay.grab().isNull()

    # Clicking Start emits the selected region and closes
    start_center = overlay._start_btn_rect.center().toPoint()
    QTest.mouseClick(overlay, Qt.MouseButton.LeftButton, pos=start_center)
    assert len(selections) == 1
    assert selections[0] == QRectF(50.0, 90.0, 301.0, 203.0)
    assert captured_bytes == []

    # Clicking Cancel aborts cleanly
    overlay_cancel = RegionSnipOverlay(pix, QRect(0, 0, 640, 480), mode="record")
    cancel_events: list[str] = []
    cancel_sel: list[object] = []
    overlay_cancel.cancelled.connect(lambda: cancel_events.append("cancelled"))
    overlay_cancel.region_selected.connect(cancel_sel.append)
    QTest.mousePress(overlay_cancel, Qt.MouseButton.LeftButton, pos=QPoint(60, 80))
    QTest.mouseRelease(overlay_cancel, Qt.MouseButton.LeftButton, pos=QPoint(260, 220))
    cancel_center = overlay_cancel._cancel_btn_rect.center().toPoint()
    QTest.mouseClick(overlay_cancel, Qt.MouseButton.LeftButton, pos=cancel_center)
    assert cancel_events == ["cancelled"]
    assert cancel_sel == []

    # Pressing Enter after selecting region also starts recording that region
    overlay_enter = RegionSnipOverlay(pix, QRect(0, 0, 640, 480), mode="record")
    enter_sel: list[object] = []
    overlay_enter.region_selected.connect(enter_sel.append)
    QTest.mousePress(overlay_enter, Qt.MouseButton.LeftButton, pos=QPoint(40, 60))
    QTest.mouseRelease(overlay_enter, Qt.MouseButton.LeftButton, pos=QPoint(240, 210))
    QTest.keyClick(overlay_enter, Qt.Key.Key_Return)
    assert enter_sel == [QRectF(40.0, 60.0, 200.0, 150.0)]

    overlay2 = RegionSnipOverlay(pix, QRect(0, 0, 640, 480), mode="record")
    full_selections: list[object] = []
    overlay2.region_selected.connect(full_selections.append)
    overlay2._emit_full_screen()
    assert full_selections == [None]

    screen = qapp.primaryScreen()
    assert screen is not None
    reg_overlay = RecordingRegionOverlay()
    reg_overlay.show_region(screen, QRectF(80.0, 100.0, 300.0, 200.0))
    assert not reg_overlay.grab().isNull()
    reg_overlay.hide_overlay()

    hud = RecordingHudWidget(lambda: Settings())
    hud.show_recording(screen, anchor_rect=QRectF(80.0, 140.0, 300.0, 200.0))
    assert hud.y() < screen.geometry().y() + 140
    hud.hide_hud()

    # Verify CaptureManager forwards selected region to recorder and shows/hides overlay
    plat = _StubPlatform()
    storage = ClipboardStorage(tmp_path / "rec_mgr")
    settings = Settings(recording_mode="region", capture_dir=str(tmp_path / "caps"))
    watcher = ClipboardWatcher(plat, storage, lambda: settings)
    mgr = CaptureManager(plat, storage, watcher, lambda: settings)
    recorded_calls: list[dict] = []

    def fake_start(scr, out_file, record_audio=False, region=None, reference_size=None):
        recorded_calls.append(
            {
                "out_file": out_file,
                "record_audio": record_audio,
                "region": region,
                "reference_size": reference_size,
            }
        )
        mgr._recorder._recording = True
        mgr._recorder._started_monotonic = time.monotonic()
        return True

    mgr._recorder.start = fake_start  # type: ignore[method-assign]
    try:
        mgr._on_record_region_selected(screen, pix, QRectF(50.0, 90.0, 301.0, 203.0))
        assert len(recorded_calls) == 1
        reg = recorded_calls[0]["region"]
        assert reg is not None
        assert reg.width() % 2 == 0 and reg.height() % 2 == 0
        assert (reg.width(), reg.height()) == (300, 202)
        assert mgr._region_overlay.isVisible()
        assert mgr._hud.isVisible()

        mgr._recorder._recording = False
        mgr._on_recording_stopped("")
        assert not mgr._region_overlay.isVisible()
        assert not mgr._hud.isVisible()
    finally:
        mgr.shutdown()
        storage.close()


class _FakeQtRecorder:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def pause(self) -> None:
        self.calls.append("pause")

    def record(self) -> None:
        self.calls.append("record")

    def stop(self) -> None:
        self.calls.append("stop")

    def deleteLater(self) -> None:
        self.calls.append("deleteLater")


def test_recording_pause_resume_hud_tray_and_wheel(tmp_path: Path) -> None:
    qapp = _ensure_qapp()
    screen = qapp.primaryScreen()
    assert screen is not None

    for theme in ("dark", "light"):
        hud = RecordingHudWidget(lambda t=theme: Settings(theme=t))
        pauses: list[str] = []
        stops: list[str] = []
        hud.pause_clicked.connect(lambda: pauses.append("pause"))
        hud.stop_clicked.connect(lambda: stops.append("stop"))
        hud.show_recording(screen)
        assert not hud.grab().isNull()

        QTest.mouseClick(hud, Qt.MouseButton.LeftButton, pos=hud._pause_rect.center().toPoint())
        assert pauses == ["pause"]
        hud.set_paused(True)
        assert hud._paused is True
        assert not hud.grab().isNull()

        QTest.mouseClick(hud, Qt.MouseButton.LeftButton, pos=hud._pause_rect.center().toPoint())
        assert pauses == ["pause", "pause"]
        QTest.mouseClick(hud, Qt.MouseButton.LeftButton, pos=hud._stop_rect.center().toPoint())
        assert stops == ["stop"]
        hud.hide_hud()

    plat = _StubPlatform()
    storage = ClipboardStorage(tmp_path / "pause_mgr")
    settings = Settings()
    watcher = ClipboardWatcher(plat, storage, lambda: settings)
    mgr = CaptureManager(plat, storage, watcher, lambda: settings)
    paused_signals: list[bool] = []
    mgr.recording_paused_changed.connect(paused_signals.append)

    fake_qt_rec = _FakeQtRecorder()
    try:
        mgr._recorder._recorder = fake_qt_rec
        mgr._recorder._recording = True
        mgr._recorder._started_monotonic = time.monotonic() - 12.0
        mgr._region_overlay.show_region(screen, QRectF(50.0, 50.0, 200.0, 140.0))
        mgr._hud.show_recording(screen)

        QTest.mouseClick(
            mgr._hud,
            Qt.MouseButton.LeftButton,
            pos=mgr._hud._pause_rect.center().toPoint(),
        )
        assert mgr.is_recording_paused is True
        assert fake_qt_rec.calls == ["pause"]
        assert paused_signals == [True]
        assert mgr._hud._paused is True
        assert mgr._region_overlay._paused is True
        frozen_elapsed = mgr.recording_elapsed_seconds
        time.sleep(0.05)
        assert mgr.recording_elapsed_seconds == frozen_elapsed

        QTest.mouseClick(
            mgr._hud,
            Qt.MouseButton.LeftButton,
            pos=mgr._hud._pause_rect.center().toPoint(),
        )
        assert mgr.is_recording_paused is False
        assert fake_qt_rec.calls == ["pause", "record"]
        assert paused_signals == [True, False]
        assert mgr._hud._paused is False
        assert mgr._region_overlay._paused is False
    finally:
        mgr._recorder._recording = False
        mgr._recorder._recorder = None
        mgr.shutdown()
        storage.close()

    tray = ClipWheelTray(lambda: settings, lambda: [])
    assert not tray._pause_recording_action.isVisible()
    tray.set_recording_state(True)
    assert tray._pause_recording_action.isVisible()
    assert tray._pause_recording_action.text() == "Pause Screen Recording"
    tray.set_recording_paused(True)
    assert tray._pause_recording_action.text() == "Resume Screen Recording"
    tray.set_recording_state(False)
    assert not tray._pause_recording_action.isVisible()

    wheel = RadialWheelWidget(lambda: Settings(animation_enabled=False, capture_dock_enabled=True))
    wheel.set_recording_state(True, started_monotonic=time.monotonic() - 15.0)
    wheel.set_recording_paused(True, elapsed_sec=15)
    assert wheel._recording_elapsed_sec() == 15
    wheel.open_at_cursor([], hold_mode=True)
    assert not wheel.grab().isNull()
    wheel.close_wheel()
