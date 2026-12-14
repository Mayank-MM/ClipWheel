"""Application entry point wiring watcher, storage, radial wheel, triggers, paster, and tray."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
from pathlib import Path
import sys
import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from clipwheel import __app_name__
from clipwheel.capture import CaptureManager, resolve_capture_dir
from clipwheel.config import ConfigManager, Settings
from clipwheel.models import ClipItem, extract_openable_url
from clipwheel.paster import PasteCoordinator
from clipwheel.platform import get_platform_backend
from clipwheel.storage import ClipboardStorage
from clipwheel.triggers import TriggerManager
from clipwheel.ui.hover_badge import HoverCopyBadge
from clipwheel.ui.settings_dialog import SettingsDialog
from clipwheel.ui.tray import ClipWheelTray
from clipwheel.ui.wheel import RadialWheelWidget
from clipwheel.watcher import ClipboardWatcher


def _startup_command() -> str:
    """Return command string for OS login autostart."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    script = str(Path(__file__).resolve())
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pythonw) if pythonw.exists() else sys.executable
    return f'"{exe}" "{script}"'


def _acquire_single_instance_lock() -> object:
    """Acquire a Windows named mutex to prevent duplicate instances."""
    if sys.platform != "win32":
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    handle = kernel32.CreateMutexW(None, False, "Local\\ClipWheelSingleInstanceMutex")
    if handle and ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return False
    return handle


class _NoticeBridge(QObject):
    """Marshals background thread notifications onto the Qt GUI thread."""

    notify = Signal(str)
    captured = Signal()
    selection_copied = Signal(str)
    selection_cancelled = Signal()


class ClipWheelApp:
    """Coordinates all runtime components of ClipWheel."""

    def __init__(self, qt_app: QApplication) -> None:
        self._qt_app = qt_app
        self._platform = get_platform_backend()
        self._config = ConfigManager()

        # Sync start-on-boot state from OS registry if available
        self._config.settings.start_on_boot = self._platform.is_start_on_boot(__app_name__)

        self._storage = ClipboardStorage(
            data_dir=self._config.data_dir,
            encrypt_db=self._config.settings.encrypt_db,
            thumbnail_size=self._config.settings.thumbnail_size,
            protect_fn=self._platform.protect_bytes,
            unprotect_fn=self._platform.unprotect_bytes,
        )

        self._notices = _NoticeBridge()

        self._watcher = ClipboardWatcher(
            platform=self._platform,
            storage=self._storage,
            get_settings=self._get_settings,
            on_item_captured=lambda _it: self._notices.captured.emit(),
        )

        self._wheel = RadialWheelWidget(
            get_settings=self._get_settings,
            load_thumbnail_bytes=self._storage.load_thumbnail_bytes,
            set_no_activate_fn=self._platform.set_window_no_activate,
        )

        self._copy_badge = HoverCopyBadge(
            get_settings=self._get_settings,
            set_click_through_fn=self._platform.set_window_click_through,
        )
        self._select_executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="ClipWheelCtrlSelect",
        )

        self._paster = PasteCoordinator(
            platform=self._platform,
            storage=self._storage,
            watcher=self._watcher,
            get_settings=self._get_settings,
            on_fallback_notice=lambda msg: self._notices.notify.emit(msg),
        )

        self._triggers = TriggerManager(
            platform=self._platform,
            get_settings=self._get_settings,
            is_wheel_open=lambda: self._wheel.is_open,
        )

        self._tray = ClipWheelTray(
            get_settings=self._get_settings,
            get_recent_items=lambda: self._storage.get_recent(limit=20),
        )
        self._capture = CaptureManager(
            platform=self._platform,
            storage=self._storage,
            watcher=self._watcher,
            get_settings=self._get_settings,
        )
        self._settings_dialog: SettingsDialog | None = None
        self._target_hwnd: int = 0

        self._wire_signals()

    def _get_settings(self) -> Settings:
        return self._config.settings

    def _wire_signals(self) -> None:
        self._notices.notify.connect(
            lambda msg: self._tray.showMessage(
                __app_name__,
                msg,
                QSystemTrayIcon.MessageIcon.Information,
                3500,
            )
        )
        self._notices.captured.connect(self._on_item_captured)
        self._notices.selection_copied.connect(self._on_selection_copied_ui)
        self._notices.selection_cancelled.connect(self._copy_badge.hide_if_armed)

        # Triggers -> Wheel
        self._triggers.open_wheel_requested.connect(self._open_wheel)
        self._triggers.open_apps_wheel_requested.connect(self._open_apps_wheel)
        self._triggers.confirm_wheel_requested.connect(self._wheel.confirm_selection)
        self._triggers.cancel_wheel_requested.connect(self._wheel.cancel_wheel)
        self._triggers.toggle_mode_requested.connect(self._toggle_wheel_mode)
        self._triggers.page_requested.connect(self._on_page_requested)
        self._triggers.cursor_moved.connect(self._wheel.update_cursor_global)
        self._triggers.delete_slice_requested.connect(self._wheel.delete_hovered_item)
        self._triggers.ctrl_held_changed.connect(self._wheel.set_ctrl_held)

        # Triggers -> Ctrl+drag-select auto-copy
        self._triggers.ctrl_select_dragging.connect(self._copy_badge.show_armed)
        self._triggers.ctrl_select_copy_requested.connect(self._on_ctrl_select_copy_requested)
        self._triggers.ctrl_select_cancelled.connect(self._copy_badge.hide_if_armed)

        # Wheel -> Paste / Launch / URL / Capture / Pin / Delete
        self._wheel.item_selected.connect(self._on_item_selected)
        self._wheel.app_launched.connect(self._on_app_launched)
        self._wheel.url_open_requested.connect(self._on_url_open_requested)
        self._wheel.capture_action_triggered.connect(self._on_capture_action)
        self._wheel.mode_toggle_requested.connect(self._toggle_wheel_mode)
        self._wheel.cancelled.connect(self._triggers.notify_wheel_cancelled)
        self._wheel.pin_toggled.connect(self._on_pin_toggled)
        self._wheel.delete_requested.connect(self._on_delete_requested)

        # Capture -> Wheel / Tray / History
        self._capture.screenshot_saved.connect(self._on_screenshot_saved)
        self._capture.recording_state_changed.connect(self._on_recording_state_changed)
        self._capture.recording_paused_changed.connect(self._on_recording_paused_changed)
        self._capture.notice.connect(lambda msg: self._notices.notify.emit(msg))

        # Tray -> Actions
        self._tray.show_wheel_triggered.connect(lambda: self._open_wheel(False))
        self._tray.show_apps_wheel_triggered.connect(lambda: self._open_apps_wheel(False))
        self._tray.capture_screenshot_triggered.connect(lambda: self._capture.request_screenshot())
        self._tray.toggle_recording_triggered.connect(lambda: self._capture.toggle_recording())
        self._tray.toggle_pause_recording_triggered.connect(self._capture.toggle_pause_recording)
        self._tray.open_captures_folder_triggered.connect(self._open_captures_folder)
        self._tray.open_settings_triggered.connect(self._open_settings)
        self._tray.toggle_pause_triggered.connect(self._on_toggle_pause)
        self._tray.toggle_ctrl_select_copy_triggered.connect(self._on_toggle_ctrl_select_copy)
        self._tray.toggle_restore_triggered.connect(self._on_toggle_restore)
        self._tray.clear_history_triggered.connect(self._on_clear_history)
        self._tray.toggle_pin_triggered.connect(self._on_pin_toggled)
        self._tray.quit_triggered.connect(self.shutdown)

    def start(self) -> None:
        self._watcher.start()
        self._triggers.start()
        self._tray.show()

        # Subtle startup toast once tray is active
        QTimer.singleShot(
            400,
            lambda: self._tray.showMessage(
                __app_name__,
                "Running in system tray. Hold Middle Mouse Button (or press Ctrl+Alt+V) to open wheel.",
                QSystemTrayIcon.MessageIcon.Information,
                3000,
            ),
        )

    def shutdown(self) -> None:
        self._copy_badge.hide()
        self._wheel.close_wheel()
        self._capture.shutdown()
        self._triggers.stop()
        self._watcher.stop()
        self._select_executor.shutdown(wait=False)
        self._tray.hide()
        self._storage.close()
        self._qt_app.quit()

    def _on_ctrl_select_copy_requested(self) -> None:
        self._select_executor.submit(self._perform_ctrl_select_copy)

    def _perform_ctrl_select_copy(self) -> None:
        settings = self._get_settings()
        if settings.paused or not settings.ctrl_select_copy_enabled:
            self._notices.selection_cancelled.emit()
            return

        fg = self._platform.get_foreground_process_name().lower()
        ignored = {app.strip().lower() for app in settings.ignored_apps if app.strip()}
        if fg and fg in ignored:
            self._notices.selection_cancelled.emit()
            return

        # Brief settle so target app commits drag selection on mouse release.
        time.sleep(0.035)
        seq_before = self._platform.get_clipboard_sequence_number()
        if not self._platform.send_copy_shortcut():
            self._notices.selection_cancelled.emit()
            return

        for _ in range(8):
            time.sleep(0.025)
            if self._platform.get_clipboard_sequence_number() != seq_before:
                item = self._watcher.poll_once()
                if item is not None:
                    label = item.text_content or item.short_label
                    self._notices.selection_copied.emit(label)
                else:
                    self._notices.selection_cancelled.emit()
                return

        self._notices.selection_cancelled.emit()

    def _on_selection_copied_ui(self, text: str) -> None:
        self._copy_badge.show_copied(text)
        self._on_item_captured()

    def _on_item_captured(self) -> None:
        if self._settings_dialog is not None and self._settings_dialog.isVisible():
            self._settings_dialog.refresh_history_list()

    def _quick_app_clip_items(self) -> list[ClipItem]:
        return [
            app.to_clip_item(idx)
            for idx, app in enumerate(self._config.settings.get_quick_apps())
        ]

    def _open_wheel(self, hold_mode: bool) -> None:
        if self._wheel.is_open:
            return
        # Capture target window BEFORE showing the wheel overlay.
        self._target_hwnd = self._platform.get_foreground_window_handle()
        items = self._storage.get_recent(limit=self._config.settings.max_history)
        self._wheel.open_at_cursor(items, hold_mode=hold_mode, mode="clipboard")

    def _open_apps_wheel(self, hold_mode: bool) -> None:
        if self._wheel.is_open:
            return
        self._target_hwnd = self._platform.get_foreground_window_handle()
        self._wheel.open_at_cursor(self._quick_app_clip_items(), hold_mode=hold_mode, mode="apps")

    def _toggle_wheel_mode(self) -> None:
        if not self._wheel.is_open:
            return
        if self._wheel.current_mode == "apps":
            items = self._storage.get_recent(limit=self._config.settings.max_history)
            self._wheel.switch_mode("clipboard", items)
        else:
            self._wheel.switch_mode("apps", self._quick_app_clip_items())

    def _on_page_requested(self, direction: int) -> None:
        if direction >= 0:
            self._wheel.next_page()
        else:
            self._wheel.prev_page()

    def _on_item_selected(self, item: ClipItem) -> None:
        self._paster.paste_item_async(item, self._target_hwnd)

    def _on_app_launched(self, item: ClipItem) -> None:
        ok = self._platform.launch_target(item.app_target, item.app_args, item.app_workdir)
        if not ok:
            self._notices.notify.emit(f"Could not launch: {item.short_label}")

    def _on_url_open_requested(self, item: ClipItem) -> None:
        url = extract_openable_url(item)
        if not url:
            return
        if not self._platform.launch_target(url):
            self._notices.notify.emit(f"Could not open URL: {item.short_label}")

    def _on_capture_action(self, action: str) -> None:
        screen = self._wheel.active_screen
        if action == "screenshot":
            self._capture.request_screenshot(screen)
        elif action == "record":
            self._capture.toggle_recording(screen)

    def _on_screenshot_saved(self, item: ClipItem, saved_path: str) -> None:
        self._on_item_captured()
        dims = f"{item.image_width}×{item.image_height}" if item.image_width > 0 else "Screenshot"
        label = f"Screenshot {dims} copied & saved" if saved_path else f"Screenshot {dims} copied"
        self._copy_badge.show_copied(label)

    def _on_recording_state_changed(self, is_recording: bool, started_monotonic: float) -> None:
        self._wheel.set_recording_state(is_recording, started_monotonic)
        self._tray.set_recording_state(is_recording)

    def _on_recording_paused_changed(self, is_paused: bool) -> None:
        self._wheel.set_recording_paused(is_paused, self._capture.recording_elapsed_seconds)
        self._tray.set_recording_paused(is_paused)

    def _open_captures_folder(self) -> None:
        kind = "recordings" if self._capture.is_recording else "screenshots"
        folder = resolve_capture_dir(kind, self._config.settings.capture_dir)
        folder.mkdir(parents=True, exist_ok=True)
        if not self._platform.open_folder(str(folder)):
            self._notices.notify.emit(f"Captures folder: {folder}")

    def _on_pin_toggled(self, item_id: int) -> None:
        self._storage.toggle_pin(item_id)
        if self._wheel.is_open and self._wheel.current_mode == "clipboard":
            items = self._storage.get_recent(limit=self._config.settings.max_history)
            self._wheel.refresh_items(items)
        if self._settings_dialog is not None and self._settings_dialog.isVisible():
            self._settings_dialog.refresh_history_list()

    def _on_delete_requested(self, item_id: int) -> None:
        if not self._storage.delete_item(item_id):
            return
        if self._wheel.is_open and self._wheel.current_mode == "clipboard":
            items = self._storage.get_recent(limit=self._config.settings.max_history)
            self._wheel.refresh_items(items)
        if self._settings_dialog is not None and self._settings_dialog.isVisible():
            self._settings_dialog.refresh_history_list()

    def _on_toggle_pause(self, paused: bool) -> None:
        self._config.settings.paused = paused
        self._config.save()
        self._tray.sync_from_settings()

    def _on_toggle_ctrl_select_copy(self, enabled: bool) -> None:
        self._config.settings.ctrl_select_copy_enabled = enabled
        self._config.save()
        self._tray.sync_from_settings()

    def _on_toggle_restore(self, restore: bool) -> None:
        self._config.settings.restore_clipboard = restore
        self._config.save()
        self._tray.sync_from_settings()

    def _on_clear_history(self, keep_pinned: bool) -> None:
        self._storage.clear_history(keep_pinned=keep_pinned)
        if self._settings_dialog is not None and self._settings_dialog.isVisible():
            self._settings_dialog.refresh_history_list()

    def _open_settings(self) -> None:
        if self._settings_dialog is None:
            self._settings_dialog = SettingsDialog(
                get_settings=self._get_settings,
                storage=self._storage,
                discover_apps_fn=self._platform.discover_installed_apps,
            )
            self._settings_dialog.settings_applied.connect(self._apply_settings)
            self._settings_dialog.clear_history_requested.connect(self._on_clear_history)
            self._settings_dialog.history_changed.connect(self._tray.sync_from_settings)
        else:
            self._settings_dialog.load_from_settings()
        self._settings_dialog.show()
        self._settings_dialog.raise_()
        self._settings_dialog.activateWindow()

    def _apply_settings(self, new_settings: Settings) -> None:
        old = self._config.settings
        if new_settings.encrypt_db != old.encrypt_db:
            self._storage.set_encryption_enabled(new_settings.encrypt_db)
        if new_settings.start_on_boot != old.start_on_boot:
            self._platform.set_start_on_boot(
                new_settings.start_on_boot,
                __app_name__,
                _startup_command(),
            )
        if new_settings.max_history < old.max_history:
            self._storage.prune_to(new_settings.max_history)

        self._config.save(new_settings)
        self._triggers.reload_hotkey()
        self._tray.sync_from_settings()


def _run_uninstaller(quiet: bool) -> int:
    from clipwheel.installer_utils import uninstall_application

    qt_app = QApplication(sys.argv)
    qt_app.setApplicationName(__app_name__)

    delete_data = False
    if not quiet:
        confirm = QMessageBox.question(
            None,
            f"Uninstall {__app_name__}",
            f"Uninstall {__app_name__} and remove its shortcuts and startup entry?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return 0

        data_ans = QMessageBox.question(
            None,
            f"Uninstall {__app_name__}",
            "Also delete your saved clipboard history and settings?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        delete_data = data_ans == QMessageBox.StandardButton.Yes

    uninstall_application(delete_user_data=delete_data)
    if not quiet:
        QMessageBox.information(
            None,
            f"Uninstall {__app_name__}",
            f"{__app_name__} has been uninstalled.",
        )
    return 0


def main() -> int:
    if "--uninstall" in sys.argv:
        return _run_uninstaller(quiet=("--quiet" in sys.argv or "/S" in sys.argv))

    mutex = _acquire_single_instance_lock()
    qt_app = QApplication(sys.argv)
    qt_app.setQuitOnLastWindowClosed(False)
    qt_app.setApplicationName(__app_name__)

    if mutex is False:
        QMessageBox.information(
            None,
            __app_name__,
            "ClipWheel is already running in your system tray.",
        )
        return 0

    app = ClipWheelApp(qt_app)
    app.start()
    return qt_app.exec()


if __name__ == "__main__":
    sys.exit(main())
