"""Liquid-glass radial clipboard wheel overlay built with PySide6."""

from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Callable, Optional

from PySide6.QtCore import (
    QEasingCurve,
    QFileInfo,
    QPoint,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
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
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
    QScreen,
    QTextOption,
    QWheelEvent,
)
from PIL import Image, ImageFilter
from PySide6.QtWidgets import QFileIconProvider, QWidget

from clipwheel.capture import format_rec_duration
from clipwheel.config import Settings
from clipwheel.models import ClipItem, ClipType, extract_openable_url
from clipwheel.ui.wheel_math import (
    CAPTURE_ARCS,
    capture_action_from_offset,
    clamp_wheel_center,
    slice_center_angle_cw,
    slice_index_from_offset,
    slice_point,
    total_pages,
)


@dataclass(frozen=True)
class _WheelPalette:
    backdrop: QColor
    ring_halo: QColor
    slice_idle: QColor
    slice_empty: QColor
    slice_hover: QColor
    slice_border: QColor
    slice_hover_border: QColor
    sheen_top: QColor
    sheen_mid: QColor
    sheen_bottom: QColor
    hub_bg: QColor
    hub_border: QColor
    hub_glint: QColor
    text_primary: QColor
    text_secondary: QColor
    text_shadow: QColor
    accent: QColor
    pin_color: QColor
    badge_text_bg: QColor
    badge_html_bg: QColor
    badge_img_bg: QColor
    badge_app_bg: QColor
    record_active_bg: QColor
    record_active_hover: QColor
    record_active_border: QColor
    record_dot: QColor


DARK_PALETTE = _WheelPalette(
    backdrop=QColor(6, 10, 18, 52),
    ring_halo=QColor(170, 215, 255, 0),
    slice_idle=QColor(16, 26, 44, 90),
    slice_empty=QColor(14, 22, 36, 42),
    slice_hover=QColor(56, 138, 225, 130),
    slice_border=QColor(255, 255, 255, 92),
    slice_hover_border=QColor(165, 228, 255, 240),
    sheen_top=QColor(255, 255, 255, 42),
    sheen_mid=QColor(255, 255, 255, 4),
    sheen_bottom=QColor(135, 215, 255, 26),
    hub_bg=QColor(14, 22, 38, 115),
    hub_border=QColor(255, 255, 255, 122),
    hub_glint=QColor(255, 255, 255, 48),
    text_primary=QColor(246, 250, 255),
    text_secondary=QColor(196, 214, 236),
    text_shadow=QColor(4, 8, 16, 185),
    accent=QColor(115, 205, 255),
    pin_color=QColor(255, 208, 82),
    badge_text_bg=QColor(62, 136, 235, 205),
    badge_html_bg=QColor(152, 104, 240, 205),
    badge_img_bg=QColor(46, 186, 142, 205),
    badge_app_bg=QColor(235, 142, 42, 215),
    record_active_bg=QColor(186, 36, 54, 148),
    record_active_hover=QColor(225, 52, 72, 195),
    record_active_border=QColor(255, 138, 150, 240),
    record_dot=QColor(255, 78, 94),
)

LIGHT_PALETTE = _WheelPalette(
    backdrop=QColor(14, 24, 42, 26),
    ring_halo=QColor(255, 255, 255, 0),
    slice_idle=QColor(244, 250, 255, 95),
    slice_empty=QColor(235, 244, 252, 48),
    slice_hover=QColor(185, 224, 255, 138),
    slice_border=QColor(255, 255, 255, 185),
    slice_hover_border=QColor(45, 138, 248, 240),
    sheen_top=QColor(255, 255, 255, 68),
    sheen_mid=QColor(255, 255, 255, 10),
    sheen_bottom=QColor(140, 205, 255, 34),
    hub_bg=QColor(248, 252, 255, 120),
    hub_border=QColor(255, 255, 255, 205),
    hub_glint=QColor(255, 255, 255, 90),
    text_primary=QColor(14, 22, 36),
    text_secondary=QColor(64, 82, 108),
    text_shadow=QColor(255, 255, 255, 175),
    accent=QColor(24, 114, 238),
    pin_color=QColor(225, 148, 15),
    badge_text_bg=QColor(46, 114, 224, 215),
    badge_html_bg=QColor(134, 82, 220, 215),
    badge_img_bg=QColor(30, 158, 114, 215),
    badge_app_bg=QColor(218, 126, 22, 220),
    record_active_bg=QColor(220, 54, 72, 155),
    record_active_hover=QColor(240, 68, 86, 205),
    record_active_border=QColor(215, 36, 56, 235),
    record_dot=QColor(228, 38, 58),
)


class RadialWheelWidget(QWidget):
    """Non-activating fullscreen overlay displaying a liquid-glass radial clipboard wheel."""

    item_selected = Signal(object)  # ClipItem
    app_launched = Signal(object)  # ClipItem (ClipType.APP)
    url_open_requested = Signal(object)  # ClipItem (open http/https URL in browser)
    capture_action_triggered = Signal(str)  # "screenshot" | "record"
    mode_toggle_requested = Signal()
    cancelled = Signal()
    pin_toggled = Signal(int)  # item_id
    delete_requested = Signal(int)  # item_id

    def __init__(
        self,
        get_settings: Callable[[], Settings],
        load_thumbnail_bytes: Optional[Callable[[ClipItem], Optional[bytes]]] = None,
        set_no_activate_fn: Optional[Callable[[int], None]] = None,
    ) -> None:
        super().__init__(None)
        self._get_settings = get_settings
        self._load_thumbnail_bytes = load_thumbnail_bytes
        self._set_no_activate_fn = set_no_activate_fn

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)

        self._items: list[ClipItem] = []
        self._mode: str = "clipboard"  # "clipboard" | "apps"
        self._page: int = 0
        self._hovered_index: int = -1
        self._hovered_capture: Optional[str] = None
        self._hold_mode: bool = True
        self._ctrl_held: bool = False
        self._center = QPointF(400.0, 300.0)
        self._cursor_local = QPointF(400.0, 300.0)
        self._anim_progress: float = 1.0
        self._thumb_cache: dict[int, QPixmap] = {}
        self._app_icon_cache: dict[str, QPixmap] = {}
        self._icon_provider = QFileIconProvider()
        self._hover_growth: list[float] = []
        self._capture_growth: dict[str, float] = {"screenshot": 0.0, "record": 0.0}
        self._is_recording: bool = False
        self._is_recording_paused: bool = False
        self._paused_elapsed_sec: int = 0
        self._recording_started_monotonic: float = 0.0
        self._active_screen: Optional[QScreen] = None
        self._no_activate_applied = False
        self._blurred_bg: Optional[QPixmap] = None
        self._blur_local_rect = QRectF()

        self._open_anim = QVariantAnimation(self)
        self._open_anim.setStartValue(0.0)
        self._open_anim.setEndValue(1.0)
        self._open_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._open_anim.valueChanged.connect(self._on_anim_value)

        self._hover_timer = QTimer(self)
        self._hover_timer.setInterval(16)
        self._hover_timer.timeout.connect(self._tick_hover_growth)

        self._rec_timer = QTimer(self)
        self._rec_timer.setInterval(500)
        self._rec_timer.timeout.connect(self.update)

    @property
    def is_open(self) -> bool:
        return self.isVisible()

    @property
    def current_mode(self) -> str:
        return self._mode

    @property
    def current_page(self) -> int:
        return self._page

    @property
    def hovered_index(self) -> int:
        return self._hovered_index

    @property
    def hovered_capture(self) -> Optional[str]:
        return self._hovered_capture

    @property
    def active_screen(self) -> Optional[QScreen]:
        return self._active_screen

    def set_ctrl_held(self, held: bool) -> None:
        """Update Ctrl modifier state while wheel is open (shows URL open hint)."""
        held = bool(held)
        if held != self._ctrl_held:
            self._ctrl_held = held
            if self.isVisible():
                self.update()

    def set_recording_state(self, is_recording: bool, started_monotonic: float = 0.0) -> None:
        """Update whether desktop screen recording is currently active."""
        self._is_recording = bool(is_recording)
        if not self._is_recording:
            self._is_recording_paused = False
            self._paused_elapsed_sec = 0
        self._recording_started_monotonic = started_monotonic if is_recording else 0.0
        if self._is_recording and not self._is_recording_paused and self.isVisible():
            if not self._rec_timer.isActive():
                self._rec_timer.start()
        else:
            self._rec_timer.stop()
        if self.isVisible():
            self.update()

    def set_recording_paused(self, is_paused: bool, elapsed_sec: int = 0) -> None:
        """Update whether an active screen recording is paused."""
        self._is_recording_paused = bool(is_paused) if self._is_recording else False
        if self._is_recording_paused:
            self._paused_elapsed_sec = max(0, int(elapsed_sec))
            self._rec_timer.stop()
        elif self._is_recording:
            self._recording_started_monotonic = time.monotonic() - max(0, int(elapsed_sec))
            if self.isVisible() and not self._rec_timer.isActive():
                self._rec_timer.start()
        if self.isVisible():
            self.update()

    def _recording_elapsed_sec(self) -> int:
        if not self._is_recording:
            return 0
        if self._is_recording_paused:
            return self._paused_elapsed_sec
        if self._recording_started_monotonic <= 0:
            return 0
        return max(0, int(time.monotonic() - self._recording_started_monotonic))

    def _on_anim_value(self, value: object) -> None:
        self._anim_progress = float(value)
        self.update()

    def _tick_hover_growth(self) -> None:
        changed = False
        for i in range(len(self._hover_growth)):
            target = 1.0 if i == self._hovered_index else 0.0
            cur = self._hover_growth[i]
            if abs(cur - target) > 0.02:
                self._hover_growth[i] = cur + (target - cur) * 0.32
                changed = True
            elif cur != target:
                self._hover_growth[i] = target
                changed = True
        for key in list(self._capture_growth.keys()):
            target = 1.0 if key == self._hovered_capture else 0.0
            cur = self._capture_growth[key]
            if abs(cur - target) > 0.02:
                self._capture_growth[key] = cur + (target - cur) * 0.32
                changed = True
            elif cur != target:
                self._capture_growth[key] = target
                changed = True
        if changed:
            self.update()
        else:
            self._hover_timer.stop()

    def _current_page_items(self) -> list[ClipItem]:
        settings = self._get_settings()
        per_page = settings.wheel_slices
        start = self._page * per_page
        return self._items[start : start + per_page]

    def _get_pixmap(self, item: ClipItem) -> Optional[QPixmap]:
        if item.clip_type != ClipType.IMAGE or item.id is None:
            return None
        if item.id in self._thumb_cache:
            return self._thumb_cache[item.id]
        if self._load_thumbnail_bytes is None:
            return None
        raw = self._load_thumbnail_bytes(item)
        if not raw:
            return None
        pix = QPixmap()
        if pix.loadFromData(raw):
            self._thumb_cache[item.id] = pix
            return pix
        return None

    def _get_app_icon_pixmap(self, item: ClipItem) -> Optional[QPixmap]:
        target = item.app_target.strip()
        if not target:
            return None
        if target in self._app_icon_cache:
            return self._app_icon_cache[target]
        if target.lower().startswith(("http://", "https://")):
            return None
        icon = self._icon_provider.icon(QFileInfo(target))
        if icon.isNull():
            return None
        pix = icon.pixmap(64, 64)
        if not pix.isNull():
            self._app_icon_cache[target] = pix
            return pix
        return None

    def open_at_cursor(
        self,
        items: list[ClipItem],
        hold_mode: bool = True,
        mode: str = "clipboard",
    ) -> None:
        """Show the wheel centered at the current mouse cursor without stealing focus."""
        settings = self._get_settings()
        self._items = list(items)
        self._mode = mode if mode in ("clipboard", "apps") else "clipboard"
        self._page = 0
        self._hovered_index = -1
        self._hovered_capture = None
        self._hold_mode = hold_mode
        self._ctrl_held = False
        self._hover_growth = [0.0] * settings.wheel_slices
        self._capture_growth = {"screenshot": 0.0, "record": 0.0}

        # Prune stale cache entries not in current items
        active_ids = {it.id for it in self._items if it.id is not None}
        for cached_id in list(self._thumb_cache.keys()):
            if cached_id not in active_ids:
                self._thumb_cache.pop(cached_id, None)

        cursor_pos = QCursor.pos()
        screen = QGuiApplication.screenAt(cursor_pos) or QGuiApplication.primaryScreen()
        self._active_screen = screen
        geom = screen.geometry()
        self.setGeometry(geom)

        local_cursor = QPointF(cursor_pos.x() - geom.x(), cursor_pos.y() - geom.y())
        extra_outer = 62.0 if settings.capture_dock_enabled else 16.0
        outer_r = settings.wheel_size * 0.5 + extra_outer
        cx, cy = clamp_wheel_center(
            local_cursor.x(),
            local_cursor.y(),
            float(geom.width()),
            float(geom.height()),
            outer_r,
        )
        self._center = QPointF(cx, cy)
        self._cursor_local = local_cursor

        # Capture and blur desktop region underneath the wheel BEFORE showing it.
        if settings.blur_enabled and settings.blur_radius > 0:
            self._capture_blurred_background(
                screen=screen,
                screen_w=geom.width(),
                screen_h=geom.height(),
                cx=cx,
                cy=cy,
                pad=outer_r + 16.0,
                blur_radius=settings.blur_radius,
            )
        else:
            self._blurred_bg = None
            self._blur_local_rect = QRectF()

        self._open_anim.stop()
        if settings.animation_enabled:
            self._anim_progress = 0.0
            self._open_anim.setDuration(min(150, max(40, settings.animation_duration_ms)))
            self._open_anim.start()
        else:
            self._anim_progress = 1.0

        self.show()
        self.raise_()
        if not self._no_activate_applied and self._set_no_activate_fn is not None:
            self._set_no_activate_fn(int(self.winId()))
            self._no_activate_applied = True
        if self._is_recording:
            self._rec_timer.start()
        self.update()

    def switch_mode(self, mode: str, items: list[ClipItem]) -> None:
        """Switch between 'clipboard' and 'apps' mode while wheel stays open."""
        if not self.isVisible():
            return
        self._mode = mode if mode in ("clipboard", "apps") else "clipboard"
        self._items = list(items)
        self._page = 0
        self._ctrl_held = False
        self._hover_growth = [0.0] * self._get_settings().wheel_slices
        self._recompute_hover()
        self.update()

    def refresh_items(self, items: list[ClipItem]) -> None:
        """Update displayed items while wheel remains open (e.g. after pinning or deleting)."""
        self._items = list(items)
        slices = self._get_settings().wheel_slices
        if len(self._hover_growth) != slices:
            self._hover_growth = [0.0] * slices
        pages = total_pages(len(self._items), slices)
        self._page = min(self._page, pages - 1)
        self._recompute_hover()
        self.update()

    def close_wheel(self) -> None:
        self._open_anim.stop()
        self._hover_timer.stop()
        self._rec_timer.stop()
        self._hovered_capture = None
        self._ctrl_held = False
        self.hide()
        self._blurred_bg = None

    def _capture_blurred_background(
        self,
        screen: QScreen,
        screen_w: int,
        screen_h: int,
        cx: float,
        cy: float,
        pad: float,
        blur_radius: int,
    ) -> None:
        """Grab and Gaussian-blur the desktop region directly behind the wheel."""
        gx0 = max(0, int(math.floor(cx - pad)))
        gy0 = max(0, int(math.floor(cy - pad)))
        gx1 = min(screen_w, int(math.ceil(cx + pad)))
        gy1 = min(screen_h, int(math.ceil(cy + pad)))
        gw = gx1 - gx0
        gh = gy1 - gy0
        if gw <= 4 or gh <= 4:
            self._blurred_bg = None
            self._blur_local_rect = QRectF()
            return

        try:
            raw_pix = screen.grabWindow(0, gx0, gy0, gw, gh)
            if raw_pix.isNull():
                self._blurred_bg = None
                return

            # Downsample 3x before GaussianBlur for sub-10ms smooth frosted refraction.
            scale_div = 3
            sw = max(16, int(raw_pix.width() / scale_div))
            sh = max(16, int(raw_pix.height() / scale_div))
            small_img = (
                raw_pix.scaled(
                    sw,
                    sh,
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                .toImage()
                .convertToFormat(QImage.Format.Format_RGBA8888)
            )
            stride = small_img.bytesPerLine()
            buf = bytes(small_img.constBits())
            pil_im = Image.frombytes(
                "RGBA",
                (small_img.width(), small_img.height()),
                buf,
                "raw",
                "RGBA",
                stride,
                1,
            )
            blurred = pil_im.filter(
                ImageFilter.GaussianBlur(radius=max(1.0, blur_radius / float(scale_div)))
            )
            out_bytes = blurred.tobytes("raw", "RGBA")
            qimg = QImage(
                out_bytes,
                blurred.width,
                blurred.height,
                blurred.width * 4,
                QImage.Format.Format_RGBA8888,
            ).copy()
            self._blurred_bg = QPixmap.fromImage(qimg)
            self._blur_local_rect = QRectF(gx0 - cx, gy0 - cy, float(gw), float(gh))
        except Exception:
            self._blurred_bg = None
            self._blur_local_rect = QRectF()

    def update_cursor_global(self, global_x: int, global_y: int) -> None:
        """Update cursor direction from either Qt mouseMove or global mouse hook."""
        if not self.isVisible():
            return
        # Map global physical/logical point via QCursor.pos() for mixed-DPI consistency.
        pos = QCursor.pos()
        geom = self.geometry()
        self._cursor_local = QPointF(pos.x() - geom.x(), pos.y() - geom.y())
        self._recompute_hover()

    def _recompute_hover(self) -> None:
        settings = self._get_settings()
        outer_r = settings.wheel_size * 0.5
        dead_r = outer_r * 0.38
        dx = self._cursor_local.x() - self._center.x()
        dy = self._cursor_local.y() - self._center.y()

        cap_action: Optional[str] = None
        if settings.capture_dock_enabled:
            cap_action = capture_action_from_offset(dx, dy, outer_r)

        if cap_action is not None:
            idx = -1
        else:
            idx = slice_index_from_offset(dx, dy, settings.wheel_slices, dead_r)
            page_items = self._current_page_items()
            if idx >= len(page_items):
                idx = -1

        if idx != self._hovered_index or cap_action != self._hovered_capture:
            self._hovered_index = idx
            self._hovered_capture = cap_action
            if not self._hover_timer.isActive():
                self._hover_timer.start()
            self.update()
        else:
            # Repaint direction indicator smoothly inside hub
            self.update()

    def next_page(self) -> None:
        if not self.isVisible():
            return
        pages = total_pages(len(self._items), self._get_settings().wheel_slices)
        if pages > 1:
            self._page = (self._page + 1) % pages
            self._recompute_hover()
            self.update()

    def prev_page(self) -> None:
        if not self.isVisible():
            return
        pages = total_pages(len(self._items), self._get_settings().wheel_slices)
        if pages > 1:
            self._page = (self._page - 1) % pages
            self._recompute_hover()
            self.update()

    def delete_hovered_item(self) -> Optional[int]:
        """Request permanent deletion of the currently hovered clipboard item."""
        if not self.isVisible() or self._mode != "clipboard" or self._hovered_capture is not None:
            return None
        page_items = self._current_page_items()
        if not (0 <= self._hovered_index < len(page_items)):
            return None
        item = page_items[self._hovered_index]
        if item.id is None or item.clip_type == ClipType.APP:
            return None
        self.delete_requested.emit(item.id)
        return item.id

    def confirm_selection(self) -> Optional[ClipItem]:
        """Select currently hovered slice or capture arc, or cancel if in dead zone."""
        if not self.isVisible():
            return None
        ctrl_now = bool(
            self._ctrl_held
            or (QGuiApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier)
        )
        if self._hovered_capture is not None:
            action = self._hovered_capture
            self.close_wheel()
            self.capture_action_triggered.emit(action)
            return None
        page_items = self._current_page_items()
        selected: Optional[ClipItem] = None
        if 0 <= self._hovered_index < len(page_items):
            selected = page_items[self._hovered_index]
        self.close_wheel()
        if selected is not None:
            if selected.clip_type == ClipType.APP:
                self.app_launched.emit(selected)
            elif ctrl_now and extract_openable_url(selected) is not None:
                self.url_open_requested.emit(selected)
            else:
                self.item_selected.emit(selected)
        else:
            self.cancelled.emit()
        return selected

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Delete:
            self.delete_hovered_item()
            event.accept()
            return
        super().keyPressEvent(event)

    def cancel_wheel(self) -> None:
        if not self.isVisible():
            return
        self.close_wheel()
        self.cancelled.emit()

    # ------------------------------------------------------------------
    # Qt input fallbacks (when cursor is over the overlay)
    # ------------------------------------------------------------------

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._cursor_local = event.position()
        self._recompute_hover()
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._cursor_local = event.position()
            self._recompute_hover()
            self.confirm_selection()
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self._cursor_local = event.position()
            self._recompute_hover()
            page_items = self._current_page_items()
            if self._hovered_capture is not None:
                event.accept()
                return
            if 0 <= self._hovered_index < len(page_items):
                item = page_items[self._hovered_index]
                if item.clip_type != ClipType.APP and item.id is not None:
                    self.pin_toggled.emit(item.id)
            else:
                self.mode_toggle_requested.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta > 0:
            self.prev_page()
        elif delta < 0:
            self.next_page()
        event.accept()

    # ------------------------------------------------------------------
    # Custom Vector Painting
    # ------------------------------------------------------------------

    def paintEvent(self, event: object) -> None:
        settings = self._get_settings()
        pal = DARK_PALETTE if settings.theme == "dark" else LIGHT_PALETTE

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Fade-in dimmed background
        bg = QColor(pal.backdrop)
        bg.setAlpha(int(pal.backdrop.alpha() * self._anim_progress))
        painter.fillRect(self.rect(), bg)

        # Scale + opacity animation centered on wheel center
        scale = 0.86 + 0.14 * self._anim_progress
        painter.save()
        painter.setOpacity(self._anim_progress)
        painter.translate(self._center)
        painter.scale(scale, scale)

        num_slices = settings.wheel_slices
        outer_r = settings.wheel_size * 0.5
        inner_r = outer_r * 0.42
        hub_r = inner_r * 0.88
        span_deg = 360.0 / num_slices
        gap_deg = min(3.2, span_deg * 0.085)

        opacity_ratio = settings.glass_opacity / 100.0
        idle_alpha = int(max(24, min(225, 225 * opacity_ratio)))
        empty_alpha = int(idle_alpha * 0.52)
        hover_alpha = int(min(235, idle_alpha + 46))
        hub_alpha = int(min(235, idle_alpha + 32))

        page_items = self._current_page_items()

        for i in range(num_slices):
            item = page_items[i] if i < len(page_items) else None
            is_hovered = (i == self._hovered_index) and (item is not None)
            grow = self._hover_growth[i] if i < len(self._hover_growth) else (1.0 if is_hovered else 0.0)
            r_out = outer_r + 14.0 * grow
            r_in = inner_r - 2.0 * grow

            center_cw = slice_center_angle_cw(i, num_slices)
            start_cw = center_cw - span_deg * 0.5 + gap_deg * 0.5
            sweep_cw = span_deg - gap_deg
            path = self._build_sector_path(r_in, r_out, start_cw, sweep_cw)

            if item is None:
                empty_tint = QColor(pal.slice_empty)
                empty_tint.setAlpha(empty_alpha)
                self._paint_glass_surface(
                    painter=painter,
                    clip_path=path,
                    tint=empty_tint,
                    pal=pal,
                    r_out=r_out,
                    lens_scale=1.03,
                    sheen_strength=0.55,
                )
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(pal.slice_border, 0.9))
                painter.drawPath(path)
                continue

            if is_hovered or grow > 0.05:
                base_col = QColor(pal.slice_idle)
                base_col.setAlpha(idle_alpha)
                hover_col = QColor(pal.slice_hover)
                hover_col.setAlpha(hover_alpha)
                grad = QRadialGradient(0, 0, r_out)
                grad.setColorAt(0.30, base_col)
                grad.setColorAt(1.0, hover_col)
                self._paint_glass_surface(
                    painter=painter,
                    clip_path=path,
                    tint=grad,
                    pal=pal,
                    r_out=r_out,
                    lens_scale=1.055 + 0.025 * grow,
                    sheen_strength=1.15,
                )
                border_color = QColor(pal.slice_hover_border)
                border_color.setAlpha(int(120 + 130 * grow))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(border_color, 1.5 + 1.1 * grow))
            else:
                idle_col = QColor(pal.slice_idle)
                idle_col.setAlpha(idle_alpha)
                self._paint_glass_surface(
                    painter=painter,
                    clip_path=path,
                    tint=idle_col,
                    pal=pal,
                    r_out=r_out,
                    lens_scale=1.04,
                    sheen_strength=0.95,
                )
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(pal.slice_border, 1.05))

            painter.drawPath(path)
            self._paint_slice_content(
                painter,
                item,
                center_cw,
                (r_in + r_out) * 0.5,
                r_out - r_in,
                span_deg,
                pal,
                is_hovered,
            )

        # Small outer capture arcs (Screenshot & Screen Record toggle)
        if settings.capture_dock_enabled:
            self._paint_capture_dock(painter, outer_r, idle_alpha, hover_alpha, pal)

        # Center hub + directional indicator
        self._paint_center_hub(painter, hub_r, hub_alpha, page_items, pal, settings)
        painter.restore()

    def _paint_capture_dock(
        self,
        painter: QPainter,
        outer_r: float,
        idle_alpha: int,
        hover_alpha: int,
        pal: _WheelPalette,
    ) -> None:
        """Render two slim outer liquid-glass arcs above top slices for Screenshot & Record."""
        dock_r_in_base = outer_r + 17.0
        band_h = max(30.0, min(38.0, outer_r * 0.175))

        for action_id, center_cw, span_cw in CAPTURE_ARCS:
            is_hovered = self._hovered_capture == action_id
            grow = self._capture_growth.get(action_id, 1.0 if is_hovered else 0.0)
            r_in = dock_r_in_base - 1.5 * grow
            r_out = dock_r_in_base + band_h + 5.5 * grow
            start_cw = center_cw - span_cw * 0.5
            path = self._build_sector_path(r_in, r_out, start_cw, span_cw)

            rec_active = action_id == "record" and self._is_recording
            if rec_active:
                base_col = QColor(pal.record_active_bg)
                hov_col = QColor(pal.record_active_hover)
                tint = QRadialGradient(0, 0, r_out)
                tint.setColorAt(0.25, base_col)
                tint.setColorAt(1.0, hov_col if (is_hovered or grow > 0.05) else base_col)
                self._paint_glass_surface(
                    painter=painter,
                    clip_path=path,
                    tint=tint,
                    pal=pal,
                    r_out=r_out,
                    lens_scale=1.05 + 0.02 * grow,
                    sheen_strength=1.05,
                )
                border_col = QColor(pal.record_active_border)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(border_col, 1.5 + 0.9 * grow))
            elif is_hovered or grow > 0.05:
                base_col = QColor(pal.slice_idle)
                base_col.setAlpha(idle_alpha)
                hov_col = QColor(pal.slice_hover)
                hov_col.setAlpha(hover_alpha)
                tint = QRadialGradient(0, 0, r_out)
                tint.setColorAt(0.25, base_col)
                tint.setColorAt(1.0, hov_col)
                self._paint_glass_surface(
                    painter=painter,
                    clip_path=path,
                    tint=tint,
                    pal=pal,
                    r_out=r_out,
                    lens_scale=1.05 + 0.02 * grow,
                    sheen_strength=1.15,
                )
                border_col = QColor(pal.slice_hover_border)
                border_col.setAlpha(int(120 + 130 * grow))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(border_col, 1.4 + 0.9 * grow))
            else:
                idle_col = QColor(pal.slice_idle)
                idle_col.setAlpha(idle_alpha)
                self._paint_glass_surface(
                    painter=painter,
                    clip_path=path,
                    tint=idle_col,
                    pal=pal,
                    r_out=r_out,
                    lens_scale=1.035,
                    sheen_strength=0.9,
                )
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(pal.slice_border, 1.0))

            painter.drawPath(path)
            self._paint_capture_arc_content(
                painter=painter,
                action_id=action_id,
                center_cw=center_cw,
                mid_r=(r_in + r_out) * 0.5,
                span_cw=span_cw,
                pal=pal,
                is_hovered=is_hovered,
            )

    def _paint_capture_arc_content(
        self,
        painter: QPainter,
        action_id: str,
        center_cw: float,
        mid_r: float,
        span_cw: float,
        pal: _WheelPalette,
        is_hovered: bool,
    ) -> None:
        sx, sy = slice_point(0.0, 0.0, mid_r, center_cw)
        if action_id == "screenshot":
            label = "Screenshot"
        elif self._is_recording:
            prefix = "Paused" if self._is_recording_paused else "Stop"
            label = f"{prefix} {format_rec_duration(self._recording_elapsed_sec())}"
        else:
            label = "Record"

        font = QFont("Segoe UI", 8)
        font.setBold(True)
        fm = QFontMetrics(font)
        max_text_w = max(46, int(2.0 * mid_r * math.sin(math.radians(span_cw * 0.40))) - 26)
        label_drawn = fm.elidedText(label, Qt.TextElideMode.ElideRight, max_text_w)
        text_w = fm.horizontalAdvance(label_drawn)
        icon_w = 14.0
        gap = 5.0
        total_w = icon_w + gap + text_w
        icon_cx = -total_w * 0.5 + icon_w * 0.5
        text_left = icon_cx + icon_w * 0.5 + gap

        painter.save()
        painter.translate(sx, sy)
        painter.rotate(center_cw)

        # Draw crisp vector icon at (icon_cx, 0)
        fg = QColor(255, 255, 255) if (action_id == "record" and self._is_recording) else (pal.accent if is_hovered else pal.text_primary)
        if action_id == "screenshot":
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(fg, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawRoundedRect(QRectF(icon_cx - 6.0, -4.2, 12.0, 9.0), 1.8, 1.8)
            painter.drawEllipse(QPointF(icon_cx, 0.3), 2.3, 2.3)
            painter.setBrush(fg)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(QRectF(icon_cx - 2.6, -6.2, 5.2, 2.2), 0.8, 0.8)
        elif self._is_recording:
            painter.setPen(QPen(QColor(255, 255, 255, 210), 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(icon_cx, 0.0), 6.0, 6.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255))
            painter.drawRoundedRect(QRectF(icon_cx - 2.7, -2.7, 5.4, 5.4), 1.0, 1.0)
        else:
            painter.setPen(QPen(fg, 1.3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(icon_cx, 0.0), 5.8, 5.8)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(pal.record_dot)
            painter.drawEllipse(QPointF(icon_cx, 0.0), 3.3, 3.3)

        painter.setFont(font)
        text_rect = QRectF(text_left, -10.0, text_w + 4.0, 20.0)
        txt_fg = QColor(255, 255, 255) if (action_id == "record" and self._is_recording) else pal.text_primary
        painter.setPen(pal.text_shadow)
        painter.drawText(text_rect.translated(0.0, 1.0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label_drawn)
        painter.setPen(txt_fg)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label_drawn)
        painter.restore()

    def _paint_glass_surface(
        self,
        painter: QPainter,
        clip_path: QPainterPath,
        tint: QColor | QRadialGradient,
        pal: _WheelPalette,
        r_out: float,
        lens_scale: float,
        sheen_strength: float,
    ) -> None:
        """Render blurred background refraction, water-clear tint, and specular caustics."""
        painter.save()
        painter.setClipPath(clip_path)

        if self._blurred_bg is not None and not self._blurred_bg.isNull():
            painter.save()
            painter.scale(lens_scale, lens_scale)
            painter.drawPixmap(
                self._blur_local_rect,
                self._blurred_bg,
                QRectF(self._blurred_bg.rect()),
            )
            painter.restore()

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tint)
        painter.drawPath(clip_path)

        # Liquid-glass top-to-bottom specular highlight & bottom caustic bounce
        sheen = QLinearGradient(0, -r_out, 0, r_out)
        top_c = QColor(pal.sheen_top)
        top_c.setAlpha(int(min(255, top_c.alpha() * sheen_strength)))
        mid_c = QColor(pal.sheen_mid)
        mid_c.setAlpha(int(min(255, mid_c.alpha() * sheen_strength)))
        bot_c = QColor(pal.sheen_bottom)
        bot_c.setAlpha(int(min(255, bot_c.alpha() * sheen_strength)))
        sheen.setColorAt(0.0, top_c)
        sheen.setColorAt(0.45, mid_c)
        sheen.setColorAt(1.0, bot_c)
        painter.setBrush(sheen)
        painter.drawPath(clip_path)

        painter.restore()

    def _build_sector_path(
        self,
        r_in: float,
        r_out: float,
        start_cw_deg: float,
        sweep_cw_deg: float,
    ) -> QPainterPath:
        # Qt uses CCW degrees from +X (3 o'clock): qt_deg = 90 - cw_deg.
        qt_start = 90.0 - start_cw_deg
        qt_sweep = -sweep_cw_deg

        outer_rect = QRectF(-r_out, -r_out, r_out * 2, r_out * 2)
        inner_rect = QRectF(-r_in, -r_in, r_in * 2, r_in * 2)

        x_in_start, y_in_start = slice_point(0, 0, r_in, start_cw_deg)
        x_out_start, y_out_start = slice_point(0, 0, r_out, start_cw_deg)

        path = QPainterPath()
        path.moveTo(x_in_start, y_in_start)
        path.lineTo(x_out_start, y_out_start)
        path.arcTo(outer_rect, qt_start, qt_sweep)
        x_in_end, y_in_end = slice_point(0, 0, r_in, start_cw_deg + sweep_cw_deg)
        path.lineTo(x_in_end, y_in_end)
        path.arcTo(inner_rect, qt_start + qt_sweep, -qt_sweep)
        path.closeSubpath()
        return path

    def _paint_slice_content(
        self,
        painter: QPainter,
        item: ClipItem,
        center_cw: float,
        mid_r: float,
        band_thickness: float,
        span_deg: float,
        pal: _WheelPalette,
        is_hovered: bool,
    ) -> None:
        sx, sy = slice_point(0.0, 0.0, mid_r, center_cw)
        chord_w = 2.0 * mid_r * math.sin(math.radians(min(span_deg * 0.40, 30.0)))
        box_w = max(58.0, min(chord_w * 0.92, band_thickness * 1.06))

        if item.clip_type == ClipType.IMAGE:
            pix = self._get_pixmap(item)
            thumb_side = min(box_w * 0.72, band_thickness * 0.62)
            if pix is not None and not pix.isNull():
                thumb_rect = QRectF(
                    sx - thumb_side * 0.5,
                    sy - thumb_side * 0.5 - 6.0,
                    thumb_side,
                    thumb_side,
                )
                scaled = pix.scaled(
                    int(thumb_side * 2),
                    int(thumb_side * 2),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                clip_path = QPainterPath()
                clip_path.addRoundedRect(thumb_rect, 6, 6)
                painter.save()
                painter.setClipPath(clip_path)
                draw_rect = QRectF(
                    thumb_rect.center().x() - scaled.width() * 0.25,
                    thumb_rect.center().y() - scaled.height() * 0.25,
                    scaled.width() * 0.5,
                    scaled.height() * 0.5,
                )
                painter.drawPixmap(draw_rect.toRect(), scaled)
                painter.restore()
                painter.setPen(QPen(pal.slice_border, 1.0))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(thumb_rect, 6, 6)

                self._draw_type_badge(
                    painter,
                    QPointF(sx - (12 if item.pinned else 0), sy + thumb_side * 0.5 + 4.0),
                    item,
                    pal,
                )
                if item.pinned:
                    self._draw_pin_dot(
                        painter,
                        QPointF(sx + 16, sy + thumb_side * 0.5 + 4.0),
                        pal.pin_color,
                    )
                return

        if item.clip_type == ClipType.APP:
            icon_pix = self._get_app_icon_pixmap(item)
            if icon_pix is not None and not icon_pix.isNull():
                icon_side = min(36.0, band_thickness * 0.38)
                icon_rect = QRectF(
                    sx - icon_side * 0.5,
                    sy - icon_side * 0.5 - 12.0,
                    icon_side,
                    icon_side,
                )
                painter.drawPixmap(icon_rect.toRect(), icon_pix)
                font = QFont("Segoe UI", 8 if not is_hovered else 9)
                font.setWeight(QFont.Weight.DemiBold if is_hovered else QFont.Weight.Medium)
                painter.setFont(font)
                name_rect = QRectF(sx - box_w * 0.5, sy + icon_side * 0.5 - 8.0, box_w, 22.0)
                self._draw_crisp_text(
                    painter,
                    name_rect,
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                    item.short_label,
                    pal.text_primary,
                    pal.text_shadow,
                )
                self._draw_type_badge(
                    painter,
                    QPointF(sx, sy + icon_side * 0.5 + 16.0),
                    item,
                    pal,
                )
                return

        # Text / HTML (or URL quick-launch without .exe icon) slice
        badge_pos = QPointF(
            sx - (8 if (item.pinned and item.clip_type != ClipType.APP) else 0),
            sy - 20.0,
        )
        self._draw_type_badge(painter, badge_pos, item, pal)
        if item.pinned and item.clip_type != ClipType.APP:
            self._draw_pin_dot(painter, QPointF(sx + 16, sy - 20.0), pal.pin_color)

        font = QFont("Segoe UI", 9 if is_hovered else 8)
        font.setWeight(QFont.Weight.DemiBold if is_hovered else QFont.Weight.Normal)
        painter.setFont(font)
        text_rect = QRectF(sx - box_w * 0.5, sy - 8.0, box_w, 48.0)
        label = item.short_label
        flags = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop
        self._draw_crisp_text(painter, text_rect, flags, label, pal.text_primary, pal.text_shadow)

    def _draw_crisp_text(
        self,
        painter: QPainter,
        rect: QRectF,
        alignment: Qt.AlignmentFlag,
        text: str,
        fg: QColor,
        shadow: QColor,
    ) -> None:
        """Draw text with a subtle 1px halo/shadow so it stays legible over blurred glass."""
        opt = QTextOption(alignment)
        opt.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        painter.setPen(shadow)
        painter.drawText(rect.translated(0.0, 1.0), text, opt)
        painter.setPen(fg)
        painter.drawText(rect, text, opt)

    def _draw_type_badge(
        self,
        painter: QPainter,
        center: QPointF,
        item: ClipItem,
        pal: _WheelPalette,
    ) -> None:
        if item.clip_type == ClipType.IMAGE:
            bg = pal.badge_img_bg
            tag = "IMG"
        elif item.clip_type == ClipType.APP:
            bg = pal.badge_app_bg
            tag = "APP"
        elif item.clip_type == ClipType.HTML:
            bg = pal.badge_html_bg
            tag = "HTML"
        else:
            bg = pal.badge_text_bg
            tag = "TXT"

        w = 30.0 if len(tag) > 3 else 25.0
        h = 14.0
        rect = QRectF(center.x() - w * 0.5, center.y() - h * 0.5, w, h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, 4, 4)
        painter.setPen(QColor(255, 255, 255))
        font = QFont("Segoe UI", 6)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, tag)

    def _draw_pin_dot(self, painter: QPainter, center: QPointF, color: QColor) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(center, 3.8, 3.8)

    def _paint_center_hub(
        self,
        painter: QPainter,
        hub_r: float,
        hub_alpha: int,
        page_items: list[ClipItem],
        pal: _WheelPalette,
        settings: Settings,
    ) -> None:
        hub_path = QPainterPath()
        hub_path.addEllipse(QPointF(0, 0), hub_r, hub_r)
        hub_tint = QColor(pal.hub_bg)
        hub_tint.setAlpha(hub_alpha)
        self._paint_glass_surface(
            painter=painter,
            clip_path=hub_path,
            tint=hub_tint,
            pal=pal,
            r_out=hub_r,
            lens_scale=1.075,
            sheen_strength=1.1,
        )

        # Curved top water-lens specular glint inside hub
        painter.save()
        painter.setClipPath(hub_path)
        glint_grad = QLinearGradient(0, -hub_r, 0, -hub_r * 0.1)
        glint_top = QColor(pal.hub_glint)
        glint_zero = QColor(pal.hub_glint)
        glint_zero.setAlpha(0)
        glint_grad.setColorAt(0.0, glint_top)
        glint_grad.setColorAt(1.0, glint_zero)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glint_grad)
        painter.drawEllipse(QPointF(0, -hub_r * 0.42), hub_r * 0.84, hub_r * 0.48)
        painter.restore()

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(pal.hub_border, 1.5))
        painter.drawEllipse(QPointF(0, 0), hub_r, hub_r)

        # Pointer direction tick along the hub perimeter
        dx = self._cursor_local.x() - self._center.x()
        dy = self._cursor_local.y() - self._center.y()
        if math.hypot(dx, dy) >= 12.0:
            cw_deg = (math.degrees(math.atan2(dx, -dy)) + 360.0) % 360.0
            px, py = slice_point(0, 0, hub_r - 3.0, cw_deg)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(pal.accent)
            painter.drawEllipse(QPointF(px, py), 4.0, 4.0)

        pages = total_pages(len(self._items), settings.wheel_slices)
        page_label = f"Page {self._page + 1}/{pages}"

        if self._hovered_capture is not None:
            header_font = QFont("Segoe UI", 7)
            header_font.setBold(True)
            painter.setFont(header_font)
            if self._hovered_capture == "screenshot":
                hdr = "SCREENSHOT"
                hdr_col = pal.accent
                body = (
                    "Full active screen grab\nCopies & saves PNG"
                    if settings.screenshot_mode == "fullscreen"
                    else "Drag to snip region\nClick/Enter: full screen"
                )
                hint = "Release to capture" if self._hold_mode else "Click to capture"
            else:
                if self._is_recording:
                    prefix = "RECORDING PAUSED" if self._is_recording_paused else "RECORDING"
                    hdr = f"{prefix} • {format_rec_duration(self._recording_elapsed_sec())}"
                    hdr_col = pal.record_dot
                    body = "Stop & save screen\nrecording as MP4"
                    hint = "Release to stop" if self._hold_mode else "Click to stop"
                else:
                    hdr = "SCREEN RECORD"
                    hdr_col = pal.accent
                    body = (
                        "Full active screen\nSaves MP4 to Videos"
                        if settings.recording_mode == "fullscreen"
                        else "Drag region to record\nClick/Enter: full screen"
                    )
                    hint = "Release to start" if self._hold_mode else "Click to start"

            self._draw_crisp_text(
                painter,
                QRectF(-hub_r * 0.78, -hub_r * 0.62, hub_r * 1.56, 18),
                Qt.AlignmentFlag.AlignCenter,
                hdr,
                hdr_col,
                pal.text_shadow,
            )
            body_font = QFont("Segoe UI", 8)
            painter.setFont(body_font)
            self._draw_crisp_text(
                painter,
                QRectF(-hub_r * 0.78, -hub_r * 0.36, hub_r * 1.56, hub_r * 0.84),
                Qt.AlignmentFlag.AlignCenter,
                body,
                pal.text_primary,
                pal.text_shadow,
            )
            hint_font = QFont("Segoe UI", 7)
            painter.setFont(hint_font)
            painter.setPen(hdr_col)
            painter.drawText(
                QRectF(-hub_r * 0.75, hub_r * 0.54, hub_r * 1.5, 18),
                Qt.AlignmentFlag.AlignCenter,
                hint,
            )
            return

        if 0 <= self._hovered_index < len(page_items):
            item = page_items[self._hovered_index]
            if item.clip_type == ClipType.APP:
                icon_pix = self._get_app_icon_pixmap(item)
                if icon_pix is not None and not icon_pix.isNull():
                    icon_s = min(46.0, hub_r * 0.62)
                    painter.drawPixmap(
                        QRectF(-icon_s * 0.5, -hub_r * 0.52, icon_s, icon_s).toRect(),
                        icon_pix,
                    )
                    name_font = QFont("Segoe UI", 9)
                    name_font.setBold(True)
                    painter.setFont(name_font)
                    self._draw_crisp_text(
                        painter,
                        QRectF(-hub_r * 0.8, hub_r * 0.08, hub_r * 1.6, 26),
                        Qt.AlignmentFlag.AlignCenter,
                        item.short_label,
                        pal.text_primary,
                        pal.text_shadow,
                    )
                else:
                    self._paint_hub_text(painter, hub_r, item, pal)
                action_txt = "Release to launch" if self._hold_mode else "Click to launch"
            elif item.clip_type == ClipType.IMAGE:
                pix = self._get_pixmap(item)
                if pix is not None and not pix.isNull():
                    max_img = hub_r * 0.96
                    scaled = pix.scaled(
                        int(max_img * 2),
                        int(max_img * 1.4),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    img_rect = QRectF(
                        -scaled.width() * 0.25,
                        -scaled.height() * 0.25 - 10.0,
                        scaled.width() * 0.5,
                        scaled.height() * 0.5,
                    )
                    painter.drawPixmap(img_rect.toRect(), scaled)
                    painter.setPen(pal.text_secondary)
                    meta_font = QFont("Segoe UI", 8)
                    painter.setFont(meta_font)
                    painter.drawText(
                        QRectF(-hub_r * 0.8, hub_r * 0.28, hub_r * 1.6, 26),
                        Qt.AlignmentFlag.AlignCenter,
                        f"{item.image_width}×{item.image_height} px",
                    )
                else:
                    self._paint_hub_text(painter, hub_r, item, pal)
                action_txt = "Release to paste" if self._hold_mode else "Click to paste"
            else:
                self._paint_hub_text(painter, hub_r, item, pal)
                ctrl_now = bool(
                    self._ctrl_held
                    or (QGuiApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier)
                )
                if ctrl_now and extract_openable_url(item) is not None:
                    action_txt = "Release to open URL" if self._hold_mode else "Click to open URL"
                else:
                    action_txt = "Release to paste" if self._hold_mode else "Click to paste"

            hint_font = QFont("Segoe UI", 7)
            painter.setFont(hint_font)
            painter.setPen(pal.accent)
            painter.drawText(
                QRectF(-hub_r * 0.75, hub_r * 0.54, hub_r * 1.5, 18),
                Qt.AlignmentFlag.AlignCenter,
                action_txt,
            )
            return

        # Dead zone / neutral hub view
        title_font = QFont("Segoe UI", 10)
        title_font.setBold(True)
        painter.setFont(title_font)
        if self._mode == "apps":
            title_text = "Quick Launch" if self._items else "No Apps Added"
            switch_hint = "Space: Clipboard • Esc: cancel"
        else:
            title_text = "ClipWheel" if self._items else "History Empty"
            switch_hint = "Space: Apps • Del: remove"
        self._draw_crisp_text(
            painter,
            QRectF(-hub_r * 0.8, -32, hub_r * 1.6, 22),
            Qt.AlignmentFlag.AlignCenter,
            title_text,
            pal.text_primary,
            pal.text_shadow,
        )

        sub_font = QFont("Segoe UI", 8)
        painter.setFont(sub_font)
        if self._items:
            unit_lbl = "apps" if self._mode == "apps" else "items"
            sub = f"{len(self._items)} {unit_lbl} • {page_label}\nScroll/Tab: page\n{switch_hint}"
        else:
            sub = (
                "Add apps in Settings -> Quick Launch\nSpace: Clipboard"
                if self._mode == "apps"
                else "Copy text or images first\nSpace: Apps"
            )
        self._draw_crisp_text(
            painter,
            QRectF(-hub_r * 0.84, -6, hub_r * 1.68, 52),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
            sub,
            pal.text_secondary,
            pal.text_shadow,
        )

    def _paint_hub_text(
        self,
        painter: QPainter,
        hub_r: float,
        item: ClipItem,
        pal: _WheelPalette,
    ) -> None:
        header_font = QFont("Segoe UI", 7)
        header_font.setBold(True)
        painter.setFont(header_font)
        if item.clip_type == ClipType.APP:
            kind = "QUICK LAUNCH"
        else:
            if extract_openable_url(item) is not None:
                kind = "LINK • Ctrl: Open"
            else:
                kind = "RICH TEXT" if item.clip_type == ClipType.HTML else "TEXT"
            if item.pinned:
                kind = "PINNED • " + kind
        self._draw_crisp_text(
            painter,
            QRectF(-hub_r * 0.75, -hub_r * 0.62, hub_r * 1.5, 18),
            Qt.AlignmentFlag.AlignCenter,
            kind,
            pal.accent,
            pal.text_shadow,
        )

        body_font = QFont("Segoe UI", 8)
        painter.setFont(body_font)
        body_rect = QRectF(-hub_r * 0.78, -hub_r * 0.38, hub_r * 1.56, hub_r * 0.88)
        self._draw_crisp_text(
            painter,
            body_rect,
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            item.center_preview,
            pal.text_primary,
            pal.text_shadow,
        )


def create_sample_items() -> list[ClipItem]:
    """Generate fake clipboard items for standalone Step 2 wheel testing."""
    return [
        ClipItem(id=1, clip_type=ClipType.TEXT, content_hash="1", text_content="git commit -m \"feat: radial wheel\"", pinned=True),
        ClipItem(id=2, clip_type=ClipType.HTML, content_hash="2", text_content="Meeting notes: Q4 launch checklist"),
        ClipItem(id=3, clip_type=ClipType.TEXT, content_hash="3", text_content="https://github.com/pyinstaller/pyinstaller"),
        ClipItem(id=4, clip_type=ClipType.TEXT, content_hash="4", text_content="SELECT id, last_used_at FROM clips ORDER BY last_used_at DESC;"),
        ClipItem(id=5, clip_type=ClipType.TEXT, content_hash="5", text_content="Hello team, the build is green and ready for review."),
        ClipItem(id=6, clip_type=ClipType.TEXT, content_hash="6", text_content="C:\\Users\\Demo\\Documents\\Project\\config.json"),
        ClipItem(id=7, clip_type=ClipType.TEXT, content_hash="7", text_content="pip install PySide6 pynput Pillow pywin32"),
        ClipItem(id=8, clip_type=ClipType.TEXT, content_hash="8", text_content="Radial wheel slice #8 (clockwise order)"),
        ClipItem(id=9, clip_type=ClipType.TEXT, content_hash="9", text_content="Page 2 item #1 — scroll or press Tab!"),
        ClipItem(id=10, clip_type=ClipType.TEXT, content_hash="10", text_content="Page 2 item #2 — second item on page 2"),
    ]


if __name__ == "__main__":
    import sys
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    cfg = Settings()
    wheel = RadialWheelWidget(lambda: cfg)
    wheel.item_selected.connect(lambda it: (print("Selected:", it.short_label), app.quit()))
    wheel.cancelled.connect(lambda: (print("Cancelled"), app.quit()))
    wheel.open_at_cursor(create_sample_items(), hold_mode=False)
    sys.exit(app.exec())
