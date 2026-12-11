# ClipWheel

ClipWheel runs quietly in the Windows system tray and saves everything you copy—plain text, rich HTML formatting, screenshots, and images—into a private local SQLite history. Hold the **Middle Mouse Button** (or press `Ctrl+Alt+V`) anywhere to open a blurred, water-transparent radial wheel right around your cursor without stealing focus from your active app: move toward a slice to preview it, release to auto-paste directly into editors, browsers, or chat apps (with optional automatic clipboard restore), scroll or press `Tab` to flip through older pages, and hold `Ctrl` while drag-selecting text to copy selections automatically without pressing `Ctrl+C`. It also supports pinning favorite items, ignoring password managers and Windows clipboard exclusion flags, optional DPAPI/Fernet encryption at rest, and dark/light themes—100% offline with zero network access.

## Screenshots

| Dark Theme (Liquid Glass) | Light Theme (Liquid Glass) |
| :---: | :---: |
| ![ClipWheel Dark Theme](docs/wheel-dark.png) | ![ClipWheel Light Theme](docs/wheel-light.png) |

<p align="center">
  <img src="docs/settings.png" alt="ClipWheel Settings Dialog" width="520" />
</p>

## 1. Project Structure

```text
Copypaste/
├── main.py                         # Application entry point, single-instance guard, wires all services
├── requirements.txt                # Python dependencies
├── README.md                       # Architecture, setup, PyInstaller packaging, and test checklist
├── clipwheel/
│   ├── __init__.py                 # Package metadata (__app_name__, __version__)
│   ├── config.py                   # Persistent Settings dataclass & JSON ConfigManager (%LOCALAPPDATA%\ClipWheel)
│   ├── models.py                   # ClipItem, ClipType (text, html, image), preview label formatters
│   ├── storage.py                  # Thread-safe SQLite + compressed PNG/thumbnail storage + optional DPAPI/Fernet encryption
│   ├── watcher.py                  # Background clipboard monitor with privacy filters & self-write suppression
│   ├── triggers.py                 # pynput global middle-button hold (200ms) + click replay + hotkey/Esc/Tab hooks
│   ├── paster.py                   # Non-stealing paste coordinator (Ctrl+V injection, clipboard restore, manual fallback)
│   ├── platform/
│   │   ├── __init__.py             # Platform backend factory (get_platform_backend)
│   │   ├── base.py                 # Abstract PlatformBackend interface for easy OS swapping
│   │   └── win32.py                # Windows 10/11 backend (clipboard formats, exclusion flags, SendInput, DPAPI, Run key)
│   └── ui/
│       ├── __init__.py
│       ├── wheel_math.py           # Pure polar geometry, dead-zone detection, monitor clamping, paging math
│       ├── wheel.py                # Non-activating PySide6 radial wheel overlay with animations & dark/light themes
│       ├── hover_badge.py          # Click-through floating pill confirming Ctrl+select auto-copy
│       ├── settings_dialog.py      # Tabbed Settings & Pin/History manager dialog
│       └── tray.py                 # System tray icon, pause/restore toggles, pin menu, clear history actions
└── tests/
    ├── test_storage.py             # Deduplication, pinning, pruning, encryption migration
    ├── test_watcher.py             # Exclusion flags, ignored apps, pause & self-suppression
    ├── test_wheel_math.py          # Clockwise slice math, dead zone, screen edge clamping, paging
    ├── test_triggers.py            # Middle-click replay vs 200ms hold state machine, Esc absorb, hotkey parser
    ├── test_paster.py              # Paste + clipboard restore + manual-paste fallback
    └── test_win32_media.py         # Win32 DIB <-> PNG conversion & browser image+HTML precedence
```

---

## 2. Run Instructions

### Prerequisites
- Windows 10 or Windows 11
- Python 3.11+

### Setup & Run
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

### Standalone Wheel Preview (Fake Data)
To preview the radial wheel UI by itself with sample items:
```powershell
python -m clipwheel.ui.wheel
```

### Run Automated Tests
```powershell
pytest -v
```

---

## 3. Package as a Single `.exe` (PyInstaller)

1. Install PyInstaller inside your virtual environment:
   ```powershell
   pip install pyinstaller
   ```

2. Build a single windowless executable (`--onefile --noconsole`):
   ```powershell
   pyinstaller --noconfirm --clean --onefile --windowed `
     --name ClipWheel `
     --hidden-import pynput.keyboard._win32 `
     --hidden-import pynput.mouse._win32 `
     --hidden-import win32timezone `
     main.py
   ```
   > **Note:** Including `--hidden-import pynput.keyboard._win32` and `--hidden-import pynput.mouse._win32` ensures PyInstaller bundles `pynput`'s dynamic Win32 backends.

3. Output binary will be at `dist\ClipWheel.exe`.
   - Double-click `dist\ClipWheel.exe` to launch into the system tray.
   - Data is stored locally in `%LOCALAPPDATA%\ClipWheel\` (`settings.json`, `history.db`, `images\`, `thumbs\`, and `key.dpapi` if encryption at rest is enabled).
   - If Windows Defender SmartScreen flags a newly built unsigned binary, choose **More info -> Run anyway** (or sign the `.exe` with a code-signing certificate for distribution).

---

## 4. Feature & Edge-Case Verification Checklist

### Clipboard Capture & Storage
- [ ] Copy plain text in Notepad -> appears at 12 o'clock (top slice) on the wheel.
- [ ] Copy formatted HTML text from Chrome/Word -> saved as `HTML`; pasting into Word preserves formatting, pasting into Notepad pastes plain text.
- [ ] Take a screenshot (`Win+Shift+S` or `PrintScreen`) and copy an image from a browser -> saved as `IMAGE` with a thumbnail on the slice and larger preview in the hub.
- [ ] Copy an exact duplicate item -> existing entry moves back to the top slice without creating a duplicate.
- [ ] Copy >100 items -> unpinned history stays capped at 100 while pinned items remain preserved.

### Radial Wheel & Triggers
- [ ] Quick middle-click (`< 200 ms`) on a browser link opens a new tab normally; quick middle-click on a page toggles autoscroll normally.
- [ ] Hold middle mouse button (`>= 200 ms`) -> wheel fades/scales in smoothly (`< 150 ms`) centered on the cursor without triggering autoscroll or opening links.
- [ ] Hold `Ctrl` and drag-select text with the mouse -> automatically copies selection on mouse release (`Ctrl+Click` without drag remains unaffected).
- [ ] Move mouse in any direction -> corresponding slice grows and center hub shows full preview.
- [ ] Release middle button in the center dead zone, or press `Esc` -> closes without pasting.
- [ ] Scroll mouse wheel or press `Tab` while wheel is open -> pages through items beyond 8 without scrolling the app underneath.
- [ ] Test on a secondary monitor with different DPI scaling (e.g. 100% vs 150%) -> wheel renders centered on cursor and avoids clipping at screen edges.

### Paste & Compatibility
- [ ] Select an item -> pastes automatically via `Ctrl+V` into **Notepad**, **VS Code**, **Word**, **Chrome/Edge**, **Slack**, **Discord**, **WhatsApp**, and **Telegram** without stealing focus beforehand.
- [ ] Enable **Restore Clipboard After Paste** -> original clipboard content is restored ~220 ms after pasting.
- [ ] Disable **Auto-paste** (or test in an elevated admin window where UIPI blocks `SendInput`) -> selected item stays on clipboard so manual `Ctrl+V` still works.

### Tray, Settings & Privacy
- [ ] Toggle **Pause Capture** from tray -> icon dims and new copies are ignored until resumed.
- [ ] Copy a password from **KeePassXC / Bitwarden / 1Password** (or any app in Ignored Apps, or an item marked `ExcludeClipboardContentFromMonitorProcessing`) -> never captured.
- [ ] Toggle **Encrypt stored text & images at rest** -> `history.db` text/HTML fields become `CWENC1:...` ciphertext and media files become encrypted blobs using Windows DPAPI.
- [ ] Enable **Start ClipWheel automatically when Windows starts** -> writes `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\ClipWheel`.
- [ ] Use **Clear Unpinned** vs **Clear All** -> pinned items survive unpinned clear; image files on disk are deleted when cleared.
