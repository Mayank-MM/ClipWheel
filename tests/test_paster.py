"""Unit tests for PasteCoordinator clipboard write, restore, and fallback."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from clipwheel.config import Settings
from clipwheel.paster import PasteCoordinator
from clipwheel.platform.base import (
    ClipboardSnapshot,
    MonitorRect,
    PlatformBackend,
    RawClipboardData,
)
from clipwheel.storage import ClipboardStorage
from clipwheel.watcher import ClipboardWatcher


class MockPastePlatform(PlatformBackend):
    def __init__(self, paste_ok: bool = True) -> None:
        self.paste_ok = paste_ok
        self.events: list[tuple] = []
        self.raw_snapshot = RawClipboardData(formats={"__unicode_text__": b"original"})

    def get_clipboard_sequence_number(self) -> int:
        return 10

    def read_clipboard(self, max_retries: int = 5) -> Optional[ClipboardSnapshot]:
        return None

    def write_clipboard(
        self,
        text: Optional[str] = None,
        html: Optional[str] = None,
        image_png_bytes: Optional[bytes] = None,
        max_retries: int = 5,
    ) -> bool:
        self.events.append(("write", text, html, image_png_bytes is not None))
        return True

    def snapshot_raw_clipboard(self, max_retries: int = 5) -> Optional[RawClipboardData]:
        self.events.append(("snapshot",))
        return self.raw_snapshot

    def restore_raw_clipboard(self, raw: RawClipboardData, max_retries: int = 5) -> bool:
        self.events.append(("restore", raw.formats))
        return True

    def get_foreground_window_handle(self) -> int:
        return 42

    def get_foreground_process_name(self) -> str:
        return "code.exe"

    def restore_foreground_window(self, hwnd: int) -> bool:
        self.events.append(("focus", hwnd))
        return True

    def send_paste_shortcut(self) -> bool:
        self.events.append(("ctrl_v", self.paste_ok))
        return self.paste_ok

    def send_middle_click(self, x: int, y: int, extra_info: int = 0) -> bool:
        return True

    def get_cursor_pos(self) -> tuple[int, int]:
        return (0, 0)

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


def test_paste_with_restore(tmp_path: Path) -> None:
    platform = MockPastePlatform(paste_ok=True)
    storage = ClipboardStorage(tmp_path)
    settings = Settings(restore_clipboard=True, auto_paste=True)
    watcher = ClipboardWatcher(platform, storage, lambda: settings)
    paster = PasteCoordinator(
        platform,
        storage,
        watcher,
        lambda: settings,
        paste_settle_sec=0.0,
        restore_delay_sec=0.0,
    )
    try:
        item = storage.add_text("pasted snippet", html="<b>pasted snippet</b>")
        res = paster.paste_item(item, target_hwnd=999)
        assert res.copied is True
        assert res.pasted is True
        assert res.restored is True
        assert [e[0] for e in platform.events] == ["snapshot", "write", "focus", "ctrl_v", "restore"]
        assert platform.events[1] == ("write", "pasted snippet", "<b>pasted snippet</b>", False)
    finally:
        storage.close()


def test_paste_fallback_leaves_item_on_clipboard(tmp_path: Path) -> None:
    platform = MockPastePlatform(paste_ok=False)
    storage = ClipboardStorage(tmp_path)
    settings = Settings(restore_clipboard=True, auto_paste=True)
    watcher = ClipboardWatcher(platform, storage, lambda: settings)
    notices: list[str] = []
    paster = PasteCoordinator(
        platform,
        storage,
        watcher,
        lambda: settings,
        on_fallback_notice=notices.append,
        paste_settle_sec=0.0,
        restore_delay_sec=0.0,
    )
    try:
        item = storage.add_text("manual paste fallback")
        res = paster.paste_item(item, target_hwnd=999)
        assert res.copied is True
        assert res.pasted is False
        assert res.restored is False
        assert len(notices) == 1
        assert [e[0] for e in platform.events] == ["snapshot", "write", "focus", "ctrl_v"]
    finally:
        storage.close()
