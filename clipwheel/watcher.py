"""Background clipboard watcher with privacy filtering and ignore lists."""

from __future__ import annotations

import threading
import time
from typing import Callable, Optional

from clipwheel.config import Settings
from clipwheel.models import ClipItem
from clipwheel.platform.base import ClipboardSnapshot, PlatformBackend
from clipwheel.storage import ClipboardStorage


class ClipboardWatcher:
    """Watches OS clipboard updates and persists allowed items to storage."""

    def __init__(
        self,
        platform: PlatformBackend,
        storage: ClipboardStorage,
        get_settings: Callable[[], Settings],
        on_item_captured: Optional[Callable[[ClipItem], None]] = None,
    ) -> None:
        self._platform = platform
        self._storage = storage
        self._get_settings = get_settings
        self._on_item_captured = on_item_captured

        self._running = False
        self._listener_handle: object = None
        self._last_seq: int = -1
        self._suppress_until: float = 0.0
        self._lock = threading.Lock()
        self._debounce_timer: Optional[threading.Timer] = None

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            self._last_seq = self._platform.get_clipboard_sequence_number()
            self._listener_handle = self._platform.start_clipboard_listener(
                self._on_os_clipboard_event
            )

    def stop(self) -> None:
        with self._lock:
            self._running = False
            if self._debounce_timer is not None:
                self._debounce_timer.cancel()
                self._debounce_timer = None
            handle = self._listener_handle
            self._listener_handle = None
        if handle is not None:
            self._platform.stop_clipboard_listener(handle)

    def suppress_for(self, seconds: float = 0.6) -> None:
        """Temporarily ignore clipboard updates caused by our own paste/restore."""
        with self._lock:
            self._suppress_until = max(self._suppress_until, time.monotonic() + seconds)
            self._last_seq = self._platform.get_clipboard_sequence_number()

    def _on_os_clipboard_event(self) -> None:
        with self._lock:
            if not self._running:
                return
            if self._debounce_timer is not None:
                self._debounce_timer.cancel()
            # Short 40ms coalesce avoids reading half-written multi-format clipboard sets.
            self._debounce_timer = threading.Timer(0.04, self.poll_once)
            self._debounce_timer.daemon = True
            self._debounce_timer.start()

    def poll_once(self) -> Optional[ClipItem]:
        """Inspect current clipboard if sequence changed and capture if allowed."""
        settings = self._get_settings()
        if settings.paused:
            self._last_seq = self._platform.get_clipboard_sequence_number()
            return None

        with self._lock:
            if time.monotonic() < self._suppress_until:
                self._last_seq = self._platform.get_clipboard_sequence_number()
                return None

        seq = self._platform.get_clipboard_sequence_number()
        if seq == self._last_seq:
            return None

        snapshot = self._platform.read_clipboard(max_retries=5)
        if snapshot is None:
            return None

        self._last_seq = snapshot.sequence_number
        return self.process_snapshot(snapshot, settings)

    def process_snapshot(
        self,
        snapshot: ClipboardSnapshot,
        settings: Settings,
    ) -> Optional[ClipItem]:
        """Validate privacy rules and save snapshot to storage."""
        if settings.paused or snapshot.excluded:
            return None

        ignored = {app.strip().lower() for app in settings.ignored_apps if app.strip()}
        owner = (snapshot.owner_process or "").lower()
        fg = (snapshot.foreground_process or "").lower()
        if (owner and owner in ignored) or (fg and fg in ignored):
            return None

        source_app = owner or fg
        item: Optional[ClipItem] = None

        if snapshot.image_png_bytes and snapshot.text is None:
            item = self._storage.add_image(
                image_png_bytes=snapshot.image_png_bytes,
                source_app=source_app,
                max_history=settings.max_history,
            )
        elif snapshot.text is not None or snapshot.html is not None:
            text_val = snapshot.text or ""
            if text_val == "" and snapshot.html:
                text_val = "(HTML content)"
            if text_val or snapshot.html:
                item = self._storage.add_text(
                    text=text_val,
                    html=snapshot.html,
                    source_app=source_app,
                    max_history=settings.max_history,
                )

        if item is not None and self._on_item_captured is not None:
            try:
                self._on_item_captured(item)
            except Exception:
                pass
        return item
