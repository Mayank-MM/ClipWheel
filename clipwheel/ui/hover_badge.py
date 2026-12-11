"""Click-through floating liquid-glass pill confirming Ctrl+hover text capture."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QWidget

from clipwheel.config import Settings


class HoverCopyBadge(QWidget):
    """Small click-through, non-activating status pill displayed near the cursor."""

    def __init__(
        self,
        get_settings: Callable[[], Settings],
        set_click_through_fn: Optional[Callable[[int], None]] = None,
    ) -> None:
        super().__init__(None)
        self._get_settings = get_settings
        self._set_click_through_fn = set_click_through_fn
        self._click_through_applied = False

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

        self._label = ""
        self._is_copied_state = False

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def show_armed(self) -> None:
        self._hide_timer.stop()
        self._is_copied_state = False
        self._show_text("Ctrl+Select: release mouse to copy")

    def show_copied(self, text: str) -> None:
        cleaned = " ".join(text.replace("\r\n", " ").replace("\n", " ").split())
        if len(cleaned) > 36:
            cleaned = cleaned[:35] + "…"
        self._is_copied_state = True
        self._show_text(f"Copied: {cleaned}")
        self._hide_timer.start(1100)

    def hide_if_armed(self) -> None:
        if not self._is_copied_state:
            self._hide_timer.stop()
            self.hide()

    def _show_text(self, text: str) -> None:
        self._label = text
        font = QFont("Segoe UI", 9)
        font.setWeight(QFont.Weight.DemiBold)
        fm = QFontMetrics(font)
        w = min(340, max(160, fm.horizontalAdvance(text) + 34))
        h = 30
        self.resize(w, h)

        cur = QCursor.pos()
        screen = QGuiApplication.screenAt(cur) or QGuiApplication.primaryScreen()
        geom = screen.geometry()
        x = min(geom.right() - w - 10, max(geom.left() + 10, cur.x() + 18))
        y = cur.y() - h - 14
        if y < geom.top() + 10:
            y = min(geom.bottom() - h - 10, cur.y() + 24)
        self.move(x, y)

        self.show()
        self.raise_()
        if not self._click_through_applied and self._set_click_through_fn is not None:
            self._set_click_through_fn(int(self.winId()))
            self._click_through_applied = True
        self.update()

    def paintEvent(self, event: object) -> None:
        if not self._label:
            return
        dark = self._get_settings().theme == "dark"
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 14.0, 14.0)

        if self._is_copied_state:
            bg = QColor(18, 42, 34, 215) if dark else QColor(224, 248, 236, 235)
            border = QColor(72, 210, 152, 220) if dark else QColor(32, 162, 108, 220)
            dot = QColor(72, 218, 154)
        else:
            bg = QColor(18, 26, 42, 205) if dark else QColor(244, 249, 255, 230)
            border = QColor(120, 196, 255, 190) if dark else QColor(42, 124, 236, 190)
            dot = QColor(102, 192, 255)

        fg = QColor(244, 248, 255) if dark else QColor(18, 26, 40)

        painter.setBrush(bg)
        painter.setPen(QPen(border, 1.2))
        painter.drawPath(path)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot)
        painter.drawEllipse(QRectF(11.0, (self.height() - 7.0) * 0.5, 7.0, 7.0))

        font = QFont("Segoe UI", 9)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(fg)
        text_rect = QRectF(24.0, 0.0, self.width() - 34.0, float(self.height()))
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self._label,
        )
