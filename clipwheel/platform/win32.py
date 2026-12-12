"""Windows 10/11 implementation of PlatformBackend."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import io
import os
from pathlib import Path
import struct
import threading
import time
from typing import Callable, Optional
import winreg

from PIL import Image
import pywintypes
import win32api
import win32clipboard
import win32con
import win32gui
import win32process

from clipwheel.platform.base import (
    ClipboardSnapshot,
    MonitorRect,
    PlatformBackend,
    RawClipboardData,
)

# Magic dwExtraInfo tag used to distinguish synthetic replayed middle-clicks
# from physical user clicks in global hooks.
SYNTHETIC_INPUT_TAG = 0x434C5748  # "CLWH"

WM_CLIPBOARDUPDATE = 0x031D
HWND_MESSAGE = wintypes.HWND(-3)

EXCLUSION_FORMAT_NAMES = {
    "ExcludeClipboardContentFromMonitorProcessing",
    "Clipboard Viewer Ignore",
}
CLIPBOARD_POLICY_FORMATS = {
    "CanIncludeInClipboardHistory",
    "CanUploadToCloudClipboard",
}

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
XBUTTON1_DATA = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_EXTENDEDKEY = 0x0001

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080

MONITOR_DEFAULTTONEAREST = 2


# ---------------------------------------------------------------------------
# ctypes structures & declarations
# ---------------------------------------------------------------------------

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_union",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("_union", _INPUT_UNION),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)

try:
    shcore = ctypes.WinDLL("shcore", use_last_error=True)
except OSError:
    shcore = None

user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT

user32.GetClipboardSequenceNumber.argtypes = []
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD

user32.GetClipboardOwner.argtypes = []
user32.GetClipboardOwner.restype = wintypes.HWND

user32.AddClipboardFormatListener.argtypes = [wintypes.HWND]
user32.AddClipboardFormatListener.restype = wintypes.BOOL

user32.RemoveClipboardFormatListener.argtypes = [wintypes.HWND]
user32.RemoveClipboardFormatListener.restype = wintypes.BOOL

user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HMONITOR

user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = wintypes.BOOL

user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT

user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = wintypes.SHORT

if hasattr(user32, "SetWindowLongPtrW"):
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t

if shcore is not None:
    try:
        shcore.GetDpiForMonitor.argtypes = [
            wintypes.HMONITOR,
            ctypes.c_int,
            ctypes.POINTER(wintypes.UINT),
            ctypes.POINTER(wintypes.UINT),
        ]
        shcore.GetDpiForMonitor.restype = ctypes.c_long
    except AttributeError:
        shcore = None

crypt32.CryptProtectData.argtypes = [
    ctypes.POINTER(DATA_BLOB),
    wintypes.LPCWSTR,
    ctypes.POINTER(DATA_BLOB),
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(DATA_BLOB),
]
crypt32.CryptProtectData.restype = wintypes.BOOL

crypt32.CryptUnprotectData.argtypes = [
    ctypes.POINTER(DATA_BLOB),
    ctypes.POINTER(wintypes.LPWSTR),
    ctypes.POINTER(DATA_BLOB),
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(DATA_BLOB),
]
crypt32.CryptUnprotectData.restype = wintypes.BOOL

kernel32.LocalFree.argtypes = [ctypes.c_void_p]
kernel32.LocalFree.restype = ctypes.c_void_p


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _process_name_from_hwnd(hwnd: int) -> str:
    """Resolve lowercase executable basename from an HWND."""
    if not hwnd:
        return ""
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if not pid:
            return ""
        handle = win32api.OpenProcess(
            win32con.PROCESS_QUERY_LIMITED_INFORMATION,
            False,
            pid,
        )
        try:
            exe_path = win32process.GetModuleFileNameEx(handle, 0)
            return os.path.basename(exe_path).lower()
        finally:
            win32api.CloseHandle(handle)
    except Exception:
        return ""


def _dib_to_png_bytes(dib_bytes: bytes) -> Optional[tuple[bytes, int, int]]:
    """Convert raw CF_DIB / CF_DIBV5 bytes into PNG bytes and dimensions."""
    if len(dib_bytes) < 16:
        return None
    bi_size = struct.unpack_from("<I", dib_bytes, 0)[0]
    if bi_size == 12 and len(dib_bytes) >= 12:
        bit_count = struct.unpack_from("<H", dib_bytes, 10)[0]
        palette_entries = (1 << bit_count) if bit_count <= 8 else 0
        offset = 14 + bi_size + palette_entries * 3
    elif bi_size >= 40 and len(dib_bytes) >= 40:
        bit_count = struct.unpack_from("<H", dib_bytes, 14)[0]
        compression = struct.unpack_from("<I", dib_bytes, 16)[0]
        clr_used = struct.unpack_from("<I", dib_bytes, 32)[0]
        if clr_used == 0 and bit_count <= 8:
            clr_used = 1 << bit_count
        mask_bytes = 12 if (bi_size == 40 and compression == 3) else 0
        offset = 14 + bi_size + mask_bytes + clr_used * 4
    else:
        return None

    file_size = 14 + len(dib_bytes)
    bmp_header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, offset)
    bmp_bytes = bmp_header + dib_bytes
    with Image.open(io.BytesIO(bmp_bytes)) as img:
        img.load()
        out = io.BytesIO()
        if img.mode not in ("RGB", "RGBA"):
            converted = img.convert("RGBA" if "A" in img.getbands() else "RGB")
        else:
            converted = img
        width, height = converted.size
        converted.save(out, format="PNG", optimize=True)
        return out.getvalue(), width, height


def _png_bytes_to_dib(png_bytes: bytes) -> Optional[bytes]:
    """Convert PNG bytes to CF_DIB bytes (BMP without 14-byte file header)."""
    with Image.open(io.BytesIO(png_bytes)) as img:
        img.load()
        # Classic Win32 apps expect 24-bit RGB BMP in CF_DIB for broadest compatibility.
        if img.mode in ("RGBA", "LA", "PA"):
            bg = Image.new("RGB", img.size, (255, 255, 255))
            alpha = img.split()[-1]
            bg.paste(img.convert("RGB"), mask=alpha)
            rgb = bg
        else:
            rgb = img.convert("RGB")
        buf = io.BytesIO()
        rgb.save(buf, format="BMP")
        bmp_data = buf.getvalue()
        if len(bmp_data) <= 14:
            return None
        return bmp_data[14:]


class _ClipboardListenerThread:
    """Message-only Win32 window listening for WM_CLIPBOARDUPDATE."""

    def __init__(self, on_change: Callable[[], None]) -> None:
        self._on_change = on_change
        self._hwnd: int = 0
        self._ready = threading.Event()
        self._stop_requested = False
        self._thread = threading.Thread(
            target=self._run,
            name="ClipWheelWin32ClipboardListener",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def stop(self) -> None:
        self._stop_requested = True
        hwnd = self._hwnd
        if hwnd:
            try:
                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread.is_alive():
            self._thread.join(timeout=1.5)

    def _wnd_proc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_CLIPBOARDUPDATE:
            try:
                self._on_change()
            except Exception:
                pass
            return 0
        if msg == win32con.WM_CLOSE:
            user32.RemoveClipboardFormatListener(hwnd)
            win32gui.DestroyWindow(hwnd)
            return 0
        if msg == win32con.WM_DESTROY:
            win32gui.PostQuitMessage(0)
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    def _run(self) -> None:
        wc = win32gui.WNDCLASS()
        wc.lpfnWndProc = self._wnd_proc
        wc.lpszClassName = f"ClipWheelClipboardListener_{id(self)}"
        wc.hInstance = win32api.GetModuleHandle(None)
        try:
            class_atom = win32gui.RegisterClass(wc)
        except Exception:
            self._ready.set()
            return

        try:
            self._hwnd = win32gui.CreateWindowEx(
                0,
                class_atom,
                "ClipWheelClipboardListener",
                0,
                0,
                0,
                0,
                0,
                -3,  # HWND_MESSAGE
                0,
                wc.hInstance,
                None,
            )
            user32.AddClipboardFormatListener(self._hwnd)
        finally:
            self._ready.set()

        if not self._hwnd:
            return

        if self._stop_requested:
            win32gui.PostMessage(self._hwnd, win32con.WM_CLOSE, 0, 0)

        try:
            win32gui.PumpMessages()
        except Exception:
            pass
        finally:
            try:
                win32gui.UnregisterClass(class_atom, wc.hInstance)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# WindowsPlatformBackend
# ---------------------------------------------------------------------------


class WindowsPlatformBackend(PlatformBackend):
    """Win32 implementation of PlatformBackend."""

    RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"

    def __init__(self) -> None:
        self._cf_html = win32clipboard.RegisterClipboardFormat("HTML Format")
        self._cf_png = win32clipboard.RegisterClipboardFormat("PNG")
        self._lock = threading.Lock()

    def _open_clipboard_with_retry(self, max_retries: int = 5) -> bool:
        delay = 0.015
        for attempt in range(max_retries):
            try:
                win32clipboard.OpenClipboard()
                return True
            except pywintypes.error:
                if attempt == max_retries - 1:
                    return False
                time.sleep(delay)
                delay = min(0.25, delay * 2)
        return False

    def get_clipboard_sequence_number(self) -> int:
        return int(user32.GetClipboardSequenceNumber())

    def _is_clipboard_excluded(self) -> bool:
        fmt = 0
        while True:
            try:
                fmt = win32clipboard.EnumClipboardFormats(fmt)
            except pywintypes.error:
                break
            if fmt == 0:
                break
            if fmt >= 0xC000:
                try:
                    name = win32clipboard.GetClipboardFormatName(fmt)
                except pywintypes.error:
                    continue
                if name in EXCLUSION_FORMAT_NAMES:
                    return True
                if name in CLIPBOARD_POLICY_FORMATS:
                    try:
                        raw = win32clipboard.GetClipboardData(fmt)
                        if isinstance(raw, (bytes, bytearray)) and len(raw) >= 4:
                            val = struct.unpack_from("<I", raw, 0)[0]
                            if val == 0:
                                return True
                    except Exception:
                        pass
        return False

    def read_clipboard(self, max_retries: int = 5) -> Optional[ClipboardSnapshot]:
        with self._lock:
            seq = self.get_clipboard_sequence_number()
            owner_hwnd = user32.GetClipboardOwner()
            owner_proc = _process_name_from_hwnd(owner_hwnd)
            fg_proc = self.get_foreground_process_name()

            if not self._open_clipboard_with_retry(max_retries=max_retries):
                return None

            try:
                if self._is_clipboard_excluded():
                    return ClipboardSnapshot(
                        sequence_number=seq,
                        excluded=True,
                        owner_process=owner_proc,
                        foreground_process=fg_proc,
                    )

                text: Optional[str] = None
                html: Optional[str] = None
                image_png_bytes: Optional[bytes] = None
                image_width = 0
                image_height = 0

                if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                    try:
                        val = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                        if isinstance(val, str) and val != "":
                            text = val
                    except Exception:
                        pass

                if win32clipboard.IsClipboardFormatAvailable(self._cf_html):
                    try:
                        raw_html = win32clipboard.GetClipboardData(self._cf_html)
                        if isinstance(raw_html, bytes):
                            html = raw_html.decode("utf-8", errors="replace").rstrip("\x00")
                        elif isinstance(raw_html, str):
                            html = raw_html.rstrip("\x00")
                    except Exception:
                        pass

                # Read image formats when plain text is absent (browsers often attach
                # an <img ...> HTML Format wrapper alongside copied images).
                if text is None:
                    if win32clipboard.IsClipboardFormatAvailable(self._cf_png):
                        try:
                            raw_png = win32clipboard.GetClipboardData(self._cf_png)
                            if isinstance(raw_png, (bytes, bytearray)) and len(raw_png) > 0:
                                with Image.open(io.BytesIO(raw_png)) as im:
                                    im.load()
                                    image_width, image_height = im.size
                                    out = io.BytesIO()
                                    im.save(out, format="PNG", optimize=True)
                                    image_png_bytes = out.getvalue()
                        except Exception:
                            image_png_bytes = None

                    if image_png_bytes is None:
                        for dib_fmt in (win32con.CF_DIBV5, win32con.CF_DIB):
                            if win32clipboard.IsClipboardFormatAvailable(dib_fmt):
                                try:
                                    raw_dib = win32clipboard.GetClipboardData(dib_fmt)
                                    if isinstance(raw_dib, (bytes, bytearray)):
                                        decoded = _dib_to_png_bytes(bytes(raw_dib))
                                        if decoded is not None:
                                            image_png_bytes, image_width, image_height = decoded
                                            break
                                except Exception:
                                    continue

                return ClipboardSnapshot(
                    sequence_number=seq,
                    text=text,
                    html=html,
                    image_png_bytes=image_png_bytes,
                    image_width=image_width,
                    image_height=image_height,
                    excluded=False,
                    owner_process=owner_proc,
                    foreground_process=fg_proc,
                )
            finally:
                try:
                    win32clipboard.CloseClipboard()
                except pywintypes.error:
                    pass

    def write_clipboard(
        self,
        text: Optional[str] = None,
        html: Optional[str] = None,
        image_png_bytes: Optional[bytes] = None,
        max_retries: int = 5,
    ) -> bool:
        with self._lock:
            if not self._open_clipboard_with_retry(max_retries=max_retries):
                return False
            try:
                win32clipboard.EmptyClipboard()
                if text is not None:
                    win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
                if html is not None:
                    win32clipboard.SetClipboardData(self._cf_html, html.encode("utf-8"))
                if image_png_bytes is not None:
                    win32clipboard.SetClipboardData(self._cf_png, image_png_bytes)
                    dib = _png_bytes_to_dib(image_png_bytes)
                    if dib is not None:
                        win32clipboard.SetClipboardData(win32con.CF_DIB, dib)
                return True
            except Exception:
                return False
            finally:
                try:
                    win32clipboard.CloseClipboard()
                except pywintypes.error:
                    pass

    def snapshot_raw_clipboard(self, max_retries: int = 5) -> Optional[RawClipboardData]:
        with self._lock:
            if not self._open_clipboard_with_retry(max_retries=max_retries):
                return None
            saved: dict[int | str, bytes] = {}
            try:
                fmt = 0
                # Skip GDI handle formats that cannot be safely serialized as raw bytes
                skip_formats = {
                    win32con.CF_BITMAP,
                    win32con.CF_PALETTE,
                    win32con.CF_METAFILEPICT,
                    win32con.CF_ENHMETAFILE,
                    win32con.CF_OWNERDISPLAY,
                }
                while True:
                    fmt = win32clipboard.EnumClipboardFormats(fmt)
                    if fmt == 0:
                        break
                    if fmt in skip_formats:
                        continue
                    try:
                        data = win32clipboard.GetClipboardData(fmt)
                    except Exception:
                        continue
                    key: int | str = fmt
                    if fmt >= 0xC000:
                        try:
                            key = win32clipboard.GetClipboardFormatName(fmt)
                        except Exception:
                            key = fmt
                    if isinstance(data, str):
                        saved[key] = data.encode("utf-16le")
                        # Mark text format clearly via key or store str directly;
                        # since RawClipboardData accepts bytes, decode back for CF_UNICODETEXT.
                        if fmt == win32con.CF_UNICODETEXT:
                            saved["__unicode_text__"] = data.encode("utf-8")
                            saved.pop(key, None)
                    elif isinstance(data, (bytes, bytearray)):
                        saved[key] = bytes(data)
                return RawClipboardData(formats=saved)
            finally:
                try:
                    win32clipboard.CloseClipboard()
                except pywintypes.error:
                    pass

    def restore_raw_clipboard(self, raw: RawClipboardData, max_retries: int = 5) -> bool:
        with self._lock:
            if not self._open_clipboard_with_retry(max_retries=max_retries):
                return False
            try:
                win32clipboard.EmptyClipboard()
                for key, payload in raw.formats.items():
                    try:
                        if key == "__unicode_text__":
                            win32clipboard.SetClipboardData(
                                win32con.CF_UNICODETEXT,
                                payload.decode("utf-8"),
                            )
                        elif isinstance(key, str):
                            fmt_id = win32clipboard.RegisterClipboardFormat(key)
                            win32clipboard.SetClipboardData(fmt_id, payload)
                        elif isinstance(key, int):
                            if key == win32con.CF_TEXT:
                                win32clipboard.SetClipboardData(key, payload)
                            else:
                                win32clipboard.SetClipboardData(key, payload)
                    except Exception:
                        continue
                return True
            except Exception:
                return False
            finally:
                try:
                    win32clipboard.CloseClipboard()
                except pywintypes.error:
                    pass

    def get_foreground_window_handle(self) -> int:
        return int(win32gui.GetForegroundWindow() or 0)

    def get_foreground_process_name(self) -> str:
        return _process_name_from_hwnd(self.get_foreground_window_handle())

    def restore_foreground_window(self, hwnd: int) -> bool:
        if not hwnd:
            return False
        current = self.get_foreground_window_handle()
        if current == hwnd:
            return True
        try:
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)
            return True
        except Exception:
            return False

    def _keyboard_input(self, vk: int, key_up: bool = False) -> INPUT:
        flags = KEYEVENTF_KEYUP if key_up else 0
        scan = user32.MapVirtualKeyW(vk, 0)
        return INPUT(
            type=INPUT_KEYBOARD,
            ki=KEYBDINPUT(
                wVk=vk,
                wScan=scan,
                dwFlags=flags,
                time=0,
                dwExtraInfo=SYNTHETIC_INPUT_TAG,
            ),
        )

    def send_paste_shortcut(self) -> bool:
        inputs: list[INPUT] = []
        # Release any interfering modifiers (e.g. if a hotkey trigger just fired).
        for mod_vk in (
            win32con.VK_MENU,
            win32con.VK_LMENU,
            win32con.VK_RMENU,
            win32con.VK_SHIFT,
            win32con.VK_LSHIFT,
            win32con.VK_RSHIFT,
            win32con.VK_LWIN,
            win32con.VK_RWIN,
        ):
            if user32.GetAsyncKeyState(mod_vk) & 0x8000:
                inputs.append(self._keyboard_input(mod_vk, key_up=True))

        ctrl_already_down = bool(user32.GetAsyncKeyState(win32con.VK_CONTROL) & 0x8000)
        if not ctrl_already_down:
            inputs.append(self._keyboard_input(win32con.VK_CONTROL, key_up=False))
        inputs.append(self._keyboard_input(ord("V"), key_up=False))
        inputs.append(self._keyboard_input(ord("V"), key_up=True))
        inputs.append(self._keyboard_input(win32con.VK_CONTROL, key_up=True))

        arr = (INPUT * len(inputs))(*inputs)
        sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
        return sent == len(inputs)

    def send_copy_shortcut(self) -> bool:
        inputs: list[INPUT] = []
        for mod_vk in (
            win32con.VK_MENU,
            win32con.VK_LMENU,
            win32con.VK_RMENU,
            win32con.VK_SHIFT,
            win32con.VK_LSHIFT,
            win32con.VK_RSHIFT,
            win32con.VK_LWIN,
            win32con.VK_RWIN,
        ):
            if user32.GetAsyncKeyState(mod_vk) & 0x8000:
                inputs.append(self._keyboard_input(mod_vk, key_up=True))

        ctrl_physically_down = bool(
            (user32.GetAsyncKeyState(win32con.VK_CONTROL) & 0x8000)
            or (user32.GetAsyncKeyState(win32con.VK_LCONTROL) & 0x8000)
            or (user32.GetAsyncKeyState(win32con.VK_RCONTROL) & 0x8000)
        )
        if not ctrl_physically_down:
            inputs.append(self._keyboard_input(win32con.VK_CONTROL, key_up=False))
        inputs.append(self._keyboard_input(ord("C"), key_up=False))
        inputs.append(self._keyboard_input(ord("C"), key_up=True))
        if not ctrl_physically_down:
            inputs.append(self._keyboard_input(win32con.VK_CONTROL, key_up=True))

        arr = (INPUT * len(inputs))(*inputs)
        sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
        return sent == len(inputs)

    def _send_mouse_click(
        self,
        x: int,
        y: int,
        down_flag: int,
        up_flag: int,
        mouse_data: int = 0,
        extra_info: int = SYNTHETIC_INPUT_TAG,
    ) -> bool:
        vx = win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN)
        vy = win32api.GetSystemMetrics(win32con.SM_YVIRTUALSCREEN)
        vw = max(1, win32api.GetSystemMetrics(win32con.SM_CXVIRTUALSCREEN))
        vh = max(1, win32api.GetSystemMetrics(win32con.SM_CYVIRTUALSCREEN))
        nx = int(((x - vx) * 65535) / max(1, vw - 1))
        ny = int(((y - vy) * 65535) / max(1, vh - 1))

        down = INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(
                dx=nx,
                dy=ny,
                mouseData=mouse_data,
                dwFlags=down_flag | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time=0,
                dwExtraInfo=extra_info,
            ),
        )
        up = INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(
                dx=nx,
                dy=ny,
                mouseData=mouse_data,
                dwFlags=up_flag | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time=0,
                dwExtraInfo=extra_info,
            ),
        )
        arr = (INPUT * 2)(down, up)
        sent = user32.SendInput(2, arr, ctypes.sizeof(INPUT))
        return sent == 2

    def send_middle_click(self, x: int, y: int, extra_info: int = SYNTHETIC_INPUT_TAG) -> bool:
        return self._send_mouse_click(
            x,
            y,
            MOUSEEVENTF_MIDDLEDOWN,
            MOUSEEVENTF_MIDDLEUP,
            extra_info=extra_info,
        )

    def send_x1_click(self, x: int, y: int, extra_info: int = SYNTHETIC_INPUT_TAG) -> bool:
        return self._send_mouse_click(
            x,
            y,
            MOUSEEVENTF_XDOWN,
            MOUSEEVENTF_XUP,
            mouse_data=XBUTTON1_DATA,
            extra_info=extra_info,
        )

    def get_cursor_pos(self) -> tuple[int, int]:
        pt = win32api.GetCursorPos()
        return int(pt[0]), int(pt[1])

    def get_monitor_for_point(self, x: int, y: int) -> MonitorRect:
        pt = wintypes.POINT(int(x), int(y))
        hmon = user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            w = win32api.GetSystemMetrics(win32con.SM_CXSCREEN)
            h = win32api.GetSystemMetrics(win32con.SM_CYSCREEN)
            return MonitorRect(0, 0, w, h, 1.0)

        dpr = 1.0
        if shcore is not None:
            dpi_x = wintypes.UINT(96)
            dpi_y = wintypes.UINT(96)
            if shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
                dpr = max(1.0, dpi_x.value / 96.0)

        rc = info.rcMonitor
        return MonitorRect(
            x=rc.left,
            y=rc.top,
            width=rc.right - rc.left,
            height=rc.bottom - rc.top,
            device_pixel_ratio=dpr,
        )

    def set_window_no_activate(self, win_id: int) -> None:
        if not win_id:
            return
        try:
            if hasattr(user32, "SetWindowLongPtrW"):
                style = user32.GetWindowLongPtrW(win_id, GWL_EXSTYLE)
                user32.SetWindowLongPtrW(
                    win_id,
                    GWL_EXSTYLE,
                    style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
                )
            else:
                style = win32gui.GetWindowLong(win_id, GWL_EXSTYLE)
                win32gui.SetWindowLong(
                    win_id,
                    GWL_EXSTYLE,
                    style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
                )
        except Exception:
            pass

    def set_window_click_through(self, win_id: int) -> None:
        if not win_id:
            return
        try:
            extra = WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT
            if hasattr(user32, "SetWindowLongPtrW"):
                style = user32.GetWindowLongPtrW(win_id, GWL_EXSTYLE)
                user32.SetWindowLongPtrW(win_id, GWL_EXSTYLE, style | extra)
            else:
                style = win32gui.GetWindowLong(win_id, GWL_EXSTYLE)
                win32gui.SetWindowLong(win_id, GWL_EXSTYLE, style | extra)
        except Exception:
            pass

    def start_clipboard_listener(self, on_change: Callable[[], None]) -> object:
        listener = _ClipboardListenerThread(on_change)
        listener.start()
        return listener

    def stop_clipboard_listener(self, handle: object) -> None:
        if isinstance(handle, _ClipboardListenerThread):
            handle.stop()

    def protect_bytes(self, data: bytes) -> bytes:
        if not data:
            return b""
        buf = (ctypes.c_byte * len(data)).from_buffer_copy(data)
        in_blob = DATA_BLOB(len(data), buf)
        out_blob = DATA_BLOB()
        if not crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "ClipWheelKey",
            None,
            None,
            None,
            0x01,  # CRYPTPROTECT_UI_FORBIDDEN
            ctypes.byref(out_blob),
        ):
            raise OSError("CryptProtectData failed")
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            kernel32.LocalFree(out_blob.pbData)

    def unprotect_bytes(self, data: bytes) -> bytes:
        if not data:
            return b""
        buf = (ctypes.c_byte * len(data)).from_buffer_copy(data)
        in_blob = DATA_BLOB(len(data), buf)
        out_blob = DATA_BLOB()
        if not crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            None,
            None,
            None,
            0x01,  # CRYPTPROTECT_UI_FORBIDDEN
            ctypes.byref(out_blob),
        ):
            raise OSError("CryptUnprotectData failed")
        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            kernel32.LocalFree(out_blob.pbData)

    def set_start_on_boot(self, enabled: bool, app_name: str, command: str) -> bool:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                self.RUN_REG_PATH,
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                if enabled:
                    winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, command)
                else:
                    try:
                        winreg.DeleteValue(key, app_name)
                    except FileNotFoundError:
                        pass
            return True
        except OSError:
            return False

    def is_start_on_boot(self, app_name: str) -> bool:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                self.RUN_REG_PATH,
                0,
                winreg.KEY_READ,
            ) as key:
                val, _ = winreg.QueryValueEx(key, app_name)
                return bool(val)
        except FileNotFoundError:
            return False
        except OSError:
            return False

    def launch_target(self, target: str, args: str = "", working_dir: str = "") -> bool:
        target = target.strip()
        if not target:
            return False
        try:
            win32api.ShellExecute(
                0,
                "open",
                target,
                args.strip() or None,
                working_dir.strip() or None,
                win32con.SW_SHOWNORMAL,
            )
            return True
        except Exception:
            if not args.strip():
                try:
                    os.startfile(target)
                    return True
                except Exception:
                    return False
            return False

    def discover_installed_apps(self) -> list[tuple[str, str]]:
        skip_tokens = ("uninstall", "remove ", "readme", "release notes", "manual", "license", "help")
        roots = [
            Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
            Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        ]
        found: dict[str, tuple[str, str]] = {}
        for root in roots:
            if not str(root) or not root.exists():
                continue
            for lnk in root.rglob("*.lnk"):
                stem = lnk.stem.strip()
                low = stem.lower()
                if not stem or any(tok in low for tok in skip_tokens):
                    continue
                if low not in found:
                    found[low] = (stem, str(lnk))
        return sorted(found.values(), key=lambda pair: pair[0].lower())

    def set_window_exclude_from_capture(self, win_id: int) -> bool:
        if not win_id:
            return False
        try:
            # WDA_EXCLUDEFROMCAPTURE (0x11): invisible to capture APIs on Win10 2004+/11.
            return bool(user32.SetWindowDisplayAffinity(win_id, 0x11))
        except Exception:
            return False

    def open_folder(self, path: str) -> bool:
        target = Path(path)
        if not target.exists():
            return False
        try:
            os.startfile(str(target))
            return True
        except Exception:
            return False
