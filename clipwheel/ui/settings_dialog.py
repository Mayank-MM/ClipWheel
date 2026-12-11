"""Settings and history/pin management dialog for ClipWheel."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from clipwheel.config import DEFAULT_IGNORED_APPS, Settings
from clipwheel.models import ClipItem, ClipType
from clipwheel.storage import ClipboardStorage
from clipwheel.triggers import parse_hotkey


class SettingsDialog(QDialog):
    """Configuration dialog with Wheel, Triggers/Paste, and Privacy/History tabs."""

    settings_applied = Signal(object)  # Settings
    clear_history_requested = Signal(bool)  # keep_pinned
    history_changed = Signal()

    def __init__(
        self,
        get_settings: Callable[[], Settings],
        storage: ClipboardStorage,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._get_settings = get_settings
        self._storage = storage

        self.setWindowTitle("ClipWheel Settings")
        self.setMinimumSize(560, 450)

        root = QVBoxLayout(self)
        self._tabs = QTabWidget(self)
        root.addWidget(self._tabs)

        self._build_wheel_tab()
        self._build_triggers_tab()
        self._build_privacy_history_tab()

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Apply
        )
        self._buttons.accepted.connect(self._on_ok)
        self._buttons.rejected.connect(self.reject)
        self._buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(
            self._on_apply
        )
        root.addWidget(self._buttons)

        self.load_from_settings()

    def _build_wheel_tab(self) -> None:
        tab = QWidget()
        form = QFormLayout(tab)

        self._slices_spin = QSpinBox()
        self._slices_spin.setRange(4, 16)
        form.addRow("Slices on wheel:", self._slices_spin)

        self._history_spin = QSpinBox()
        self._history_spin.setRange(8, 1000)
        form.addRow("Max history items:", self._history_spin)

        self._size_spin = QSpinBox()
        self._size_spin.setRange(280, 640)
        self._size_spin.setSingleStep(20)
        self._size_spin.setSuffix(" px")
        form.addRow("Wheel diameter:", self._size_spin)

        self._theme_combo = QComboBox()
        self._theme_combo.addItem("Dark", "dark")
        self._theme_combo.addItem("Light", "light")
        form.addRow("Theme:", self._theme_combo)

        self._blur_check = QCheckBox("Enable liquid-glass background blur")
        form.addRow("", self._blur_check)

        self._blur_radius_spin = QSpinBox()
        self._blur_radius_spin.setRange(0, 40)
        self._blur_radius_spin.setSingleStep(2)
        self._blur_radius_spin.setSuffix(" px")
        form.addRow("Blur intensity:", self._blur_radius_spin)

        self._glass_opacity_spin = QSpinBox()
        self._glass_opacity_spin.setRange(15, 90)
        self._glass_opacity_spin.setSingleStep(5)
        self._glass_opacity_spin.setSuffix(" %")
        form.addRow("Glass tint opacity:", self._glass_opacity_spin)

        self._anim_check = QCheckBox("Enable fade/scale-in animation")
        form.addRow("", self._anim_check)

        self._anim_ms_spin = QSpinBox()
        self._anim_ms_spin.setRange(40, 150)
        self._anim_ms_spin.setSingleStep(10)
        self._anim_ms_spin.setSuffix(" ms")
        form.addRow("Animation duration:", self._anim_ms_spin)

        self._boot_check = QCheckBox("Start ClipWheel automatically when Windows starts")
        form.addRow("", self._boot_check)

        self._tabs.addTab(tab, "Wheel && Appearance")

    def _build_triggers_tab(self) -> None:
        tab = QWidget()
        form = QFormLayout(tab)

        self._trigger_combo = QComboBox()
        self._trigger_combo.addItem("Hold Middle Mouse Button", "middle_hold")
        self._trigger_combo.addItem("Custom Hotkey Only", "hotkey")
        self._trigger_combo.addItem("Both (Middle Hold + Hotkey)", "both")
        form.addRow("Trigger mode:", self._trigger_combo)

        self._hold_ms_spin = QSpinBox()
        self._hold_ms_spin.setRange(100, 600)
        self._hold_ms_spin.setSingleStep(20)
        self._hold_ms_spin.setSuffix(" ms")
        form.addRow("Middle-button hold delay:", self._hold_ms_spin)

        self._hotkey_edit = QLineEdit()
        self._hotkey_edit.setPlaceholderText("e.g. ctrl+alt+v or ctrl+shift+f9")
        self._hotkey_edit.textChanged.connect(self._validate_hotkey_label)
        form.addRow("Custom hotkey:", self._hotkey_edit)

        self._hotkey_status = QLabel("")
        form.addRow("", self._hotkey_status)

        self._auto_paste_check = QCheckBox("Automatically send Ctrl+V after selection")
        form.addRow("", self._auto_paste_check)

        self._restore_clip_check = QCheckBox(
            "Restore previous clipboard contents after auto-pasting"
        )
        form.addRow("", self._restore_clip_check)

        self._ctrl_select_copy_check = QCheckBox(
            "Hold Ctrl and drag-select text to auto-copy"
        )
        form.addRow("", self._ctrl_select_copy_check)

        self._ctrl_select_drag_spin = QSpinBox()
        self._ctrl_select_drag_spin.setRange(3, 40)
        self._ctrl_select_drag_spin.setSingleStep(1)
        self._ctrl_select_drag_spin.setSuffix(" px")
        form.addRow("Minimum selection drag distance:", self._ctrl_select_drag_spin)

        self._tabs.addTab(tab, "Triggers && Paste")

    def _build_privacy_history_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        self._paused_check = QCheckBox("Pause clipboard capture")
        layout.addWidget(self._paused_check)

        self._encrypt_check = QCheckBox(
            "Encrypt stored text & images at rest (Windows DPAPI + AES/Fernet)"
        )
        layout.addWidget(self._encrypt_check)

        ignore_row = QHBoxLayout()
        ignore_row.addWidget(QLabel("Ignored apps (one .exe per line):"))
        reset_btn = QPushButton("Reset Defaults")
        reset_btn.clicked.connect(self._reset_ignored_apps)
        ignore_row.addStretch()
        ignore_row.addWidget(reset_btn)
        layout.addLayout(ignore_row)

        self._ignored_edit = QPlainTextEdit()
        self._ignored_edit.setMaximumHeight(92)
        layout.addWidget(self._ignored_edit)

        layout.addWidget(QLabel("Saved Items (pin items so they never expire):"))
        self._history_list = QListWidget()
        layout.addWidget(self._history_list)

        btn_row = QHBoxLayout()
        self._pin_btn = QPushButton("Toggle Pin")
        self._pin_btn.clicked.connect(self._toggle_selected_pin)
        self._del_btn = QPushButton("Delete Selected")
        self._del_btn.clicked.connect(self._delete_selected_item)
        self._clear_unpinned_btn = QPushButton("Clear Unpinned")
        self._clear_unpinned_btn.clicked.connect(lambda: self._clear_items(keep_pinned=True))
        self._clear_all_btn = QPushButton("Clear All")
        self._clear_all_btn.clicked.connect(lambda: self._clear_items(keep_pinned=False))
        btn_row.addWidget(self._pin_btn)
        btn_row.addWidget(self._del_btn)
        btn_row.addStretch()
        btn_row.addWidget(self._clear_unpinned_btn)
        btn_row.addWidget(self._clear_all_btn)
        layout.addLayout(btn_row)

        self._tabs.addTab(tab, "Privacy && History")

    def _validate_hotkey_label(self, text: str) -> None:
        try:
            parse_hotkey(text)
            self._hotkey_status.setText("Valid hotkey")
            self._hotkey_status.setStyleSheet("color: #2e9e5b;")
        except ValueError as exc:
            self._hotkey_status.setText(str(exc))
            self._hotkey_status.setStyleSheet("color: #d9534f;")

    def _reset_ignored_apps(self) -> None:
        self._ignored_edit.setPlainText("\n".join(DEFAULT_IGNORED_APPS))

    def load_from_settings(self) -> None:
        s = self._get_settings()
        self._slices_spin.setValue(s.wheel_slices)
        self._history_spin.setValue(s.max_history)
        self._size_spin.setValue(s.wheel_size)
        idx = self._theme_combo.findData(s.theme)
        self._theme_combo.setCurrentIndex(max(0, idx))
        self._blur_check.setChecked(s.blur_enabled)
        self._blur_radius_spin.setValue(s.blur_radius)
        self._glass_opacity_spin.setValue(s.glass_opacity)
        self._anim_check.setChecked(s.animation_enabled)
        self._anim_ms_spin.setValue(s.animation_duration_ms)
        self._boot_check.setChecked(s.start_on_boot)

        trig_idx = self._trigger_combo.findData(s.trigger_mode)
        self._trigger_combo.setCurrentIndex(max(0, trig_idx))
        self._hold_ms_spin.setValue(s.hold_threshold_ms)
        self._hotkey_edit.setText(s.hotkey)
        self._validate_hotkey_label(s.hotkey)
        self._auto_paste_check.setChecked(s.auto_paste)
        self._restore_clip_check.setChecked(s.restore_clipboard)
        self._ctrl_select_copy_check.setChecked(s.ctrl_select_copy_enabled)
        self._ctrl_select_drag_spin.setValue(s.ctrl_select_min_drag_px)

        self._paused_check.setChecked(s.paused)
        self._encrypt_check.setChecked(s.encrypt_db)
        self._ignored_edit.setPlainText("\n".join(s.ignored_apps))
        self.refresh_history_list()

    def refresh_history_list(self) -> None:
        self._history_list.clear()
        items = self._storage.get_recent(limit=100, offset=0)
        for item in items:
            pin_prefix = "[PIN] " if item.pinned else ""
            kind = (
                "IMG"
                if item.clip_type == ClipType.IMAGE
                else ("HTML" if item.clip_type == ClipType.HTML else "TXT")
            )
            label = f"{pin_prefix}[{kind}] {item.short_label}"
            if item.source_app:
                label += f"  ({item.source_app})"
            row = QListWidgetItem(label)
            row.setData(Qt.ItemDataRole.UserRole, item.id)
            self._history_list.addItem(row)

    def _selected_item_id(self) -> int | None:
        cur = self._history_list.currentItem()
        if cur is None:
            return None
        val = cur.data(Qt.ItemDataRole.UserRole)
        return int(val) if val is not None else None

    def _toggle_selected_pin(self) -> None:
        item_id = self._selected_item_id()
        if item_id is None:
            return
        self._storage.toggle_pin(item_id)
        self.refresh_history_list()
        self.history_changed.emit()

    def _delete_selected_item(self) -> None:
        item_id = self._selected_item_id()
        if item_id is None:
            return
        self._storage.delete_item(item_id)
        self.refresh_history_list()
        self.history_changed.emit()

    def _clear_items(self, keep_pinned: bool) -> None:
        if not keep_pinned:
            ans = QMessageBox.question(
                self,
                "Clear All History",
                "Delete ALL clipboard items, including pinned ones?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
        self.clear_history_requested.emit(keep_pinned)
        self.refresh_history_list()

    def _build_settings(self) -> Settings | None:
        hotkey_text = self._hotkey_edit.text().strip()
        try:
            parse_hotkey(hotkey_text)
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Hotkey", f"Hotkey is invalid: {exc}")
            self._tabs.setCurrentIndex(1)
            return None

        cur = self._get_settings()
        ignored = [
            ln.strip().lower()
            for ln in self._ignored_edit.toPlainText().splitlines()
            if ln.strip()
        ]
        new_settings = Settings(
            max_history=self._history_spin.value(),
            wheel_slices=self._slices_spin.value(),
            wheel_size=self._size_spin.value(),
            theme=str(self._theme_combo.currentData()),
            blur_enabled=self._blur_check.isChecked(),
            blur_radius=self._blur_radius_spin.value(),
            glass_opacity=self._glass_opacity_spin.value(),
            animation_enabled=self._anim_check.isChecked(),
            animation_duration_ms=self._anim_ms_spin.value(),
            trigger_mode=str(self._trigger_combo.currentData()),
            hold_threshold_ms=self._hold_ms_spin.value(),
            hotkey=hotkey_text,
            ctrl_select_copy_enabled=self._ctrl_select_copy_check.isChecked(),
            ctrl_select_min_drag_px=self._ctrl_select_drag_spin.value(),
            auto_paste=self._auto_paste_check.isChecked(),
            restore_clipboard=self._restore_clip_check.isChecked(),
            paused=self._paused_check.isChecked(),
            encrypt_db=self._encrypt_check.isChecked(),
            start_on_boot=self._boot_check.isChecked(),
            ignored_apps=ignored,
            thumbnail_size=cur.thumbnail_size,
        )
        new_settings.clamp()
        return new_settings

    def _on_apply(self) -> bool:
        new_settings = self._build_settings()
        if new_settings is None:
            return False
        self.settings_applied.emit(new_settings)
        return True

    def _on_ok(self) -> None:
        if self._on_apply():
            self.accept()
