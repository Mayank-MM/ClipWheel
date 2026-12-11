"""Unit tests for Windows install/uninstall helpers."""

from __future__ import annotations

from pathlib import Path
import winreg

from clipwheel.installer_utils import install_from_payload, uninstall_application


def test_install_and_uninstall_roundtrip(tmp_path: Path) -> None:
    payload = tmp_path / "payload" / "ClipWheel.exe"
    payload.parent.mkdir(parents=True, exist_ok=True)
    payload.write_bytes(b"MZ_FAKE_BINARY")

    install_dir = tmp_path / "Programs" / "ClipWheel"
    start_lnk = tmp_path / "StartMenu" / "ClipWheel.lnk"
    desktop_lnk = tmp_path / "Desktop" / "ClipWheel.lnk"
    data_dir = tmp_path / "AppData" / "ClipWheel"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "settings.json").write_text("{}", encoding="utf-8")

    test_uninstall_reg = r"Software\ClipWheelTest\Uninstall\ClipWheel"
    test_run_reg = r"Software\ClipWheelTest\Run"

    try:
        installed_exe = install_from_payload(
            payload_exe=payload,
            install_dir=install_dir,
            create_start_menu=True,
            create_desktop=True,
            start_on_boot=True,
            start_menu_path=start_lnk,
            desktop_path=desktop_lnk,
            uninstall_reg_path=test_uninstall_reg,
            run_reg_path=test_run_reg,
        )

        assert installed_exe.exists()
        assert installed_exe.read_bytes() == b"MZ_FAKE_BINARY"
        assert start_lnk.exists()
        assert desktop_lnk.exists()

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, test_uninstall_reg) as k:
            display_name, _ = winreg.QueryValueEx(k, "DisplayName")
            uninstall_cmd, _ = winreg.QueryValueEx(k, "UninstallString")
            assert display_name == "ClipWheel"
            assert "--uninstall" in uninstall_cmd

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, test_run_reg) as k:
            run_val, _ = winreg.QueryValueEx(k, "ClipWheel")
            assert str(installed_exe) in run_val

        uninstall_application(
            install_dir=install_dir,
            delete_user_data=True,
            start_menu_path=start_lnk,
            desktop_path=desktop_lnk,
            uninstall_reg_path=test_uninstall_reg,
            run_reg_path=test_run_reg,
            data_dir=data_dir,
            schedule_self_delete=False,
        )

        assert not install_dir.exists()
        assert not start_lnk.exists()
        assert not desktop_lnk.exists()
        assert not data_dir.exists()
    finally:
        for sub in (
            r"Software\ClipWheelTest\Uninstall\ClipWheel",
            r"Software\ClipWheelTest\Uninstall",
            r"Software\ClipWheelTest\Run",
            r"Software\ClipWheelTest",
        ):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
            except OSError:
                pass
