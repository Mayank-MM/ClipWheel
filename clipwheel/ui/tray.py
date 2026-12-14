"""System tray icon and quick-action menu."""

from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QMessageBox, QSystemTrayIcon, QWidget

from clipwheel.config import Settings
from clipwheel.models import ClipItem


def create_tray_icon(paused: bool = False) -> QIcon:
    """Render a crisp radial wheel icon for the system tray."""
    size = 64
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)

    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    accent = QColor(145, 152, 165) if paused else QColor(78, 168, 255)
    ring_bg = QColor(28, 34, 46, 240)

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(ring_bg)
    p.drawEllipse(QPointF(32, 32), 29, 29)

    p.setPen(QPen(accent, 5.5))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(32, 32), 21, 21)

    # Radial spokes
    p.setPen(QPen(QColor(240, 244, 250, 220), 2.2))
    for k in range(8):
        ang = math.radians(k * 45.0)
        x1 = 32 + 9 * math.sin(ang)
        y1 = 32 - 9 * math.cos(ang)
        x2 = 32 + 23 * math.sin(ang)
        y2 = 32 - 23 * math.cos(ang)
        p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    # Center hub dot
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(accent)
    p.drawEllipse(QPointF(32, 32), 6.5, 6.5)

    p.end()
    return QIcon(pix)


class ClipWheelTray(QSystemTrayIcon):
    """System tray controller for ClipWheel."""

    show_wheel_triggered = Signal()
    show_apps_wheel_triggered = Signal()
    capture_screenshot_triggered = Signal()
    toggle_recording_triggered = Signal()
    toggle_pause_recording_triggered = Signal()
    open_captures_folder_triggered = Signal()
    open_settings_triggered = Signal()
    toggle_pause_triggered = Signal(bool)
    toggle_ctrl_select_copy_triggered = Signal(bool)
    toggle_restore_triggered = Signal(bool)
    clear_history_triggered = Signal(bool)  # keep_pinned
    toggle_pin_triggered = Signal(int)
    quit_triggered = Signal()

    def __init__(
        self,
        get_settings: Callable[[], Settings],
        get_recent_items: Callable[[], list[ClipItem]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._get_settings = get_settings
        self._get_recent_items = get_recent_items
        self._is_recording = False
        self._is_recording_paused = False

        self._menu = QMenu()
        self._show_action = QAction("Show Wheel Now", self._menu)
        self._show_action.triggered.connect(self.show_wheel_triggered.emit)

        self._show_apps_action = QAction("Show Quick Launch Wheel", self._menu)
        self._show_apps_action.triggered.connect(self.show_apps_wheel_triggered.emit)

        self._screenshot_action = QAction("Take Screenshot", self._menu)
        self._screenshot_action.triggered.connect(self.capture_screenshot_triggered.emit)

        self._record_action = QAction("Start Screen Recording", self._menu)
        self._record_action.triggered.connect(self.toggle_recording_triggered.emit)

        self._pause_recording_action = QAction("Pause Screen Recording", self._menu)
        self._pause_recording_action.triggered.connect(self.toggle_pause_recording_triggered.emit)
        self._pause_recording_action.setVisible(False)

        self._open_captures_action = QAction("Open Captures Folder", self._menu)
        self._open_captures_action.triggered.connect(self.open_captures_folder_triggered.emit)

        self._pause_action = QAction("Pause Capture", self._menu)
        self._pause_action.setCheckable(True)
        self._pause_action.triggered.connect(self.toggle_pause_triggered.emit)

        self._ctrl_select_copy_action = QAction("Ctrl+Select Auto-Copy", self._menu)
        self._ctrl_select_copy_action.setCheckable(True)
        self._ctrl_select_copy_action.triggered.connect(
            self.toggle_ctrl_select_copy_triggered.emit
        )

        self._restore_action = QAction("Restore Clipboard After Paste", self._menu)
        self._restore_action.setCheckable(True)
        self._restore_action.triggered.connect(self.toggle_restore_triggered.emit)

        self._pin_menu = QMenu("Pin / Unpin Recent", self._menu)
        self._pin_menu.aboutToShow.connect(self._populate_pin_menu)

        self._clear_unpinned_action = QAction("Clear Unpinned History", self._menu)
        self._clear_unpinned_action.triggered.connect(
            lambda: self.clear_history_triggered.emit(True)
        )

        self._clear_all_action = QAction("Clear All History...", self._menu)
        self._clear_all_action.triggered.connect(self._confirm_clear_all)

        self._settings_action = QAction("Settings...", self._menu)
        self._settings_action.triggered.connect(self.open_settings_triggered.emit)

        self._quit_action = QAction("Quit ClipWheel", self._menu)
        self._quit_action.triggered.connect(self.quit_triggered.emit)

        self._menu.addAction(self._show_action)
        self._menu.addAction(self._show_apps_action)
        self._menu.addSeparator()
        self._menu.addAction(self._screenshot_action)
        self._menu.addAction(self._record_action)
        self._menu.addAction(self._pause_recording_action)
        self._menu.addAction(self._open_captures_action)
        self._menu.addSeparator()
        self._menu.addAction(self._pause_action)
        self._menu.addAction(self._ctrl_select_copy_action)
        self._menu.addAction(self._restore_action)
        self._menu.addMenu(self._pin_menu)
        self._menu.addSeparator()
        self._menu.addAction(self._clear_unpinned_action)
        self._menu.addAction(self._clear_all_action)
        self._menu.addSeparator()
        self._menu.addAction(self._settings_action)
        self._menu.addAction(self._quit_action)

        self.setContextMenu(self._menu)
        self.activated.connect(self._on_activated)
        self.sync_from_settings()

    def set_recording_state(self, is_recording: bool) -> None:
        self._is_recording = bool(is_recording)
        if not self._is_recording:
            self._is_recording_paused = False
        self.sync_from_settings()

    def set_recording_paused(self, is_paused: bool) -> None:
        self._is_recording_paused = bool(is_paused) if self._is_recording else False
        self.sync_from_settings()

    def sync_from_settings(self) -> None:
        s = self._get_settings()
        self._pause_action.setChecked(s.paused)
        self._ctrl_select_copy_action.setChecked(s.ctrl_select_copy_enabled)
        self._restore_action.setChecked(s.restore_clipboard)
        self._record_action.setText(
            "Stop Screen Recording" if self._is_recording else "Start Screen Recording"
        )
        self._pause_recording_action.setVisible(self._is_recording)
        self._pause_recording_action.setText(
            "Resume Screen Recording" if self._is_recording_paused else "Pause Screen Recording"
        )
        self.setIcon(create_tray_icon(paused=s.paused))
        if self._is_recording:
            status = "Recording Paused" if self._is_recording_paused else "Recording"
        elif s.paused:
            status = "Paused"
        else:
            status = "Active"
        self.setToolTip(f"ClipWheel ({status})")

    def _populate_pin_menu(self) -> None:
        self._pin_menu.clear()
        items = self._get_recent_items()[:12]
        if not items:
            empty_act = QAction("(No clipboard items yet)", self._pin_menu)
            empty_act.setEnabled(False)
            self._pin_menu.addAction(empty_act)
            return
        for item in items:
            if item.id is None:
                continue
            prefix = "★ " if item.pinned else "   "
            act = QAction(f"{prefix}{item.short_label}", self._pin_menu)
            act.setCheckable(True)
            act.setChecked(item.pinned)
            item_id = item.id
            act.triggered.connect(lambda _checked=False, iid=item_id: self.toggle_pin_triggered.emit(iid))
            self._pin_menu.addAction(act)

    def _confirm_clear_all(self) -> None:
        ans = QMessageBox.question(
            None,
            "Clear All History",
            "Delete ALL clipboard history items, including pinned items?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.clear_history_triggered.emit(False)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.open_settings_triggered.emit()
