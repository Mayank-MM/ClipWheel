"""Screenshot snipping overlay and desktop screen recorder for ClipWheel."""

from __future__ import annotations

from pathlib import Path
import time
from typing import Callable, Optional

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QEventLoop,
    QIODevice,
    QObject,
    QPointF,
    QRect,
    QRectF,
    QStandardPaths,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QScreen,
)
from PySide6.QtWidgets import QWidget

from clipwheel.config import Settings
from clipwheel.platform.base import PlatformBackend
from clipwheel.storage import ClipboardStorage
from clipwheel.watcher import ClipboardWatcher


def format_rec_duration(seconds: float) -> str:
    """Format recording seconds as M:SS."""
    total = max(0, int(seconds))
    mins, secs = divmod(total, 60)
    return f"{mins}:{secs:02d}"


def resolve_capture_dir(kind: str, custom_dir: str = "") -> Path:
    """Return output directory for 'screenshots' or 'recordings'."""
    custom = (custom_dir or "").strip()
    if custom:
        return Path(custom).expanduser()
    if kind == "screenshots":
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
        root = Path(base) if base else (Path.home() / "Pictures")
    else:
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MoviesLocation)
        root = Path(base) if base else (Path.home() / "Videos")
    return root / "ClipWheel"


def unique_capture_path(directory: Path, prefix: str, ext: str) -> Path:
    """Create a collision-free timestamped file path in directory."""
    directory.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
    suffix_ext = ext if ext.startswith(".") else f".{ext}"
    candidate = directory / f"{prefix}_{stamp}{suffix_ext}"
    counter = 1
    while candidate.exists():
        candidate = directory / f"{prefix}_{stamp}_{counter}{suffix_ext}"
        counter += 1
    return candidate


def pixmap_to_png_bytes(pix: QPixmap) -> Optional[bytes]:
    """Encode a QPixmap cleanly as PNG bytes in memory."""
    if pix.isNull():
        return None
    byte_array = QByteArray()
    buf = QBuffer(byte_array)
    if not buf.open(QIODevice.OpenModeFlag.WriteOnly):
        return None
    ok = pix.save(buf, "PNG")
    buf.close()
    if not ok or byte_array.isEmpty():
        return None
    return bytes(byte_array)


class RegionSnipOverlay(QWidget):
    """Fullscreen frozen-frame selector for region or full-screen screenshots."""

    captured = Signal(bytes, int, int)  # png_bytes, width, height
    cancelled = Signal()

    def __init__(self, pixmap: QPixmap, geometry: QRect) -> None:
        super().__init__(None)
        self._pixmap = pixmap
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setGeometry(geometry)

        self._dragging = False
        self._origin = QPointF()
        self._current = QPointF()
        self._finished = False

        pill_w = 430.0
        pill_h = 34.0
        self._toolbar_rect = QRectF((geometry.width() - pill_w) * 0.5, 16.0, pill_w, pill_h)
        self._fullscreen_btn_rect = QRectF(
            self._toolbar_rect.right() - 104.0,
            self._toolbar_rect.top() + 4.0,
            96.0,
            26.0,
        )

    def start(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    def _emit_full_screen(self) -> None:
        if self._finished:
            return
        self._finished = True
        png = pixmap_to_png_bytes(self._pixmap)
        w, h = self._pixmap.width(), self._pixmap.height()
        self.close()
        if png:
            self.captured.emit(png, w, h)
        else:
            self.cancelled.emit()

    def _emit_cropped(self, logical_rect: QRectF) -> None:
        if self._finished:
            return
        self._finished = True
        dpr = self._pixmap.devicePixelRatio() or 1.0
        pw, ph = self._pixmap.width(), self._pixmap.height()
        x0 = max(0, min(pw - 1, int(round(logical_rect.x() * dpr))))
        y0 = max(0, min(ph - 1, int(round(logical_rect.y() * dpr))))
        cw = max(1, min(pw - x0, int(round(logical_rect.width() * dpr))))
        ch = max(1, min(ph - y0, int(round(logical_rect.height() * dpr))))
        cropped = self._pixmap.copy(x0, y0, cw, ch)
        png = pixmap_to_png_bytes(cropped)
        self.close()
        if png:
            self.captured.emit(png, cropped.width(), cropped.height())
        else:
            self.cancelled.emit()

    def _cancel(self) -> None:
        if self._finished:
            return
        self._finished = True
        self.close()
        self.cancelled.emit()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self._cancel()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self._fullscreen_btn_rect.contains(pos):
                self._emit_full_screen()
                event.accept()
                return
            self._dragging = True
            self._origin = pos
            self._current = pos
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self._current = event.position()
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self._current = event.position()
            sel = QRectF(self._origin, self._current).normalized()
            if sel.width() < 6.0 or sel.height() < 6.0:
                self._emit_full_screen()
            else:
                self._emit_cropped(sel)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._emit_full_screen()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.drawPixmap(self.rect(), self._pixmap)

        full_path = QPainterPath()
        full_path.addRect(QRectF(self.rect()))
        sel = QRectF(self._origin, self._current).normalized() if self._dragging else QRectF()

        if sel.width() >= 4.0 and sel.height() >= 4.0:
            hole = QPainterPath()
            hole.addRect(sel)
            painter.fillPath(full_path.subtracted(hole), QColor(6, 10, 18, 120))

            painter.setPen(QPen(QColor(255, 255, 255, 220), 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(sel)
            painter.setPen(QPen(QColor(115, 205, 255), 2.0, Qt.PenStyle.DashLine))
            painter.drawRect(sel)

            dpr = self._pixmap.devicePixelRatio() or 1.0
            dim_text = f"{int(round(sel.width() * dpr))} × {int(round(sel.height() * dpr))} px"
            font = QFont("Segoe UI", 8)
            font.setBold(True)
            painter.setFont(font)
            tw = QFontMetrics(font).horizontalAdvance(dim_text) + 18.0
            ty = sel.top() - 26.0 if sel.top() >= 34.0 else sel.bottom() + 8.0
            tx = max(8.0, min(self.width() - tw - 8.0, sel.left()))
            badge_rect = QRectF(tx, ty, tw, 22.0)
            painter.setPen(QPen(QColor(115, 205, 255, 190), 1.0))
            painter.setBrush(QColor(14, 22, 38, 220))
            painter.drawRoundedRect(badge_rect, 6.0, 6.0)
            painter.setPen(QColor(246, 250, 255))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, dim_text)
        else:
            painter.fillPath(full_path, QColor(6, 10, 18, 62))
            self._paint_toolbar(painter)

    def _paint_toolbar(self, painter: QPainter) -> None:
        painter.setPen(QPen(QColor(255, 255, 255, 115), 1.0))
        painter.setBrush(QColor(14, 22, 38, 222))
        painter.drawRoundedRect(self._toolbar_rect, 12.0, 12.0)

        font = QFont("Segoe UI", 8)
        painter.setFont(font)
        painter.setPen(QColor(235, 244, 255))
        hint_rect = QRectF(
            self._toolbar_rect.left() + 14.0,
            self._toolbar_rect.top(),
            self._fullscreen_btn_rect.left() - self._toolbar_rect.left() - 22.0,
            self._toolbar_rect.height(),
        )
        painter.drawText(
            hint_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "Drag region • Click or Enter: full screen • Esc: cancel",
        )

        painter.setPen(QPen(QColor(115, 205, 255, 210), 1.0))
        painter.setBrush(QColor(56, 138, 225, 175))
        painter.drawRoundedRect(self._fullscreen_btn_rect, 8.0, 8.0)
        bfont = QFont("Segoe UI", 8)
        bfont.setBold(True)
        painter.setFont(bfont)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(self._fullscreen_btn_rect, Qt.AlignmentFlag.AlignCenter, "Full Screen")


class RecordingHudWidget(QWidget):
    """Floating non-activating pill showing elapsed screen recording time + Stop button."""

    stop_clicked = Signal()

    def __init__(
        self,
        get_settings: Callable[[], Settings],
        set_no_activate_fn: Optional[Callable[[int], None]] = None,
        set_exclude_capture_fn: Optional[Callable[[int], bool]] = None,
    ) -> None:
        super().__init__(None)
        self._get_settings = get_settings
        self._set_no_activate_fn = set_no_activate_fn
        self._set_exclude_capture_fn = set_exclude_capture_fn
        self._flags_applied = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)

        self._elapsed_sec = 0
        self._pulse_on = True
        self._stop_hovered = False
        self._drag_offset: Optional[QPointF] = None

        self.resize(176, 34)
        self._stop_rect = QRectF(108.0, 5.0, 62.0, 24.0)

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(550)
        self._pulse_timer.timeout.connect(self._on_pulse)

    def show_recording(self, screen: Optional[QScreen] = None) -> None:
        self._elapsed_sec = 0
        self._pulse_on = True
        target = screen or QGuiApplication.primaryScreen()
        if target is not None:
            geom = target.availableGeometry()
            x = geom.x() + (geom.width() - self.width()) // 2
            y = geom.y() + 12
            self.move(x, y)
        self.show()
        self.raise_()
        if not self._flags_applied:
            win_id = int(self.winId())
            if self._set_no_activate_fn is not None:
                self._set_no_activate_fn(win_id)
            if self._set_exclude_capture_fn is not None:
                self._set_exclude_capture_fn(win_id)
            self._flags_applied = True
        self._pulse_timer.start()
        self.update()

    def set_elapsed(self, seconds: int) -> None:
        self._elapsed_sec = max(0, int(seconds))
        self.update()

    def hide_hud(self) -> None:
        self._pulse_timer.stop()
        self._drag_offset = None
        self._stop_hovered = False
        self.hide()

    def _on_pulse(self) -> None:
        self._pulse_on = not self._pulse_on
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self._stop_rect.contains(pos):
                self.stop_clicked.emit()
            else:
                self._drag_offset = event.globalPosition() - QPointF(self.pos())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        hovered = self._stop_rect.contains(pos)
        if hovered != self._stop_hovered:
            self._stop_hovered = hovered
            self.setCursor(Qt.CursorShape.PointingHandCursor if hovered else Qt.CursorShape.SizeAllCursor)
            self.update()
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            new_pos = event.globalPosition() - self._drag_offset
            self.move(int(new_pos.x()), int(new_pos.y()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = None
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event: object) -> None:
        dark = self._get_settings().theme == "dark"
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        outer = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        bg = QColor(18, 22, 34, 224) if dark else QColor(246, 250, 255, 238)
        border = QColor(240, 82, 92, 185)
        painter.setBrush(bg)
        painter.setPen(QPen(border, 1.2))
        painter.drawRoundedRect(outer, 16.0, 16.0)

        dot_col = QColor(245, 72, 86, 255 if self._pulse_on else 105)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot_col)
        painter.drawEllipse(QRectF(12.0, 12.5, 9.0, 9.0))

        tfont = QFont("Segoe UI", 9)
        tfont.setBold(True)
        painter.setFont(tfont)
        painter.setPen(QColor(246, 250, 255) if dark else QColor(18, 24, 38))
        painter.drawText(
            QRectF(26.0, 0.0, 76.0, float(self.height())),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            f"REC {format_rec_duration(self._elapsed_sec)}",
        )

        btn_bg = QColor(224, 62, 74, 235 if self._stop_hovered else 195)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(btn_bg)
        painter.drawRoundedRect(self._stop_rect, 11.0, 11.0)

        painter.setBrush(QColor(255, 255, 255))
        painter.drawRoundedRect(QRectF(self._stop_rect.left() + 10.0, self._stop_rect.center().y() - 4.0, 8.0, 8.0), 1.5, 1.5)

        bfont = QFont("Segoe UI", 8)
        bfont.setBold(True)
        painter.setFont(bfont)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(
            QRectF(self._stop_rect.left() + 21.0, self._stop_rect.top(), self._stop_rect.width() - 24.0, self._stop_rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "Stop",
        )


class ScreenRecorder(QObject):
    """Wraps PySide6 QtMultimedia QScreenCapture + QMediaRecorder into MP4."""

    started = Signal(str)  # output path
    stopped = Signal(str)  # output path
    error = Signal(str)
    elapsed_changed = Signal(int)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._session = None
        self._capture = None
        self._recorder = None
        self._audio_input = None
        self._output_path: Optional[Path] = None
        self._started_monotonic: float = 0.0
        self._recording = False
        self._stopping = False

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(500)
        self._tick_timer.timeout.connect(self._on_tick)

        self._stop_fallback = QTimer(self)
        self._stop_fallback.setSingleShot(True)
        self._stop_fallback.timeout.connect(self._finalize_stop)

    @property
    def is_recording(self) -> bool:
        return self._recording

    @property
    def started_monotonic(self) -> float:
        return self._started_monotonic

    @property
    def elapsed_seconds(self) -> int:
        if not self._recording or self._started_monotonic <= 0:
            return 0
        return max(0, int(time.monotonic() - self._started_monotonic))

    def start(self, screen: QScreen, output_path: Path, record_audio: bool = False) -> bool:
        if self._recording or self._stopping:
            return False

        try:
            from PySide6.QtMultimedia import (
                QAudioInput,
                QMediaCaptureSession,
                QMediaDevices,
                QMediaFormat,
                QMediaRecorder,
                QScreenCapture,
            )
        except Exception as exc:
            self.error.emit(f"Screen recording unavailable: {exc}")
            return False

        output_path.parent.mkdir(parents=True, exist_ok=True)
        session = QMediaCaptureSession(self)
        cap = QScreenCapture(self)
        cap.setScreen(screen)
        recorder = QMediaRecorder(self)

        fmt = QMediaFormat(QMediaFormat.FileFormat.MPEG4)
        fmt.setVideoCodec(QMediaFormat.VideoCodec.H264)
        recorder.setMediaFormat(fmt)
        recorder.setQuality(QMediaRecorder.Quality.HighQuality)
        recorder.setVideoFrameRate(30.0)
        recorder.setOutputLocation(QUrl.fromLocalFile(str(output_path)))

        session.setScreenCapture(cap)
        if record_audio:
            default_in = QMediaDevices.defaultAudioInput()
            if not default_in.isNull():
                audio = QAudioInput(default_in, self)
                session.setAudioInput(audio)
                self._audio_input = audio
        session.setRecorder(recorder)

        recorder.recorderStateChanged.connect(self._on_recorder_state)
        recorder.errorOccurred.connect(self._on_recorder_error)
        cap.errorOccurred.connect(self._on_capture_error)

        self._session = session
        self._capture = cap
        self._recorder = recorder
        self._output_path = output_path
        self._started_monotonic = time.monotonic()
        self._recording = True
        self._stopping = False

        cap.start()
        recorder.record()
        self._tick_timer.start()
        self.started.emit(str(output_path))
        return True

    def stop(self) -> None:
        if not self._recording or self._stopping:
            return
        self._stopping = True
        self._tick_timer.stop()
        if self._recorder is not None:
            try:
                self._recorder.stop()
            except Exception:
                self._finalize_stop()
                return
            self._stop_fallback.start(2500)
        else:
            self._finalize_stop()

    def force_shutdown_wait(self, timeout_ms: int = 800) -> None:
        """Stop active recording cleanly before application shutdown."""
        if not self._recording:
            return
        loop = QEventLoop()
        self.stopped.connect(loop.quit)
        QTimer.singleShot(timeout_ms, loop.quit)
        self.stop()
        if self._recording or self._stopping:
            loop.exec()
        if self._recording or self._stopping:
            self._finalize_stop()

    def _on_tick(self) -> None:
        if self._recording:
            self.elapsed_changed.emit(self.elapsed_seconds)

    def _on_recorder_state(self, state: object) -> None:
        # StoppedState == 0 in QMediaRecorder.RecorderState
        if self._stopping and int(getattr(state, "value", state)) == 0:
            self._finalize_stop()

    def _on_recorder_error(self, _err: object, msg: str) -> None:
        text = msg or "Recording encoder error"
        self._cleanup_after_error()
        self.error.emit(text)

    def _on_capture_error(self, _err: object, msg: str) -> None:
        text = msg or "Screen capture failed"
        self._cleanup_after_error()
        self.error.emit(text)

    def _cleanup_after_error(self) -> None:
        path = self._output_path
        self._teardown()
        if path is not None and path.exists() and path.stat().st_size == 0:
            path.unlink(missing_ok=True)

    def _finalize_stop(self) -> None:
        if not self._recording and not self._stopping:
            return
        saved = str(self._output_path) if self._output_path else ""
        path = self._output_path
        self._teardown()
        if path is not None and path.exists() and path.stat().st_size == 0:
            path.unlink(missing_ok=True)
            saved = ""
        self.stopped.emit(saved)

    def _teardown(self) -> None:
        self._stop_fallback.stop()
        self._tick_timer.stop()
        self._recording = False
        self._stopping = False
        self._started_monotonic = 0.0
        if self._capture is not None:
            try:
                self._capture.stop()
            except Exception:
                pass
            self._capture.deleteLater()
            self._capture = None
        if self._recorder is not None:
            self._recorder.deleteLater()
            self._recorder = None
        if self._audio_input is not None:
            self._audio_input.deleteLater()
            self._audio_input = None
        if self._session is not None:
            self._session.deleteLater()
            self._session = None
        self._output_path = None


class CaptureManager(QObject):
    """Orchestrates screenshots (clipboard + PNG) and screen recording toggle."""

    screenshot_saved = Signal(object, str)  # ClipItem, saved_path_or_empty
    recording_state_changed = Signal(bool, float)  # is_recording, started_monotonic
    notice = Signal(str)

    def __init__(
        self,
        platform: PlatformBackend,
        storage: ClipboardStorage,
        watcher: ClipboardWatcher,
        get_settings: Callable[[], Settings],
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._platform = platform
        self._storage = storage
        self._watcher = watcher
        self._get_settings = get_settings

        self._recorder = ScreenRecorder(self)
        self._hud = RecordingHudWidget(
            get_settings=get_settings,
            set_no_activate_fn=platform.set_window_no_activate,
            set_exclude_capture_fn=platform.set_window_exclude_from_capture,
        )
        self._snip_overlay: Optional[RegionSnipOverlay] = None
        self._pending_screen: Optional[QScreen] = None

        self._hud.stop_clicked.connect(self.stop_recording)
        self._recorder.started.connect(self._on_recording_started)
        self._recorder.stopped.connect(self._on_recording_stopped)
        self._recorder.error.connect(self._on_recording_error)
        self._recorder.elapsed_changed.connect(self._hud.set_elapsed)

    @property
    def is_recording(self) -> bool:
        return self._recorder.is_recording

    @property
    def recording_started_monotonic(self) -> float:
        return self._recorder.started_monotonic

    @property
    def recording_elapsed_seconds(self) -> int:
        return self._recorder.elapsed_seconds

    def request_screenshot(self, screen: Optional[QScreen] = None) -> None:
        self._pending_screen = screen or QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        # Allow wheel overlay DWM frame to vanish cleanly before pixel capture.
        QTimer.singleShot(115, self._perform_screenshot)

    def toggle_recording(self, screen: Optional[QScreen] = None) -> None:
        if self._recorder.is_recording:
            self.stop_recording()
            return
        self._pending_screen = screen or QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        QTimer.singleShot(115, self._start_recording)

    def stop_recording(self) -> None:
        self._recorder.stop()

    def shutdown(self) -> None:
        if self._snip_overlay is not None:
            self._snip_overlay.close()
            self._snip_overlay = None
        self._hud.hide_hud()
        self._recorder.force_shutdown_wait()

    def _perform_screenshot(self) -> None:
        screen = self._pending_screen or QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        self._pending_screen = None
        if screen is None:
            self.notice.emit("No screen available for screenshot.")
            return

        pix = screen.grabWindow(0)
        if pix.isNull():
            self.notice.emit("Screenshot failed.")
            return

        settings = self._get_settings()
        if settings.screenshot_mode == "fullscreen":
            png = pixmap_to_png_bytes(pix)
            if png:
                self._finalize_screenshot(png)
            return

        overlay = RegionSnipOverlay(pix, screen.geometry())
        self._snip_overlay = overlay
        overlay.captured.connect(lambda png, _w, _h: self._on_snip_captured(png))
        overlay.cancelled.connect(self._on_snip_cancelled)
        overlay.start()

    def _on_snip_captured(self, png_bytes: bytes) -> None:
        self._snip_overlay = None
        self._finalize_screenshot(png_bytes)

    def _on_snip_cancelled(self) -> None:
        self._snip_overlay = None

    def _finalize_screenshot(self, png_bytes: bytes) -> None:
        settings = self._get_settings()
        self._watcher.suppress_for(0.6)
        self._platform.write_clipboard(image_png_bytes=png_bytes)
        item = self._storage.add_image(
            png_bytes,
            source_app="ClipWheel",
            max_history=settings.max_history,
        )

        saved_path = ""
        if settings.save_captures_to_disk:
            try:
                out_dir = resolve_capture_dir("screenshots", settings.capture_dir)
                file_path = unique_capture_path(out_dir, "ClipWheel", "png")
                file_path.write_bytes(png_bytes)
                saved_path = str(file_path)
            except OSError:
                saved_path = ""

        self.screenshot_saved.emit(item, saved_path)

    def _start_recording(self) -> None:
        if self._recorder.is_recording:
            return
        screen = self._pending_screen or QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        self._pending_screen = None
        if screen is None:
            self.notice.emit("No screen available for recording.")
            return

        settings = self._get_settings()
        out_dir = resolve_capture_dir("recordings", settings.capture_dir)
        out_file = unique_capture_path(out_dir, "ClipWheel", "mp4")
        if self._recorder.start(screen, out_file, record_audio=settings.record_audio):
            self._hud.show_recording(screen)

    def _on_recording_started(self, _path: str) -> None:
        self.recording_state_changed.emit(True, self._recorder.started_monotonic)

    def _on_recording_stopped(self, saved_path: str) -> None:
        self._hud.hide_hud()
        self.recording_state_changed.emit(False, 0.0)
        if saved_path:
            name = Path(saved_path).name
            self.notice.emit(f"Screen recording saved: {name}")
        else:
            self.notice.emit("Screen recording stopped.")

    def _on_recording_error(self, msg: str) -> None:
        self._hud.hide_hud()
        self.recording_state_changed.emit(False, 0.0)
        self.notice.emit(msg)
