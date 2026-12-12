"""OS abstraction layer definitions."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable, Optional


@dataclass(slots=True)
class MonitorRect:
    """Logical/physical geometry for a display monitor."""

    x: int
    y: int
    width: int
    height: int
    device_pixel_ratio: float = 1.0


@dataclass(slots=True)
class ClipboardSnapshot:
    """Normalized clipboard payload read from the OS."""

    sequence_number: int
    text: Optional[str] = None
    html: Optional[str] = None
    image_png_bytes: Optional[bytes] = None
    image_width: int = 0
    image_height: int = 0
    excluded: bool = False
    owner_process: str = ""
    foreground_process: str = ""


@dataclass(slots=True)
class RawClipboardData:
    """Opaque raw clipboard formats for lossless save/restore."""

    formats: dict[int | str, bytes] = field(default_factory=dict)


class PlatformBackend(ABC):
    """Interface for OS-specific clipboard, windowing, and input operations."""

    @abstractmethod
    def get_clipboard_sequence_number(self) -> int:
        """Return monotonic OS clipboard sequence number."""

    @abstractmethod
    def read_clipboard(self, max_retries: int = 5) -> Optional[ClipboardSnapshot]:
        """Read current clipboard contents with retry/backoff on lock."""

    @abstractmethod
    def write_clipboard(
        self,
        text: Optional[str] = None,
        html: Optional[str] = None,
        image_png_bytes: Optional[bytes] = None,
        max_retries: int = 5,
    ) -> bool:
        """Write clipboard contents with retry/backoff."""

    @abstractmethod
    def snapshot_raw_clipboard(self, max_retries: int = 5) -> Optional[RawClipboardData]:
        """Capture all current clipboard formats for later restoration."""

    @abstractmethod
    def restore_raw_clipboard(self, raw: RawClipboardData, max_retries: int = 5) -> bool:
        """Restore previously captured raw clipboard formats."""

    @abstractmethod
    def get_foreground_window_handle(self) -> int:
        """Return native handle of the currently focused window."""

    @abstractmethod
    def get_foreground_process_name(self) -> str:
        """Return lowercase executable name of the foreground window."""

    @abstractmethod
    def restore_foreground_window(self, hwnd: int) -> bool:
        """Ensure target window retains focus if needed."""

    @abstractmethod
    def send_paste_shortcut(self) -> bool:
        """Synthesize OS paste keystroke (Ctrl+V on Windows)."""

    def send_copy_shortcut(self) -> bool:
        """Synthesize OS copy keystroke (Ctrl+C on Windows)."""
        return False

    @abstractmethod
    def send_middle_click(self, x: int, y: int, extra_info: int = 0) -> bool:
        """Synthesize a normal middle mouse click at (x, y)."""

    @abstractmethod
    def get_cursor_pos(self) -> tuple[int, int]:
        """Return global screen cursor coordinates in pixels."""

    @abstractmethod
    def get_monitor_for_point(self, x: int, y: int) -> MonitorRect:
        """Return monitor bounds containing (x, y)."""

    @abstractmethod
    def set_window_no_activate(self, win_id: int) -> None:
        """Configure native window flags so it never steals keyboard focus."""

    @abstractmethod
    def start_clipboard_listener(self, on_change: Callable[[], None]) -> object:
        """Start native clipboard change notifications; returns an opaque handle."""

    @abstractmethod
    def stop_clipboard_listener(self, handle: object) -> None:
        """Stop native clipboard change notifications."""

    @abstractmethod
    def protect_bytes(self, data: bytes) -> bytes:
        """Encrypt bytes using OS user-scoped protection (e.g. DPAPI)."""

    @abstractmethod
    def unprotect_bytes(self, data: bytes) -> bytes:
        """Decrypt bytes protected via protect_bytes."""

    @abstractmethod
    def set_start_on_boot(self, enabled: bool, app_name: str, command: str) -> bool:
        """Enable or disable running the app on OS login."""

    @abstractmethod
    def is_start_on_boot(self, app_name: str) -> bool:
        """Check whether the app is configured to run on OS login."""

    def set_window_click_through(self, win_id: int) -> None:
        """Configure native window flags so mouse hit-testing passes straight through."""
        return None

    def send_x1_click(self, x: int, y: int, extra_info: int = 0) -> bool:
        """Synthesize a mouse Back (X1) click at (x, y)."""
        return False

    def launch_target(self, target: str, args: str = "", working_dir: str = "") -> bool:
        """Launch an application, shortcut, folder, or URL."""
        return False

    def discover_installed_apps(self) -> list[tuple[str, str]]:
        """Return list of (display_name, target_path) for installed apps."""
        return []

    def set_window_exclude_from_capture(self, win_id: int) -> bool:
        """Exclude a native overlay window from screen captures/screenshots when supported."""
        return False

    def open_folder(self, path: str) -> bool:
        """Open a folder in the OS file manager."""
        return False
