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
    QSize,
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
    QImage,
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


def normalize_even_crop_rect(
    logical_rect: QRectF,
    dpr: float,
    max_w: int,
    max_h: int,
    min_side: int = 16,
) -> QRect:
    """Convert logical selection rect to clamped, even-sized physical pixel QRect."""
    scale = dpr if dpr > 0 else 1.0
    bound_w = max(2, int(max_w))
    bound_h = max(2, int(max_h))

    x0 = max(0, min(bound_w - 2, int(round(logical_rect.x() * scale))))
    y0 = max(0, min(bound_h - 2, int(round(logical_rect.y() * scale))))
    x1 = max(x0 + 2, min(bound_w, int(round(logical_rect.right() * scale))))
    y1 = max(y0 + 2, min(bound_h, int(round(logical_rect.bottom() * scale))))

    w = x1 - x0
    h = y1 - y0

    eff_min_w = max(2, min(min_side, bound_w - (bound_w % 2)))
    eff_min_h = max(2, min(min_side, bound_h - (bound_h % 2)))
    if w < eff_min_w:
        w = eff_min_w
    if h < eff_min_h:
        h = eff_min_h

    w = max(2, w - (w % 2))
    h = max(2, h - (h % 2))
    if w > bound_w:
        w = max(2, bound_w - (bound_w % 2))
    if h > bound_h:
        h = max(2, bound_h - (bound_h % 2))

    x0 = max(0, min(x0, bound_w - w))
    y0 = max(0, min(y0, bound_h - h))
    return QRect(x0, y0, w, h)


def crop_video_frame_to_argb32(
    frame: object,
    crop_rect: QRect,
    reference_size: Optional[QSize] = None,
) -> Optional[QImage]:
    """Extract `crop_rect` from a QVideoFrame as an ARGB32 QImage."""
    from PySide6.QtMultimedia import QVideoFrame, QVideoFrameFormat

    if not frame.isValid():
        return None
    fw, fh = int(frame.width()), int(frame.height())
    if fw <= 0 or fh <= 0:
        return None

    cw, ch = crop_rect.width(), crop_rect.height()
    if cw <= 0 or ch <= 0:
        return None

    if (
        reference_size is not None
        and reference_size.isValid()
        and (reference_size.width() != fw or reference_size.height() != fh)
    ):
        sx = fw / float(max(1, reference_size.width()))
        sy = fh / float(max(1, reference_size.height()))
        rx = int(round(crop_rect.x() * sx))
        ry = int(round(crop_rect.y() * sy))
        rw = min(fw, max(2, int(round(cw * sx))))
        rh = min(fh, max(2, int(round(ch * sy))))
        src_rect = QRect(max(0, min(rx, fw - rw)), max(0, min(ry, fh - rh)), rw, rh)
    else:
        rw = min(cw, fw)
        rh = min(ch, fh)
        src_rect = QRect(
            max(0, min(crop_rect.x(), fw - rw)),
            max(0, min(crop_rect.y(), fh - rh)),
            rw,
            rh,
        )

    cropped: Optional[QImage] = None
    img_fmt = QVideoFrameFormat.imageFormatFromPixelFormat(frame.pixelFormat())
    if (
        img_fmt != QImage.Format.Format_Invalid
        and frame.planeCount() == 1
        and frame.map(QVideoFrame.MapMode.ReadOnly)
    ):
        try:
            view = QImage(
                frame.bits(0),
                fw,
                fh,
                frame.bytesPerLine(0),
                img_fmt,
            )
            cropped = view.copy(src_rect)
            del view
        finally:
            frame.unmap()
    else:
        img = frame.toImage()
        if not img.isNull():
            cropped = img.copy(src_rect)

    if cropped is None or cropped.isNull():
        return None

    if cropped.size() != crop_rect.size():
        cropped = cropped.scaled(
            crop_rect.size(),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    if cropped.format() != QImage.Format.Format_ARGB32:
        cropped = cropped.convertToFormat(QImage.Format.Format_ARGB32)
    return cropped


class RegionSnipOverlay(QWidget):
    """Fullscreen frozen-frame selector for region or full-screen capture."""

    captured = Signal(bytes, int, int)  # png_bytes, width, height
    region_selected = Signal(object)  # QRectF (logical) or None for full screen
    cancelled = Signal()

    def __init__(self, pixmap: QPixmap, geometry: QRect, mode: str = "screenshot") -> None:
        super().__init__(None)
        self._pixmap = pixmap
        self._mode = mode if mode in ("screenshot", "record") else "screenshot"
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
        self._selected_rect = QRectF()
        self._prev_selected_rect = QRectF()
        self._action_bar_rect = QRectF()
        self._start_btn_rect = QRectF()
        self._cancel_btn_rect = QRectF()
        self._hovered_btn: Optional[str] = None
        self._finished = False

        pill_w = min(460.0, max(260.0, float(geometry.width()) - 24.0))
        pill_h = 34.0
        self._toolbar_rect = QRectF((geometry.width() - pill_w) * 0.5, 16.0, pill_w, pill_h)
        self._fullscreen_btn_rect = QRectF(
            self._toolbar_rect.right() - 104.0,
            self._toolbar_rect.top() + 4.0,
            96.0,
            26.0,
        )

    def _update_action_bar_geometry(self) -> None:
        if self._mode != "record" or self._selected_rect.isEmpty():
            self._action_bar_rect = QRectF()
            self._start_btn_rect = QRectF()
            self._cancel_btn_rect = QRectF()
            return
        sel = self._selected_rect
        bar_w = 176.0
        bar_h = 38.0
        bx = max(8.0, min(float(self.width()) - bar_w - 8.0, sel.center().x() - bar_w * 0.5))
        if sel.bottom() + 10.0 + bar_h <= float(self.height()) - 8.0:
            by = sel.bottom() + 10.0
        elif sel.top() - bar_h - 10.0 >= 8.0:
            by = sel.top() - bar_h - 10.0
        else:
            by = max(8.0, min(float(self.height()) - bar_h - 8.0, sel.bottom() - bar_h - 8.0))
        self._action_bar_rect = QRectF(bx, by, bar_w, bar_h)
        self._start_btn_rect = QRectF(bx + 6.0, by + 6.0, 88.0, 26.0)
        self._cancel_btn_rect = QRectF(bx + 100.0, by + 6.0, 70.0, 26.0)

    def _hit_test_button(self, pos: QPointF) -> Optional[str]:
        if not self._dragging and self._mode == "record" and not self._selected_rect.isEmpty():
            if self._start_btn_rect.contains(pos):
                return "start"
            if self._cancel_btn_rect.contains(pos):
                return "cancel"
        if not self._dragging and self._selected_rect.isEmpty() and self._fullscreen_btn_rect.contains(pos):
            return "fullscreen"
        return None

    def start(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    def _emit_full_screen(self) -> None:
        if self._finished:
            return
        self._finished = True
        if self._mode == "record":
            self.close()
            self.region_selected.emit(None)
            return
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
        if self._mode == "record":
            self.close()
            self.region_selected.emit(QRectF(logical_rect))
            return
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
            hit = self._hit_test_button(pos)
            if hit == "start":
                self._emit_cropped(self._selected_rect)
                event.accept()
                return
            if hit == "cancel":
                self._cancel()
                event.accept()
                return
            if hit == "fullscreen":
                self._emit_full_screen()
                event.accept()
                return
            self._prev_selected_rect = QRectF(self._selected_rect)
            self._selected_rect = QRectF()
            self._update_action_bar_geometry()
            self._hovered_btn = None
            self.setCursor(Qt.CursorShape.CrossCursor)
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
        hit = self._hit_test_button(event.position())
        if hit != self._hovered_btn:
            self._hovered_btn = hit
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if hit is not None else Qt.CursorShape.CrossCursor
            )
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
                if self._mode == "record" and not self._prev_selected_rect.isEmpty():
                    self._selected_rect = QRectF(self._prev_selected_rect)
                    self._prev_selected_rect = QRectF()
                    self._update_action_bar_geometry()
                    self.update()
                else:
                    self._emit_full_screen()
            elif self._mode == "record":
                self._selected_rect = sel
                self._prev_selected_rect = QRectF()
                self._update_action_bar_geometry()
                hit = self._hit_test_button(event.position())
                self._hovered_btn = hit
                self.setCursor(
                    Qt.CursorShape.PointingHandCursor
                    if hit is not None
                    else Qt.CursorShape.CrossCursor
                )
                self.update()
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
            if self._mode == "record" and not self._selected_rect.isEmpty():
                self._emit_cropped(self._selected_rect)
            else:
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
        if self._dragging:
            sel = QRectF(self._origin, self._current).normalized()
        else:
            sel = self._selected_rect

        if sel.width() >= 4.0 and sel.height() >= 4.0:
            accent = QColor(245, 78, 92) if self._mode == "record" else QColor(115, 205, 255)
            accent_border = QColor(245, 78, 92, 205) if self._mode == "record" else QColor(115, 205, 255, 190)

            hole = QPainterPath()
            hole.addRect(sel)
            painter.fillPath(full_path.subtracted(hole), QColor(6, 10, 18, 120))

            painter.setPen(QPen(QColor(255, 255, 255, 220), 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(sel)
            painter.setPen(QPen(accent, 2.0, Qt.PenStyle.DashLine))
            painter.drawRect(sel)

            dpr = self._pixmap.devicePixelRatio() or 1.0
            if self._mode == "record":
                norm = normalize_even_crop_rect(sel, dpr, self._pixmap.width(), self._pixmap.height())
                dim_text = f"REC • {norm.width()} × {norm.height()} px"
            else:
                dim_text = f"{int(round(sel.width() * dpr))} × {int(round(sel.height() * dpr))} px"
            font = QFont("Segoe UI", 8)
            font.setBold(True)
            painter.setFont(font)
            tw = QFontMetrics(font).horizontalAdvance(dim_text) + 18.0
            show_bar = self._mode == "record" and not self._dragging and not self._selected_rect.isEmpty()
            if sel.top() >= 34.0 and (not show_bar or self._action_bar_rect.top() >= sel.bottom()):
                ty = sel.top() - 26.0
            elif not show_bar and sel.bottom() + 30.0 <= float(self.height()):
                ty = sel.bottom() + 8.0
            else:
                ty = sel.top() + 8.0
            tx = max(8.0, min(self.width() - tw - 8.0, sel.left()))
            badge_rect = QRectF(tx, ty, tw, 22.0)
            painter.setPen(QPen(accent_border, 1.0))
            painter.setBrush(QColor(14, 22, 38, 220))
            painter.drawRoundedRect(badge_rect, 6.0, 6.0)
            painter.setPen(QColor(246, 250, 255))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, dim_text)

            if show_bar:
                self._paint_record_action_bar(painter)
        else:
            painter.fillPath(full_path, QColor(6, 10, 18, 62))
            self._paint_toolbar(painter)

    def _paint_record_action_bar(self, painter: QPainter) -> None:
        painter.setPen(QPen(QColor(255, 255, 255, 115), 1.0))
        painter.setBrush(QColor(14, 22, 38, 232))
        painter.drawRoundedRect(self._action_bar_rect, 11.0, 11.0)

        start_hovered = self._hovered_btn == "start"
        painter.setPen(QPen(QColor(255, 145, 155, 225 if start_hovered else 170), 1.0))
        painter.setBrush(QColor(232, 62, 78, 245 if start_hovered else 210))
        painter.drawRoundedRect(self._start_btn_rect, 8.0, 8.0)

        bfont = QFont("Segoe UI", 8)
        bfont.setBold(True)
        painter.setFont(bfont)
        text_w = QFontMetrics(bfont).horizontalAdvance("Start")
        dot_d = 8.0
        gap = 6.0
        content_left = self._start_btn_rect.center().x() - (dot_d + gap + text_w) * 0.5

        # Record dot inside Start button
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255))
        painter.drawEllipse(
            QPointF(content_left + dot_d * 0.5, self._start_btn_rect.center().y()),
            dot_d * 0.5,
            dot_d * 0.5,
        )

        painter.setPen(QColor(255, 255, 255))
        painter.drawText(
            QRectF(
                content_left + dot_d + gap,
                self._start_btn_rect.top(),
                float(text_w + 4),
                self._start_btn_rect.height(),
            ),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "Start",
        )

        cancel_hovered = self._hovered_btn == "cancel"
        painter.setPen(QPen(QColor(255, 255, 255, 110 if cancel_hovered else 70), 1.0))
        painter.setBrush(QColor(46, 58, 82, 220 if cancel_hovered else 165))
        painter.drawRoundedRect(self._cancel_btn_rect, 8.0, 8.0)
        cfont = QFont("Segoe UI", 8)
        cfont.setWeight(QFont.Weight.DemiBold)
        painter.setFont(cfont)
        painter.setPen(QColor(235, 242, 252))
        painter.drawText(self._cancel_btn_rect, Qt.AlignmentFlag.AlignCenter, "Cancel")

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
        hint_text = (
            "Drag region to record • Click or Enter: full screen • Esc: cancel"
            if self._mode == "record"
            else "Drag region • Click or Enter: full screen • Esc: cancel"
        )
        painter.drawText(
            hint_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            hint_text,
        )

        btn_border = QColor(245, 78, 92, 220) if self._mode == "record" else QColor(115, 205, 255, 210)
        btn_fill = QColor(210, 56, 70, 185) if self._mode == "record" else QColor(56, 138, 225, 175)
        painter.setPen(QPen(btn_border, 1.0))
        painter.setBrush(btn_fill)
        painter.drawRoundedRect(self._fullscreen_btn_rect, 8.0, 8.0)
        bfont = QFont("Segoe UI", 8)
        bfont.setBold(True)
        painter.setFont(bfont)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(self._fullscreen_btn_rect, Qt.AlignmentFlag.AlignCenter, "Full Screen")


class RecordingRegionOverlay(QWidget):
    """Click-through, capture-excluded border frame marking an active recording region."""

    def __init__(
        self,
        set_click_through_fn: Optional[Callable[[int], None]] = None,
        set_exclude_capture_fn: Optional[Callable[[int], bool]] = None,
    ) -> None:
        super().__init__(None)
        self._set_click_through_fn = set_click_through_fn
        self._set_exclude_capture_fn = set_exclude_capture_fn
        self._flags_applied = False
        self._region = QRectF()
        self._paused = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def show_region(self, screen: QScreen, logical_rect: QRectF) -> None:
        self._region = QRectF(logical_rect)
        self._paused = False
        self.setGeometry(screen.geometry())
        self.show()
        self.raise_()
        if not self._flags_applied:
            win_id = int(self.winId())
            if self._set_click_through_fn is not None:
                self._set_click_through_fn(win_id)
            if self._set_exclude_capture_fn is not None:
                self._set_exclude_capture_fn(win_id)
            self._flags_applied = True
        self.update()

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        if self.isVisible():
            self.update()

    def hide_overlay(self) -> None:
        self._region = QRectF()
        self._paused = False
        self.hide()

    def paintEvent(self, event: object) -> None:
        if self._region.isEmpty():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # Draw border outside the cropped region so it never leaks into video frames.
        frame = self._region.adjusted(-2.5, -2.5, 2.5, 2.5)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 190), 1.0))
        painter.drawRect(frame.adjusted(-1.0, -1.0, 1.0, 1.0))
        dash_col = QColor(245, 182, 56, 235) if self._paused else QColor(245, 72, 86, 235)
        painter.setPen(QPen(dash_col, 2.0, Qt.PenStyle.DashLine))
        painter.drawRect(frame)


class RecordingHudWidget(QWidget):
    """Floating non-activating pill showing elapsed recording time + Pause/Stop buttons."""

    pause_clicked = Signal()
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
        self._paused = False
        self._pulse_on = True
        self._pause_hovered = False
        self._stop_hovered = False
        self._drag_offset: Optional[QPointF] = None

        self.resize(274, 34)
        self._pause_rect = QRectF(122.0, 5.0, 78.0, 24.0)
        self._stop_rect = QRectF(206.0, 5.0, 62.0, 24.0)

        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(550)
        self._pulse_timer.timeout.connect(self._on_pulse)

    def show_recording(
        self,
        screen: Optional[QScreen] = None,
        anchor_rect: Optional[QRectF] = None,
    ) -> None:
        self._elapsed_sec = 0
        self._paused = False
        self._pulse_on = True
        target = screen or QGuiApplication.primaryScreen()
        if target is not None:
            geom = target.availableGeometry()
            x = geom.x() + (geom.width() - self.width()) // 2
            y = geom.y() + 12
            if anchor_rect is not None and not anchor_rect.isEmpty():
                s_geom = target.geometry()
                g_anchor = anchor_rect.translated(float(s_geom.x()), float(s_geom.y()))
                cand_x = int(round(g_anchor.center().x() - self.width() * 0.5))
                x = max(geom.left() + 8, min(geom.right() - self.width() - 8, cand_x))
                above_y = int(round(g_anchor.top() - self.height() - 10))
                below_y = int(round(g_anchor.bottom() + 10))
                if above_y >= geom.top() + 8:
                    y = above_y
                elif below_y + self.height() <= geom.bottom() - 8:
                    y = below_y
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

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        if self._paused:
            self._pulse_timer.stop()
            self._pulse_on = True
        elif self.isVisible():
            self._pulse_timer.start()
        self.update()

    def hide_hud(self) -> None:
        self._pulse_timer.stop()
        self._drag_offset = None
        self._paused = False
        self._pause_hovered = False
        self._stop_hovered = False
        self.hide()

    def _on_pulse(self) -> None:
        self._pulse_on = not self._pulse_on
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self._pause_rect.contains(pos):
                self.pause_clicked.emit()
            elif self._stop_rect.contains(pos):
                self.stop_clicked.emit()
            else:
                self._drag_offset = event.globalPosition() - QPointF(self.pos())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        pause_hov = self._pause_rect.contains(pos)
        stop_hov = self._stop_rect.contains(pos)
        if pause_hov != self._pause_hovered or stop_hov != self._stop_hovered:
            self._pause_hovered = pause_hov
            self._stop_hovered = stop_hov
            self.setCursor(
                Qt.CursorShape.PointingHandCursor
                if (pause_hov or stop_hov)
                else Qt.CursorShape.SizeAllCursor
            )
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
        border = QColor(245, 182, 56, 195) if self._paused else QColor(240, 82, 92, 185)
        painter.setBrush(bg)
        painter.setPen(QPen(border, 1.2))
        painter.drawRoundedRect(outer, 16.0, 16.0)

        if self._paused:
            dot_col = QColor(245, 182, 56, 255)
        else:
            dot_col = QColor(245, 72, 86, 255 if self._pulse_on else 105)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot_col)
        painter.drawEllipse(QRectF(12.0, 12.5, 9.0, 9.0))

        tfont = QFont("Segoe UI", 9)
        tfont.setBold(True)
        painter.setFont(tfont)
        painter.setPen(QColor(246, 250, 255) if dark else QColor(18, 24, 38))
        status_prefix = "PAUSED" if self._paused else "REC"
        painter.drawText(
            QRectF(26.0, 0.0, 92.0, float(self.height())),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            f"{status_prefix} {format_rec_duration(self._elapsed_sec)}",
        )

        # Pause / Resume button
        if self._paused:
            pause_bg = QColor(46, 132, 238, 240 if self._pause_hovered else 205)
            pause_fg = QColor(255, 255, 255)
        else:
            pause_bg = (
                QColor(68, 82, 108, 235 if self._pause_hovered else 190)
                if dark
                else QColor(214, 224, 240, 245 if self._pause_hovered else 215)
            )
            pause_fg = QColor(255, 255, 255) if dark else QColor(22, 32, 48)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(pause_bg)
        painter.drawRoundedRect(self._pause_rect, 11.0, 11.0)

        painter.setBrush(pause_fg)
        if self._paused:
            cy = self._pause_rect.center().y()
            px = self._pause_rect.left() + 10.0
            tri = QPainterPath()
            tri.moveTo(px, cy - 4.2)
            tri.lineTo(px + 7.2, cy)
            tri.lineTo(px, cy + 4.2)
            tri.closeSubpath()
            painter.drawPath(tri)
            pause_label = "Resume"
        else:
            cy = self._pause_rect.center().y()
            px = self._pause_rect.left() + 11.0
            painter.drawRoundedRect(QRectF(px, cy - 4.0, 2.5, 8.0), 0.8, 0.8)
            painter.drawRoundedRect(QRectF(px + 4.5, cy - 4.0, 2.5, 8.0), 0.8, 0.8)
            pause_label = "Pause"

        bfont = QFont("Segoe UI", 8)
        bfont.setBold(True)
        painter.setFont(bfont)
        painter.setPen(pause_fg)
        painter.drawText(
            QRectF(
                self._pause_rect.left() + 21.0,
                self._pause_rect.top(),
                self._pause_rect.width() - 24.0,
                self._pause_rect.height(),
            ),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            pause_label,
        )

        # Stop button
        btn_bg = QColor(224, 62, 74, 235 if self._stop_hovered else 195)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(btn_bg)
        painter.drawRoundedRect(self._stop_rect, 11.0, 11.0)

        painter.setBrush(QColor(255, 255, 255))
        painter.drawRoundedRect(
            QRectF(self._stop_rect.left() + 10.0, self._stop_rect.center().y() - 4.0, 8.0, 8.0),
            1.5,
            1.5,
        )

        painter.setFont(bfont)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(
            QRectF(
                self._stop_rect.left() + 21.0,
                self._stop_rect.top(),
                self._stop_rect.width() - 24.0,
                self._stop_rect.height(),
            ),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "Stop",
        )


class ScreenRecorder(QObject):
    """Wraps PySide6 QtMultimedia QScreenCapture + QMediaRecorder into MP4."""

    started = Signal(str)  # output path
    stopped = Signal(str)  # output path
    paused_changed = Signal(bool)
    error = Signal(str)
    elapsed_changed = Signal(int)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._session = None
        self._source_session = None
        self._capture = None
        self._video_sink = None
        self._video_input = None
        self._recorder = None
        self._audio_input = None
        self._output_path: Optional[Path] = None
        self._crop_rect: Optional[QRect] = None
        self._reference_size: Optional[QSize] = None
        self._pending_frame = None
        self._started_monotonic: float = 0.0
        self._pause_started_monotonic: float = 0.0
        self._paused_total_sec: float = 0.0
        self._recording = False
        self._paused = False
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
    def is_paused(self) -> bool:
        return self._paused

    @property
    def started_monotonic(self) -> float:
        return self._started_monotonic

    @property
    def elapsed_seconds(self) -> int:
        if not self._recording or self._started_monotonic <= 0:
            return 0
        end_t = self._pause_started_monotonic if self._paused else time.monotonic()
        return max(0, int(end_t - self._started_monotonic - self._paused_total_sec))

    def start(
        self,
        screen: QScreen,
        output_path: Path,
        record_audio: bool = False,
        region: Optional[QRect] = None,
        reference_size: Optional[QSize] = None,
    ) -> bool:
        if self._recording or self._stopping:
            return False

        try:
            from PySide6 import QtMultimedia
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

        crop_rect: Optional[QRect] = None
        if region is not None and not region.isEmpty():
            if not (hasattr(QtMultimedia, "QVideoFrameInput") and hasattr(QtMultimedia, "QVideoSink")):
                self.error.emit("Region recording requires PySide6 6.8 or newer.")
                return False
            cw = max(2, region.width() - (region.width() % 2))
            ch = max(2, region.height() - (region.height() % 2))
            crop_rect = QRect(region.x(), region.y(), cw, ch)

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

        if crop_rect is not None:
            from PySide6.QtMultimedia import QVideoFrameFormat, QVideoFrameInput, QVideoSink

            source_session = QMediaCaptureSession(self)
            sink = QVideoSink(self)
            source_session.setScreenCapture(cap)
            source_session.setVideoSink(sink)

            vfmt = QVideoFrameFormat(
                crop_rect.size(),
                QVideoFrameFormat.PixelFormat.Format_BGRA8888,
            )
            vfmt.setStreamFrameRate(30.0)
            vinput = QVideoFrameInput(vfmt, self)
            recorder.setVideoResolution(crop_rect.size())
            session.setVideoFrameInput(vinput)

            sink.videoFrameChanged.connect(self._on_source_video_frame)
            vinput.readyToSendVideoFrame.connect(self._flush_pending_frame)

            self._source_session = source_session
            self._video_sink = sink
            self._video_input = vinput
            self._crop_rect = crop_rect
            if reference_size is not None and reference_size.isValid():
                self._reference_size = QSize(reference_size)
            else:
                dpr = screen.devicePixelRatio() or 1.0
                self._reference_size = QSize(
                    int(round(screen.size().width() * dpr)),
                    int(round(screen.size().height() * dpr)),
                )
        else:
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
        self._pending_frame = None
        self._started_monotonic = time.monotonic()
        self._pause_started_monotonic = 0.0
        self._paused_total_sec = 0.0
        self._recording = True
        self._paused = False
        self._stopping = False

        cap.start()
        recorder.record()
        self._tick_timer.start()
        self.started.emit(str(output_path))
        return True

    def pause(self) -> bool:
        if not self._recording or self._stopping or self._paused or self._recorder is None:
            return False
        self._paused = True
        self._pause_started_monotonic = time.monotonic()
        self._pending_frame = None
        self._tick_timer.stop()
        try:
            self._recorder.pause()
        except Exception as exc:
            self._paused = False
            self._pause_started_monotonic = 0.0
            self._tick_timer.start()
            self.error.emit(f"Could not pause recording: {exc}")
            return False
        self.elapsed_changed.emit(self.elapsed_seconds)
        self.paused_changed.emit(True)
        return True

    def resume(self) -> bool:
        if not self._recording or self._stopping or not self._paused or self._recorder is None:
            return False
        if self._pause_started_monotonic > 0:
            self._paused_total_sec += max(0.0, time.monotonic() - self._pause_started_monotonic)
        self._pause_started_monotonic = 0.0
        self._paused = False
        try:
            self._recorder.record()
        except Exception as exc:
            self.error.emit(f"Could not resume recording: {exc}")
            return False
        self._tick_timer.start()
        self.elapsed_changed.emit(self.elapsed_seconds)
        self.paused_changed.emit(False)
        return True

    def toggle_pause(self) -> bool:
        return self.resume() if self._paused else self.pause()

    def stop(self) -> None:
        if not self._recording or self._stopping:
            return
        self._stopping = True
        self._paused = False
        self._tick_timer.stop()
        self._pending_frame = None
        if self._capture is not None:
            try:
                self._capture.stop()
            except Exception:
                pass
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

    def _on_source_video_frame(self, frame: object) -> None:
        if not self._recording or self._stopping or self._paused:
            return
        if self._crop_rect is None or self._video_input is None:
            return
        cropped = crop_video_frame_to_argb32(frame, self._crop_rect, self._reference_size)
        if cropped is None:
            return
        from PySide6.QtMultimedia import QVideoFrame

        out_frame = QVideoFrame(cropped)
        out_frame.setStartTime(frame.startTime())
        out_frame.setEndTime(frame.endTime())
        if not self._video_input.sendVideoFrame(out_frame):
            self._pending_frame = out_frame

    def _flush_pending_frame(self) -> None:
        if not self._recording or self._stopping or self._paused:
            self._pending_frame = None
            return
        if self._pending_frame is not None and self._video_input is not None:
            if self._video_input.sendVideoFrame(self._pending_frame):
                self._pending_frame = None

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
        self._paused = False
        self._stopping = False
        self._started_monotonic = 0.0
        self._pause_started_monotonic = 0.0
        self._paused_total_sec = 0.0
        self._pending_frame = None
        self._crop_rect = None
        self._reference_size = None
        if self._capture is not None:
            try:
                self._capture.stop()
            except Exception:
                pass
            self._capture.deleteLater()
            self._capture = None
        if self._video_sink is not None:
            self._video_sink.deleteLater()
            self._video_sink = None
        if self._video_input is not None:
            self._video_input.deleteLater()
            self._video_input = None
        if self._source_session is not None:
            self._source_session.deleteLater()
            self._source_session = None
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
    recording_paused_changed = Signal(bool)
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
        self._region_overlay = RecordingRegionOverlay(
            set_click_through_fn=platform.set_window_click_through,
            set_exclude_capture_fn=platform.set_window_exclude_from_capture,
        )
        self._snip_overlay: Optional[RegionSnipOverlay] = None
        self._pending_screen: Optional[QScreen] = None

        self._hud.pause_clicked.connect(self.toggle_pause_recording)
        self._hud.stop_clicked.connect(self.stop_recording)
        self._recorder.started.connect(self._on_recording_started)
        self._recorder.stopped.connect(self._on_recording_stopped)
        self._recorder.paused_changed.connect(self._on_recording_paused_changed)
        self._recorder.error.connect(self._on_recording_error)
        self._recorder.elapsed_changed.connect(self._hud.set_elapsed)

    @property
    def is_recording(self) -> bool:
        return self._recorder.is_recording

    @property
    def is_recording_paused(self) -> bool:
        return self._recorder.is_paused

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
        if self._snip_overlay is not None:
            self._close_snip_overlay()
            return
        self._pending_screen = screen or QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        QTimer.singleShot(115, self._prepare_recording)

    def toggle_pause_recording(self) -> None:
        self._recorder.toggle_pause()

    def pause_recording(self) -> None:
        self._recorder.pause()

    def resume_recording(self) -> None:
        self._recorder.resume()

    def stop_recording(self) -> None:
        self._recorder.stop()

    def _close_snip_overlay(self) -> None:
        if self._snip_overlay is not None:
            self._snip_overlay.close()
            self._snip_overlay = None

    def shutdown(self) -> None:
        self._close_snip_overlay()
        self._region_overlay.hide_overlay()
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

        self._close_snip_overlay()
        overlay = RegionSnipOverlay(pix, screen.geometry(), mode="screenshot")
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

    def _prepare_recording(self) -> None:
        if self._recorder.is_recording:
            return
        screen = self._pending_screen or QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        self._pending_screen = None
        if screen is None:
            self.notice.emit("No screen available for recording.")
            return

        settings = self._get_settings()
        if settings.recording_mode == "fullscreen":
            self._start_recording(screen=screen)
            return

        pix = screen.grabWindow(0)
        if pix.isNull():
            self.notice.emit("Could not initialize recording area selector.")
            return

        self._close_snip_overlay()
        overlay = RegionSnipOverlay(pix, screen.geometry(), mode="record")
        self._snip_overlay = overlay
        overlay.region_selected.connect(
            lambda sel, s=screen, p=pix: self._on_record_region_selected(s, p, sel)
        )
        overlay.cancelled.connect(self._on_snip_cancelled)
        overlay.start()

    def _on_record_region_selected(
        self,
        screen: QScreen,
        pix: QPixmap,
        sel: Optional[QRectF],
    ) -> None:
        self._snip_overlay = None
        if sel is None:
            self._start_recording(screen=screen)
            return
        dpr = pix.devicePixelRatio() or screen.devicePixelRatio() or 1.0
        phys = normalize_even_crop_rect(sel, dpr, pix.width(), pix.height())
        logical = QRectF(
            phys.x() / dpr,
            phys.y() / dpr,
            phys.width() / dpr,
            phys.height() / dpr,
        )
        self._start_recording(
            screen=screen,
            physical_region=phys,
            logical_region=logical,
            reference_size=pix.size(),
        )

    def _start_recording(
        self,
        screen: Optional[QScreen] = None,
        physical_region: Optional[QRect] = None,
        logical_region: Optional[QRectF] = None,
        reference_size: Optional[QSize] = None,
    ) -> None:
        if self._recorder.is_recording:
            return
        target = screen or self._pending_screen or QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        self._pending_screen = None
        if target is None:
            self.notice.emit("No screen available for recording.")
            return

        settings = self._get_settings()
        out_dir = resolve_capture_dir("recordings", settings.capture_dir)
        out_file = unique_capture_path(out_dir, "ClipWheel", "mp4")
        if self._recorder.start(
            target,
            out_file,
            record_audio=settings.record_audio,
            region=physical_region,
            reference_size=reference_size,
        ):
            if logical_region is not None:
                self._region_overlay.show_region(target, logical_region)
            else:
                self._region_overlay.hide_overlay()
            self._hud.show_recording(target, anchor_rect=logical_region)

    def _on_recording_started(self, _path: str) -> None:
        self.recording_state_changed.emit(True, self._recorder.started_monotonic)

    def _on_recording_paused_changed(self, paused: bool) -> None:
        self._hud.set_paused(paused)
        self._region_overlay.set_paused(paused)
        self.recording_paused_changed.emit(paused)

    def _on_recording_stopped(self, saved_path: str) -> None:
        self._region_overlay.hide_overlay()
        self._hud.hide_hud()
        self.recording_state_changed.emit(False, 0.0)
        if saved_path:
            name = Path(saved_path).name
            self.notice.emit(f"Screen recording saved: {name}")
        else:
            self.notice.emit("Screen recording stopped.")

    def _on_recording_error(self, msg: str) -> None:
        self._region_overlay.hide_overlay()
        self._hud.hide_hud()
        self.recording_state_changed.emit(False, 0.0)
        self.notice.emit(msg)
