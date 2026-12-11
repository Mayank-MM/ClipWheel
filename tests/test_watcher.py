"""Unit tests for ClipboardWatcher privacy and ignore filtering."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from clipwheel.config import Settings
from clipwheel.platform.base import (
    ClipboardSnapshot,
    MonitorRect,
    PlatformBackend,
    RawClipboardData,
)
from clipwheel.storage import ClipboardStorage
from clipwheel.watcher import ClipboardWatcher


class FakePlatform(PlatformBackend):
    def __init__(self) -> None:
        self.seq = 1
        self.snapshot: Optional[ClipboardSnapshot] = None

    def get_clipboard_sequence_number(self) -> int:
        return self.seq

    def read_clipboard(self, max_retries: int = 5) -> Optional[ClipboardSnapshot]:
        return self.snapshot

    def write_clipboard(
        self,
        text: Optional[str] = None,
        html: Optional[str] = None,
        image_png_bytes: Optional[bytes] = None,
        max_retries: int = 5,
    ) -> bool:
        return True

    def snapshot_raw_clipboard(self, max_retries: int = 5) -> Optional[RawClipboardData]:
        return RawClipboardData()

    def restore_raw_clipboard(self, raw: RawClipboardData, max_retries: int = 5) -> bool:
        return True

    def get_foreground_window_handle(self) -> int:
        return 1234

    def get_foreground_process_name(self) -> str:
        return "notepad.exe"

    def restore_foreground_window(self, hwnd: int) -> bool:
        return True

    def send_paste_shortcut(self) -> bool:
        return True

    def send_middle_click(self, x: int, y: int, extra_info: int = 0) -> bool:
        return True

    def get_cursor_pos(self) -> tuple[int, int]:
        return (500, 500)

    def get_monitor_for_point(self, x: int, y: int) -> MonitorRect:
        return MonitorRect(0, 0, 1920, 1080, 1.0)

    def set_window_no_activate(self, win_id: int) -> None:
        pass

    def start_clipboard_listener(self, on_change: Callable[[], None]) -> object:
        return object()

    def stop_clipboard_listener(self, handle: object) -> None:
        pass

    def protect_bytes(self, data: bytes) -> bytes:
        return data

    def unprotect_bytes(self, data: bytes) -> bytes:
        return data

    def set_start_on_boot(self, enabled: bool, app_name: str, command: str) -> bool:
        return True

    def is_start_on_boot(self, app_name: str) -> bool:
        return False


def test_watcher_respects_privacy_and_pause(tmp_path: Path) -> None:
    platform = FakePlatform()
    storage = ClipboardStorage(tmp_path)
    settings = Settings()
    watcher = ClipboardWatcher(platform, storage, lambda: settings)

    try:
        # Normal capture
        platform.seq = 2
        platform.snapshot = ClipboardSnapshot(
            sequence_number=2,
            text="hello world",
            foreground_process="notepad.exe",
        )
        assert watcher.poll_once() is not None
        assert storage.count_items() == 1

        # Excluded flag from OS
        platform.seq = 3
        platform.snapshot = ClipboardSnapshot(
            sequence_number=3,
            text="top-secret-password",
            excluded=True,
            foreground_process="chrome.exe",
        )
        assert watcher.poll_once() is None
        assert storage.count_items() == 1

        # Ignored app (password manager)
        platform.seq = 4
        platform.snapshot = ClipboardSnapshot(
            sequence_number=4,
            text="hunter2",
            owner_process="Bitwarden.exe",
            foreground_process="Bitwarden.exe",
        )
        assert watcher.poll_once() is None
        assert storage.count_items() == 1

        # Paused toggle
        settings.paused = True
        platform.seq = 5
        platform.snapshot = ClipboardSnapshot(
            sequence_number=5,
            text="ignored while paused",
            foreground_process="notepad.exe",
        )
        assert watcher.poll_once() is None
        assert storage.count_items() == 1

        # Suppressed self-write
        settings.paused = False
        watcher.suppress_for(1.0)
        platform.seq = 6
        platform.snapshot = ClipboardSnapshot(
            sequence_number=6,
            text="self restored",
            foreground_process="notepad.exe",
        )
        assert watcher.poll_once() is None
        assert storage.count_items() == 1
    finally:
        storage.close()
