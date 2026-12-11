"""Windows install, shortcut, Add/Remove Programs, and uninstall helpers."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Optional
import winreg

from clipwheel import __app_name__, __version__
from clipwheel.config import default_data_dir

UNINSTALL_REG_PATH = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{__app_name__}"
RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"


def default_install_dir() -> Path:
    """Return standard per-user Windows installation folder."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "Programs" / __app_name__
    return Path.home() / "AppData" / "Local" / "Programs" / __app_name__


def start_menu_shortcut_path() -> Path:
    app_data = os.environ.get("APPDATA")
    base = Path(app_data) if app_data else (Path.home() / "AppData" / "Roaming")
    return base / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{__app_name__}.lnk"


def desktop_shortcut_path() -> Path:
    user_profile = os.environ.get("USERPROFILE")
    base = Path(user_profile) if user_profile else Path.home()
    return base / "Desktop" / f"{__app_name__}.lnk"


def create_shortcut(
    lnk_path: Path,
    target_path: Path,
    working_dir: Optional[Path] = None,
    icon_path: Optional[Path] = None,
    description: str = "Liquid-glass radial clipboard history manager",
) -> None:
    """Create a Windows .lnk shortcut using WScript.Shell COM."""
    import win32com.client

    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    shell = win32com.client.Dispatch("WScript.Shell")
    shortcut = shell.CreateShortcut(str(lnk_path))
    shortcut.TargetPath = str(target_path)
    shortcut.WorkingDirectory = str(working_dir or target_path.parent)
    shortcut.IconLocation = f"{icon_path or target_path},0"
    shortcut.Description = description
    shortcut.Save()


def register_uninstall_entry(
    install_dir: Path,
    exe_path: Path,
    version: str = __version__,
    reg_path: str = UNINSTALL_REG_PATH,
) -> None:
    """Register ClipWheel in Windows Settings -> Installed apps (HKCU)."""
    size_kb = max(1, exe_path.stat().st_size // 1024) if exe_path.exists() else 40960
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, __app_name__)
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, version)
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, "Mayank-MM")
        winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, f'"{exe_path}",0')
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, f'"{exe_path}" --uninstall')
        winreg.SetValueEx(
            key,
            "QuietUninstallString",
            0,
            winreg.REG_SZ,
            f'"{exe_path}" --uninstall --quiet',
        )
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, int(size_kb))


def unregister_uninstall_entry(reg_path: str = UNINSTALL_REG_PATH) -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, reg_path)
    except FileNotFoundError:
        pass


def set_startup_entry(
    enabled: bool,
    exe_path: Optional[Path] = None,
    reg_path: str = RUN_REG_PATH,
    value_name: str = __app_name__,
) -> None:
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE) as key:
        if enabled and exe_path is not None:
            winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, f'"{exe_path}"')
        else:
            try:
                winreg.DeleteValue(key, value_name)
            except FileNotFoundError:
                pass


def stop_running_instances(exclude_pid: Optional[int] = None) -> int:
    """Terminate running ClipWheel.exe (or main.py) instances gracefully."""
    if sys.platform != "win32":
        return 0
    own_pid = exclude_pid or os.getpid()
    stopped = 0
    try:
        # Query processes via WMI/PowerShell without external psutil dependency.
        ps_cmd = (
            "Get-CimInstance Win32_Process | "
            "Where-Object { ($_.Name -eq 'ClipWheel.exe') -or "
            "($_.Name -match '^pythonw?\\.exe$' -and $_.CommandLine -match 'main\\.py') } | "
            "Select-Object -ExpandProperty ProcessId"
        )
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=5,
        )
        pids = []
        for line in out.splitlines():
            line = line.strip()
            if line.isdigit():
                pid = int(line)
                if pid != own_pid:
                    pids.append(pid)
        for pid in pids:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=5,
            )
            stopped += 1
        if stopped:
            time.sleep(0.35)
    except Exception:
        pass
    return stopped


def install_from_payload(
    payload_exe: Path,
    install_dir: Path,
    create_start_menu: bool = True,
    create_desktop: bool = False,
    start_on_boot: bool = True,
    start_menu_path: Optional[Path] = None,
    desktop_path: Optional[Path] = None,
    uninstall_reg_path: str = UNINSTALL_REG_PATH,
    run_reg_path: str = RUN_REG_PATH,
) -> Path:
    """Copy ClipWheel.exe into `install_dir` and configure shortcuts & registry."""
    if not payload_exe.exists():
        raise FileNotFoundError(f"Installer payload missing: {payload_exe}")

    stop_running_instances()
    install_dir.mkdir(parents=True, exist_ok=True)
    target_exe = install_dir / f"{__app_name__}.exe"
    shutil.copy2(payload_exe, target_exe)

    if create_start_menu:
        create_shortcut(start_menu_path or start_menu_shortcut_path(), target_exe)
    if create_desktop:
        create_shortcut(desktop_path or desktop_shortcut_path(), target_exe)

    set_startup_entry(start_on_boot, target_exe, reg_path=run_reg_path)
    register_uninstall_entry(install_dir, target_exe, reg_path=uninstall_reg_path)
    return target_exe


def uninstall_application(
    install_dir: Optional[Path] = None,
    delete_user_data: bool = False,
    start_menu_path: Optional[Path] = None,
    desktop_path: Optional[Path] = None,
    uninstall_reg_path: str = UNINSTALL_REG_PATH,
    run_reg_path: str = RUN_REG_PATH,
    data_dir: Optional[Path] = None,
    schedule_self_delete: bool = True,
) -> None:
    """Remove ClipWheel shortcuts, registry entries, and installed binary."""
    stop_running_instances()

    for lnk in (
        start_menu_path or start_menu_shortcut_path(),
        desktop_path or desktop_shortcut_path(),
    ):
        try:
            lnk.unlink(missing_ok=True)
        except OSError:
            pass

    set_startup_entry(False, None, reg_path=run_reg_path)
    unregister_uninstall_entry(reg_path=uninstall_reg_path)

    if delete_user_data:
        target_data = data_dir or default_data_dir()
        shutil.rmtree(target_data, ignore_errors=True)

    target_install = install_dir or (
        Path(sys.executable).parent if getattr(sys, "frozen", False) else default_install_dir()
    )
    if target_install.exists():
        if getattr(sys, "frozen", False) and schedule_self_delete:
            # Wait briefly for this running exe to exit, then remove install folder.
            cmd = f'ping 127.0.0.1 -n 3 > nul & rmdir /s /q "{target_install}"'
            subprocess.Popen(
                ["cmd.exe", "/c", cmd],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0),
                close_fds=True,
            )
        else:
            shutil.rmtree(target_install, ignore_errors=True)
