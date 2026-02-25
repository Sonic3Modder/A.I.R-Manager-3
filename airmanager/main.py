from PyQt6.QtWidgets import *  # type:ignore
from PyQt6.QtCore import *  # type:ignore
from PyQt6.QtGui import *  # type:ignore
import platform
import os
import requests
import zipfile
import tarfile
import shutil
import psutil

os.makedirs("Instances", exist_ok=True)
os_var = platform.system()

ASSET_NAMES = {
    "Windows": "sonic3air_game.zip",
    "Linux":   "sonic3air_game.tar.gz",
    "Darwin":  None,
}

GITHUB_RELEASES_API = "https://api.github.com/repos/Eukaryot/sonic3air/releases"


def get_latest_download_url() -> tuple[str, str]:
    asset_name = ASSET_NAMES.get(os_var)
    if asset_name is None:
        raise RuntimeError(f"Unsupported OS: {os_var}")

    resp = requests.get(GITHUB_RELEASES_API, timeout=15)
    resp.raise_for_status()
    releases = resp.json()

    for release in releases:
        if release.get("prerelease") or release.get("draft"):
            continue
        for asset in release.get("assets", []):
            if asset["name"] == asset_name:
                return asset["browser_download_url"], asset_name

    raise RuntimeError("Could not find a stable release asset for your OS.")


class Downloader(QThread):
    progress = pyqtSignal(int)
    status   = pyqtSignal(str)
    finished = pyqtSignal()
    error    = pyqtSignal(str)

    def __init__(self, instance_path: str):
        super().__init__()
        self.instance_path = instance_path

    def run(self):
        try:
            self.status.emit("Fetching latest release info from GitHub…")
            self.progress.emit(0)
            url, filename = get_latest_download_url()

            archive_path = os.path.join(self.instance_path, filename)

            self.status.emit(f"Downloading {filename}…")
            with requests.get(url, stream=True, timeout=60) as r:
                r.raise_for_status()
                total = int(r.headers.get("Content-Length", 0))
                downloaded = 0
                with open(archive_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)
                            downloaded += len(chunk)
                            if total:
                                pct = int(downloaded / total * 90)
                                self.progress.emit(pct)

            self.status.emit("Extracting files…")
            self.progress.emit(90)

            if filename.endswith(".zip"):
                with zipfile.ZipFile(archive_path, "r") as zf:
                    zf.extractall(self.instance_path)
            elif filename.endswith(".tar.gz"):
                with tarfile.open(archive_path, "r:gz") as tf:
                    tf.extractall(self.instance_path)

            os.remove(archive_path)
            self.progress.emit(100)
            self.status.emit("Done!")
            QApplication.beep()
            self.finished.emit()

        except Exception as e:
            self.error.emit(str(e))


class DownloadDialog(QDialog):
    def __init__(self, instance_path: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Downloading Sonic 3 A.I.R.")
        self.setFixedWidth(420)
        self.setModal(True)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)

        self.title_lbl = QLabel("<b>Setting up instance…</b>")
        layout.addWidget(self.title_lbl)

        self.status_lbl = QLabel("Initialising…")
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)

        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        layout.addWidget(self.bar)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        layout.addWidget(self.cancel_btn, alignment=Qt.AlignmentFlag.AlignRight)

        self.worker = Downloader(instance_path)
        self.worker.progress.connect(self.bar.setValue)
        self.worker.status.connect(self.status_lbl.setText)
        self.worker.finished.connect(self.on_finished)
        self.worker.error.connect(self.on_error)
        self.worker.start()

    def on_finished(self):
        self.cancel_btn.setText("Close")
        self.cancel_btn.clicked.disconnect()
        self.cancel_btn.clicked.connect(self.accept)

    def on_error(self, msg: str):
        QMessageBox.critical(self, "Download Failed", msg)
        self.reject()

    def reject(self):
        if self.worker.isRunning():
            self.worker.terminate()
            self.worker.wait()
        super().reject()


class PaddedItemDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width(), size.height() + 13)


class Main(QMainWindow):

    # ✅ NEW: detect running processes
    def is_s3air_running(self):
        for proc in psutil.process_iter(['name', 'exe']):
            try:
                name = (proc.info['name'] or "").lower()
                exe  = (proc.info['exe'] or "").lower()

                if "sonic3air" in name or "sonic3air" in exe:
                    return True
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return False

    # ✅ NEW: update button state
    def update_play_button_state(self):
        running = self.is_s3air_running()
        self.playtbtn.setDisabled(running)
        self.playtbtn.setText("Running…" if running else "   Play   ")

    def __init__(self):
        super().__init__()

        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        layout = QVBoxLayout()
        top_row = QHBoxLayout()
        central_widget.setLayout(layout)

        self.create_new = QPushButton("Create New Instance")
        self.create_new.setStyleSheet("QPushButton { padding: 10px 16px; font-size: 12px; }")
        self.create_new.clicked.connect(self.create_instance)


        top_row.addWidget(self.create_new)
        top_row.addStretch()

        self.playtbtn = QPushButton("   Play   ")
        self.playtbtn.setStyleSheet("QPushButton { padding: 10px 16px; font-size: 12px; }")
        self.playtbtn.clicked.connect(
            lambda: self.run_s3air(
                self.instance_list.currentItem().text()
                if self.instance_list.currentItem() else None
            )
        )
        top_row.addWidget(self.playtbtn)
        layout.addLayout(top_row)

        self.instance_list = QListWidget()
        self.instance_list.setItemDelegate(PaddedItemDelegate(self.instance_list))
        layout.addWidget(self.instance_list)

        self.instances_path = os.path.join(os.getcwd(), "Instances")
        self.watcher = QFileSystemWatcher()
        self.watcher.addPath(self.instances_path)
        self.watcher.directoryChanged.connect(self.refresh_instances)

        self.refresh_instances()

        self.setWindowTitle("A.I.R Manager 3 - Instances")
        self.setGeometry(100, 100, 400, 300)

        # ✅ NEW: timer to keep checking running processes
        self.process_timer = QTimer(self)
        self.process_timer.timeout.connect(self.update_play_button_state)
        self.process_timer.start(2000)

        # run once immediately
        self.update_play_button_state()

    def refresh_instances(self):
        self.instance_list.clear()
        for folder in os.listdir(self.instances_path):
            if os.path.isdir(os.path.join(self.instances_path, folder)):
                self.instance_list.addItem(folder)

    def run_s3air(self, instance_name: str):
        instance_path = os.path.join(self.instances_path, instance_name)
        if not os.path.isdir(instance_path):
            QMessageBox.warning(self, "Error", "Instance folder not found.")
            return

        if os_var == "Windows":
            exe_name = "sonic3air_game/Sonic3AIR.exe"
        elif os_var == "Linux":
            exe_name = "sonic3air_game.x86_64"
        else:
            QMessageBox.warning(self, "Unsupported OS", "Running instances is not supported on your OS.")
            return

        exe_path = os.path.join(instance_path, exe_name)
        if not os.path.isfile(exe_path):
            QMessageBox.warning(self, "Error", f"Executable not found: {exe_name}")
            return

        QProcess.startDetached(exe_path)

        # ✅ NEW: update shortly after launch
        QTimer.singleShot(1000, self.update_play_button_state)

    def create_instance(self):
        name, ok = QInputDialog.getText(self, "New Instance", "Instance name:")
        if not (ok and name):
            return

        instance_path = os.path.join(self.instances_path, name)
        os.makedirs(instance_path, exist_ok=True)

        if os_var == "Darwin":
            from PyQt6.QtGui import QDesktopServices
            from PyQt6.QtCore import QUrl
            reply = QMessageBox.question(
                self, "macOS Download",
                "The macOS port is maintained separately by Sappharad.\n\n"
                "Open the download page in your browser?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            if reply == QMessageBox.StandardButton.Yes:
                QDesktopServices.openUrl(QUrl("https://github.com/Sappharad/s3air-mac-build/releases"))
            try:
                shutil.rmtree(instance_path)
            except Exception:
                pass
            return

        dlg = DownloadDialog(instance_path, parent=self)
        result = dlg.exec()

        if result == QDialog.DialogCode.Rejected:
            try:
                shutil.rmtree(instance_path)
            except Exception:
                pass


if __name__ == "__main__":
    app = QApplication([])
    window = Main()
    window.show()
    app.exec()