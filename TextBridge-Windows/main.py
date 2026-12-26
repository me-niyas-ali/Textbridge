"""TextBridge desktop receiver."""

import os
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

import segno
from PySide6.QtCore import (QObject, QSettings, QStandardPaths, Qt, QTimer, QUrl,
                            Signal)
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractButton, QApplication, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QProgressBar,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from receiver import MAX_PHONES, PORT, Receiver, generate_pin, local_ip

ACCENT = "#22d3c5"
THEMES = {
    "dark": dict(bg="#050506", card="#19191c", text="#ffffff", muted="#8e8e93",
                 line="#2a2a2f", off="#f2f2f7", knob_off="#19191c"),
    "light": dict(bg="#eef0f3", card="#ffffff", text="#111113", muted="#6e6e73",
                  line="#e0e2e7", off="#c7c9ce", knob_off="#ffffff"),
}
STYLE = """
QWidget#window, QWidget#page, QScrollArea {{ background: {bg}; border: none; }}
QLabel {{ color: {text}; font-size: 13px; }}
QFrame#card {{ background: {card}; border: 1px solid {line}; border-radius: 18px; }}
QFrame#card[drop="true"] {{ border: 2px dashed {accent}; }}
QLabel#muted {{ color: {muted}; font-size: 12px; }}
QLabel#big {{ font-size: 34px; font-weight: 300; }}
QLabel#title {{ font-size: 15px; font-weight: 600; }}
QLabel#pin {{ font-size: 28px; font-weight: 600; letter-spacing: 5px; }}
QPushButton {{ padding: 8px 14px; border-radius: 12px; border: 1px solid {line};
               background: {card}; color: {text}; }}
QPushButton:hover {{ border-color: {accent}; }}
QProgressBar {{ background: {line}; border: none; border-radius: 3px; max-height: 6px; }}
QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}
"""

# PyInstaller unpacks bundled files into sys._MEIPASS.
ICON = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "assets" / "icon.ico"


class Events(QObject):
    """Carries receiver events from its thread to the GUI thread."""
    received = Signal(str, object)


class Toggle(QAbstractButton):
    colors = THEMES["dark"]

    def __init__(self, checked=False):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(48, 26)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        on = self.isChecked()
        painter.setBrush(QColor(ACCENT if on else self.colors["off"]))
        painter.drawRoundedRect(self.rect(), 13, 13)
        painter.setBrush(QColor("#ffffff" if on else self.colors["knob_off"]))
        painter.drawEllipse(25 if on else 3, 3, 20, 20)


def label(text="", name=None):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)  # names come from the network
    widget.setWordWrap(True)
    if name:
        widget.setObjectName(name)
    return widget


def card():
    frame = QFrame(objectName="card")
    box = QVBoxLayout(frame)
    box.setContentsMargins(16, 14, 16, 14)
    box.setSpacing(6)
    return frame, box


class DeviceCard(QFrame):
    """One connected phone. Files can be dropped onto it."""

    def __init__(self, device_id, name, receiver, enabled=True):
        super().__init__(objectName="card")
        self.device_id, self.receiver = device_id, receiver
        self.setAcceptDrops(True)
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 14, 16, 14)
        box.addWidget(label(name, "title"))
        self.status = label("Ready", "muted")
        box.addWidget(self.status)
        self.progress = QProgressBar(textVisible=False)
        self.progress.hide()
        box.addWidget(self.progress)
        row = QHBoxLayout()
        self.toggle = Toggle(enabled)
        self.toggle.setToolTip("Allow this phone")
        self.toggle.toggled.connect(lambda on: receiver.set_enabled(device_id, on))
        send = QPushButton("Send file")
        send.setFocusPolicy(Qt.NoFocus)
        send.clicked.connect(self.choose)
        row.addWidget(self.toggle)
        row.addStretch()
        row.addWidget(send)
        box.addLayout(row)

    def choose(self):
        paths, _ = QFileDialog.getOpenFileNames(self.window(), "Send to phone")
        self.send(paths)

    def send(self, paths):
        for path in paths:
            self.status.setText(f"Queued: {Path(path).name}")
            self.receiver.send_file(self.device_id, path)

    def _highlight(self, on):
        self.setProperty("drop", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._highlight(True)

    def dragLeaveEvent(self, _):
        self._highlight(False)

    def dropEvent(self, event):
        self._highlight(False)
        self.send([u.toLocalFile() for u in event.mimeData().urls()
                   if os.path.isfile(u.toLocalFile())])
        event.acceptProposedAction()


class MainWindow(QWidget):
    def __init__(self, paste=None, data_dir=None, save_dir=None):
        super().__init__(objectName="window")
        self.setWindowTitle("TextBridge")
        self.setWindowIcon(QIcon(str(ICON)))
        self.resize(480, 760)
        self.setMinimumWidth(440)
        self.settings = QSettings("TextBridge", "TextBridge")
        dark = QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        self.theme = self.settings.value("theme", "dark" if dark else "light")
        self.devices = {}
        self.ip_address = local_ip()
        self.pin = generate_pin()
        self.save_dir = Path(save_dir or Path(QStandardPaths.writableLocation(
            QStandardPaths.DownloadLocation)) / "TextBridge")
        data_dir = data_dir or Path(os.environ.get("APPDATA", Path.home())) / "TextBridge"
        if paste is None:
            from clipboard_manager import ClipboardPaster  # Windows only
            paste = ClipboardPaster(int(self.winId())).paste
        self.events = Events()
        self.events.received.connect(self.on_event, Qt.QueuedConnection)
        self.receiver = Receiver(self.pin, paste, self.events.received.emit,
                                 self.save_dir, data_dir)
        self._build()
        self.apply_theme()

        timer = QTimer(self)  # the PC may change networks while the app is open
        timer.timeout.connect(self.refresh_ip)
        timer.start(5000)
        self.receiver.start()

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(widgetResizable=True)
        page = QWidget(objectName="page")
        scroll.setWidget(page)
        outer.addWidget(scroll)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        header = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(QIcon(str(ICON)).pixmap(32, 32))
        title = label("TextBridge")
        title.setStyleSheet("font-size: 22px; font-weight: 700;")
        self.theme_button = QPushButton()
        self.theme_button.setFocusPolicy(Qt.NoFocus)
        self.theme_button.clicked.connect(self.switch_theme)
        header.addWidget(icon)
        header.addWidget(title, 1)
        header.addWidget(self.theme_button)
        layout.addLayout(header)

        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        frame, box = card()
        self.count = label("0", "big")
        box.addWidget(self.count)
        box.addWidget(label(f"Devices connected (max {MAX_PHONES})", "muted"))
        tiles.addWidget(frame, 1)
        frame, box = card()
        self.server_status = label("Starting...", "title")
        self.server_toggle = Toggle(True)
        self.server_toggle.clicked.connect(
            lambda on: self.receiver.start() if on else self.receiver.stop())
        box.addWidget(self.server_status)
        box.addWidget(label(f"Server · port {PORT}", "muted"))
        box.addWidget(self.server_toggle)
        tiles.addWidget(frame, 1)
        layout.addLayout(tiles)

        frame, box = card()
        row = QHBoxLayout()
        row.setSpacing(16)
        self.qr = QLabel()
        row.addWidget(self.qr)
        info = QVBoxLayout()
        info.addWidget(label("PC IP ADDRESS", "muted"))
        self.ip = label(self.ip_address, "title")
        self.ip.setTextInteractionFlags(Qt.TextSelectableByMouse)
        info.addWidget(self.ip)
        info.addWidget(label("PAIRING PIN", "muted"))
        info.addWidget(label(self.pin, "pin"))
        info.addWidget(label("SECURITY CODE", "muted"))
        code = self.receiver.fingerprint[:16].upper()
        info.addWidget(label(" ".join(code[i:i + 4] for i in range(0, 16, 4)), "title"))
        row.addLayout(info, 1)
        box.addLayout(row)
        box.addWidget(label("Scan with TextBridge on your phone", "muted"))
        layout.addWidget(frame)

        self.grid = QGridLayout()
        self.grid.setSpacing(12)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1)
        self.waiting = label("Waiting for a phone...", "muted")
        layout.addWidget(self.waiting)
        layout.addLayout(self.grid)

        frame, box = card()
        self.last_time = label("Last message: none yet", "muted")
        self.activity = label("Starting...")
        folder = QPushButton("Open received files")
        folder.setFocusPolicy(Qt.NoFocus)
        folder.clicked.connect(self.open_folder)
        for widget in (label("ACTIVITY", "muted"), self.activity, self.last_time, folder):
            box.addWidget(widget)
        layout.addWidget(frame)
        layout.addStretch()

    def apply_theme(self):
        Toggle.colors = THEMES[self.theme]
        self.setStyleSheet(STYLE.format(accent=ACCENT, **THEMES[self.theme]))
        self.theme_button.setText("Light mode" if self.theme == "dark" else "Dark mode")
        for toggle in self.findChildren(Toggle):
            toggle.update()
        self.draw_qr()

    def switch_theme(self):
        self.theme = "light" if self.theme == "dark" else "dark"
        self.settings.setValue("theme", self.theme)
        self.apply_theme()

    def pairing_link(self):
        return "textbridge://pair?" + urlencode(
            {"h": self.ip_address, "p": PORT, "pin": self.pin,
             "fp": self.receiver.fingerprint})

    def draw_qr(self):
        # Always black on white, in both themes, so that cameras can read it.
        matrix = [list(r) for r in segno.make(self.pairing_link(), error="m").matrix_iter(border=3)]
        image = QImage(len(matrix), len(matrix), QImage.Format_RGB32)
        for y, line in enumerate(matrix):
            for x, dark in enumerate(line):
                image.setPixelColor(x, y, QColor("black" if dark else "white"))
        scale = max(1, 200 // len(matrix))
        self.qr.setPixmap(QPixmap.fromImage(image.scaled(len(matrix) * scale, len(matrix) * scale)))

    def refresh_ip(self):
        address = local_ip()
        if address != self.ip_address:
            self.ip_address = address
            self.ip.setText(address)
            self.draw_qr()

    def open_folder(self):
        self.save_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.save_dir)))

    def refresh_devices(self):
        for index, device in enumerate(self.devices.values()):
            self.grid.addWidget(device, index // 2, index % 2)
        self.count.setText(str(len(self.devices)))
        self.waiting.setVisible(not self.devices)

    def remove_device(self, device_id):
        widget = self.devices.pop(device_id, None)
        if widget:
            self.grid.removeWidget(widget)
            widget.hide()
            widget.deleteLater()

    def on_event(self, event, value):
        if event in ("started", "stopped"):
            running = event == "started"
            self.server_toggle.setChecked(running)
            self.server_status.setText("Running" if running else "Stopped")
            if not running:
                for device_id in list(self.devices):
                    self.remove_device(device_id)
                self.refresh_devices()
            if running:
                self.activity.setText("Ready to receive text and files")
            elif not self.activity.text().startswith("Cannot open port"):
                self.activity.setText("Server stopped")
        elif event == "connected":
            self.remove_device(value["id"])
            self.devices[value["id"]] = DeviceCard(value["id"], value["name"], self.receiver,
                                                  value.get("enabled", True))
            self.refresh_devices()
        elif event == "disconnected":
            self.remove_device(value)
            self.refresh_devices()
        elif event == "received":
            self.last_time.setText(f"Last message: {datetime.now():%H:%M:%S}")
        elif event == "progress":
            device = self.devices.get(value["id"])
            if device:
                verb = "Receiving" if value["incoming"] else "Sending"
                device.status.setText(f"{verb} {value['name']}")
                device.progress.setValue(value["percent"])
                device.progress.show()
        elif event == "finished":
            outcome = value["message"] if value["success"] else f"Failed: {value['message']}"
            text = f"{value['name']}: {outcome}"
            self.activity.setText(text)
            device = self.devices.get(value["id"])
            if device:
                device.status.setText(text)
                device.progress.hide()
        else:  # "activity" or "error"
            self.activity.setText(value)

    def closeEvent(self, event):
        self.receiver.stop()
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
