"""Non-focus-stealing paste coordinator with clipboard restore and fallback."""

from __future__ import annotations

from dataclasses import dataclass
import threading
import time
from typing import Callable, Optional

from clipwheel.config import Settings
from clipwheel.models import ClipItem, ClipType
from clipwheel.platform.base import PlatformBackend, RawClipboardData
from clipwheel.storage import ClipboardStorage
from clipwheel.watcher import ClipboardWatcher


@dataclass(slots=True)
class PasteResult:
    """Outcome of pasting a selected clipboard item."""

    copied: bool
    pasted: bool
    restored: bool = False
    fallback_notice: str = ""


class PasteCoordinator:
    """Writes selected ClipItem to OS clipboard, pastes into target window, and optionally restores."""

    def __init__(
        self,
        platform: PlatformBackend,
        storage: ClipboardStorage,
        watcher: ClipboardWatcher,
        get_settings: Callable[[], Settings],
        on_fallback_notice: Optional[Callable[[str], None]] = None,
        paste_settle_sec: float = 0.04,
        restore_delay_sec: float = 0.22,
    ) -> None:
        self._platform = platform
        self._storage = storage
        self._watcher = watcher
        self._get_settings = get_settings
        self._on_fallback_notice = on_fallback_notice
        self._paste_settle_sec = paste_settle_sec
        self._restore_delay_sec = restore_delay_sec
        self._paste_lock = threading.Lock()

    def paste_item_async(self, item: ClipItem, target_hwnd: int) -> None:
        t = threading.Thread(
            target=self.paste_item,
            args=(item, target_hwnd),
            name="ClipWheelPaster",
            daemon=True,
        )
        t.start()

    def paste_item(self, item: ClipItem, target_hwnd: int) -> PasteResult:
        with self._paste_lock:
            settings = self._get_settings()
            self._watcher.suppress_for(1.2)

            saved_raw: Optional[RawClipboardData] = None
            if settings.auto_paste and settings.restore_clipboard:
                saved_raw = self._platform.snapshot_raw_clipboard(max_retries=5)

            wrote = self._write_item_to_clipboard(item)
            if not wrote:
                notice = "Clipboard is locked by another app. Try again."
                self._notify(notice)
                return PasteResult(copied=False, pasted=False, fallback_notice=notice)

            if item.id is not None:
                self._storage.mark_used(item.id)

            if not settings.auto_paste:
                return PasteResult(
                    copied=True,
                    pasted=False,
                    fallback_notice="Copied to clipboard (auto-paste disabled).",
                )

            if target_hwnd:
                self._platform.restore_foreground_window(target_hwnd)
            if self._paste_settle_sec > 0:
                time.sleep(self._paste_settle_sec)

            sent = self._platform.send_paste_shortcut()
            if not sent:
                # Fallback: leave selected item on clipboard so user can paste manually.
                notice = "Auto-paste failed — item copied to clipboard, press Ctrl+V."
                self._notify(notice)
                return PasteResult(copied=True, pasted=False, fallback_notice=notice)

            restored = False
            if settings.restore_clipboard and saved_raw is not None and saved_raw.formats:
                if self._restore_delay_sec > 0:
                    time.sleep(self._restore_delay_sec)
                self._watcher.suppress_for(0.6)
                restored = self._platform.restore_raw_clipboard(saved_raw, max_retries=5)

            return PasteResult(copied=True, pasted=True, restored=restored)

    def _write_item_to_clipboard(self, item: ClipItem) -> bool:
        if item.clip_type == ClipType.IMAGE:
            img_bytes = self._storage.load_image_bytes(item)
            if not img_bytes:
                return False
            return self._platform.write_clipboard(image_png_bytes=img_bytes, max_retries=5)
        if item.clip_type == ClipType.HTML:
            return self._platform.write_clipboard(
                text=item.text_content or "",
                html=item.html_content,
                max_retries=5,
            )
        return self._platform.write_clipboard(
            text=item.text_content or "",
            max_retries=5,
        )

    def _notify(self, message: str) -> None:
        if self._on_fallback_notice is not None and message:
            try:
                self._on_fallback_notice(message)
            except Exception:
                pass
