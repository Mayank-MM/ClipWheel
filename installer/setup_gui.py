"""Standalone Windows Setup Wizard for ClipWheel."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from clipwheel import __app_name__, __version__
from clipwheel.installer_utils import default_install_dir, install_from_payload


def _resource_path(rel_path: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / rel_path


def _find_payload_exe() -> Path:
    bundled = _resource_path("payload/ClipWheel.exe")
    if bundled.exists():
        return bundled
    local_dist = Path(__file__).resolve().parent.parent / "dist" / "ClipWheel.exe"
    return local_dist


class SetupWizard(QDialog):
    """Dark liquid-themed Windows installation wizard."""

    def __init__(self, payload_exe: Path) -> None:
        super().__init__(None)
        self._payload_exe = payload_exe
        self.setWindowTitle(f"{__app_name__} Setup (v{__version__})")
        self.setFixedSize(500, 390)

        icon_path = _resource_path("assets/clipwheel.ico")
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        self.setStyleSheet(
            """
            QDialog {
                background-color: #111724;
                color: #EEF3FA;
                font-family: "Segoe UI";
                font-size: 10pt;
            }
            QLabel#title {
                font-size: 16pt;
                font-weight: 700;
                color: #F4F8FF;
            }
            QLabel#subtitle {
                color: #9FB2CE;
                font-size: 9.5pt;
            }
            QLineEdit {
                background-color: #1A2334;
                border: 1px solid #2E3D58;
                border-radius: 6px;
                padding: 6px 8px;
                color: #F0F5FD;
            }
            QCheckBox {
                spacing: 8px;
                color: #DCE6F5;
            }
            QPushButton {
                background-color: #1D283B;
                border: 1px solid #314361;
                border-radius: 6px;
                padding: 7px 16px;
                color: #ECF2FC;
            }
            QPushButton:hover {
                background-color: #26354E;
            }
            QPushButton#primary {
                background-color: #2B82F6;
                border: 1px solid #4897FF;
                font-weight: 600;
                color: #FFFFFF;
            }
            QPushButton#primary:hover {
                background-color: #3B8FF8;
            }
            QProgressBar {
                background-color: #182132;
                border: 1px solid #2D3C56;
                border-radius: 5px;
                text-align: center;
                height: 14px;
            }
            QProgressBar::chunk {
                background-color: #3693FF;
                border-radius: 4px;
            }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(14)

        # Header
        header = QHBoxLayout()
        header.setSpacing(14)
        png_path = _resource_path("assets/clipwheel.png")
        if png_path.exists():
            icon_lbl = QLabel()
            pix = QPixmap(str(png_path)).scaled(
                52,
                52,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            icon_lbl.setPixmap(pix)
            header.addWidget(icon_lbl)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel(f"Install {__app_name__}")
        title_lbl.setObjectName("title")
        sub_lbl = QLabel(
            f"Version {__version__} • Local clipboard history & liquid-glass radial wheel"
        )
        sub_lbl.setObjectName("subtitle")
        title_col.addWidget(title_lbl)
        title_col.addWidget(sub_lbl)
        header.addLayout(title_col)
        header.addStretch()
        root.addLayout(header)

        # Install path picker
        root.addWidget(QLabel("Install location:"))
        path_row = QHBoxLayout()
        self._dir_edit = QLineEdit(str(default_install_dir()))
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._browse_dir)
        path_row.addWidget(self._dir_edit)
        path_row.addWidget(browse_btn)
        root.addLayout(path_row)

        # Options
        self._start_menu_check = QCheckBox("Create Start Menu shortcut")
        self._start_menu_check.setChecked(True)
        self._desktop_check = QCheckBox("Create Desktop shortcut")
        self._desktop_check.setChecked(False)
        self._boot_check = QCheckBox("Start ClipWheel automatically when Windows starts")
        self._boot_check.setChecked(True)
        self._launch_check = QCheckBox("Launch ClipWheel after installation")
        self._launch_check.setChecked(True)

        root.addWidget(self._start_menu_check)
        root.addWidget(self._desktop_check)
        root.addWidget(self._boot_check)
        root.addWidget(self._launch_check)

        self._status_lbl = QLabel("")
        self._status_lbl.setObjectName("subtitle")
        self._progress = QProgressBar()
        self._progress.setRange(0, 100)
        self._progress.setValue(0)
        self._progress.setVisible(False)
        root.addWidget(self._status_lbl)
        root.addWidget(self._progress)

        root.addStretch()

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self._cancel_btn = QPushButton("Cancel")
        self._cancel_btn.clicked.connect(self.reject)
        self._install_btn = QPushButton("Install")
        self._install_btn.setObjectName("primary")
        self._install_btn.clicked.connect(self._on_install)
        btn_row.addWidget(self._cancel_btn)
        btn_row.addWidget(self._install_btn)
        root.addLayout(btn_row)

    def _browse_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            f"Choose {__app_name__} Install Folder",
            self._dir_edit.text(),
        )
        if chosen:
            path = Path(chosen)
            if path.name.lower() != __app_name__.lower():
                path = path / __app_name__
            self._dir_edit.setText(str(path))

    def _on_install(self) -> None:
        if not self._payload_exe.exists():
            QMessageBox.critical(
                self,
                "Missing Installer Payload",
                f"Could not find ClipWheel.exe payload at:\n{self._payload_exe}",
            )
            return

        install_dir = Path(self._dir_edit.text().strip() or str(default_install_dir()))
        self._install_btn.setEnabled(False)
        self._cancel_btn.setEnabled(False)
        self._progress.setVisible(True)
        self._progress.setValue(25)
        self._status_lbl.setText("Installing ClipWheel and creating shortcuts...")
        QApplication.processEvents()

        try:
            installed_exe = install_from_payload(
                payload_exe=self._payload_exe,
                install_dir=install_dir,
                create_start_menu=self._start_menu_check.isChecked(),
                create_desktop=self._desktop_check.isChecked(),
                start_on_boot=self._boot_check.isChecked(),
            )
            self._progress.setValue(100)
            self._status_lbl.setText(f"Installed cleanly to {installed_exe}")
            QApplication.processEvents()

            if self._launch_check.isChecked():
                subprocess.Popen(
                    [str(installed_exe)],
                    cwd=str(installed_exe.parent),
                    close_fds=True,
                )

            QMessageBox.information(
                self,
                f"{__app_name__} Installed",
                f"{__app_name__} v{__version__} was installed successfully.\n\n"
                "You can uninstall it anytime from Windows Settings -> Installed apps.",
            )
            self.accept()
        except Exception as exc:
            self._install_btn.setEnabled(True)
            self._cancel_btn.setEnabled(True)
            self._progress.setVisible(False)
            self._status_lbl.setText("")
            QMessageBox.critical(self, "Installation Failed", str(exc))


def main() -> int:
    payload = _find_payload_exe()
    silent = ("--silent" in sys.argv) or ("/S" in sys.argv)

    if silent:
        if not payload.exists():
            return 1
        installed_exe = install_from_payload(
            payload_exe=payload,
            install_dir=default_install_dir(),
            create_start_menu=True,
            create_desktop=False,
            start_on_boot=True,
        )
        if "--no-launch" not in sys.argv:
            subprocess.Popen([str(installed_exe)], cwd=str(installed_exe.parent), close_fds=True)
        return 0

    app = QApplication(sys.argv)
    wizard = SetupWizard(payload)
    wizard.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
