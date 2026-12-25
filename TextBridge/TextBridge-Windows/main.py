"""TextBridge desktop receiver."""

import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout, QWidget)

from receiver import PORT, Receiver, generate_pin, local_ip

GREEN, GREY = "#1e9e55", "#9aa0a6"
# PyInstaller unpacks bundled files into sys._MEIPASS.
ICON = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "assets" / "icon.ico"

STYLE = """
QWidget#window { background: #f4f5f7; }
QLabel { color: #1f2328; font-size: 13px; }
QFrame#card { background: white; border: 1px solid #e3e5e8; border-radius: 10px; }
QLabel#caption { color: #6b7280; font-size: 11px; font-weight: 600; }
QLabel#value { font-size: 17px; font-weight: 600; }
QLabel#pin { font-size: 30px; font-weight: 700; letter-spacing: 6px; }
QPushButton { padding: 9px; border-radius: 8px; border: 1px solid #c9ccd1;
              background: white; color: #1f2328; font-size: 13px; }
QPushButton:disabled { color: #a7abb1; background: #eceef0; }
"""


class Events(QObject):
    """Carries receiver events from its thread to the GUI thread."""
    received = Signal(str, object)


def label(text="", name=None):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)  # the device name comes from the network
    widget.setWordWrap(True)
    if name:
        widget.setObjectName(name)
    return widget


def card(layout, *widgets):
    frame = QFrame(objectName="card")
    box = QVBoxLayout(frame)
    box.setContentsMargins(16, 12, 16, 12)
    box.setSpacing(3)
    for widget in widgets:
        box.addWidget(widget)
    layout.addWidget(frame)


class MainWindow(QWidget):
    def __init__(self, paste=None):
        super().__init__(objectName="window")
        self.setWindowTitle("TextBridge")
        self.setWindowIcon(QIcon(str(ICON)))
        self.setFixedWidth(340)
        self.setStyleSheet(STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        header = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(QIcon(str(ICON)).pixmap(32, 32))
        title = label("TextBridge")
        title.setStyleSheet("font-size: 21px; font-weight: 700;")
        header.addWidget(icon)
        header.addWidget(title, 1)
        layout.addLayout(header)

        self.server_status = label(name="value")
        self.ip = label(local_ip(), "value")
        self.ip.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.pin = generate_pin()
        card(layout,
             label("SERVER STATUS", "caption"), self.server_status,
             label("PC IP ADDRESS", "caption"), self.ip,
             label("PORT", "caption"), label(str(PORT), "value"),
             label("PAIRING PIN", "caption"), label(self.pin, "pin"))

        self.phone_status = label(name="value")
        self.device_caption = label("DEVICE", "caption")
        self.device = label(name="value")
        card(layout, label("PHONE STATUS", "caption"), self.phone_status,
             self.device_caption, self.device)

        self.last_time = label("Last message: none yet")
        self.activity = label("Starting...")
        card(layout, label("ACTIVITY", "caption"), self.last_time, self.activity)

        buttons = QHBoxLayout()
        self.start_button = QPushButton("Start Server")
        self.stop_button = QPushButton("Stop Server")
        for button in (self.start_button, self.stop_button):
            button.setFocusPolicy(Qt.NoFocus)
            buttons.addWidget(button)
        layout.addLayout(buttons)

        if paste is None:
            from clipboard_manager import ClipboardPaster  # Windows only
            paste = ClipboardPaster(int(self.winId())).paste

        self.events = Events()
        self.events.received.connect(self.on_event, Qt.QueuedConnection)
        self.receiver = Receiver(self.pin, paste, self.events.received.emit)
        self.start_button.clicked.connect(self.start_server)
        self.stop_button.clicked.connect(self.receiver.stop)

        self.set_server(False)
        self.set_phone(None)

        # The PC may change networks while the app is open.
        timer = QTimer(self)
        timer.timeout.connect(lambda: self.ip.setText(local_ip()))
        timer.start(5000)

        self.start_server()

    def start_server(self):
        self.activity.setText("Starting...")
        self.start_button.setEnabled(False)
        self.receiver.start()

    def set_server(self, running):
        dot = GREEN if running else GREY
        self.server_status.setTextFormat(Qt.RichText)
        self.server_status.setText(
            f'<span style="color:{dot}">●</span> {"Running" if running else "Stopped"}')
        self.start_button.setEnabled(not running)
        self.stop_button.setEnabled(running)

    def set_phone(self, name):
        dot = GREEN if name else GREY
        self.phone_status.setTextFormat(Qt.RichText)
        self.phone_status.setText(
            f'<span style="color:{dot}">●</span> '
            f'{"Phone Connected" if name else "Waiting for Phone"}')
        self.device.setText(name or "")
        self.device.setVisible(bool(name))
        self.device_caption.setVisible(bool(name))

    def on_event(self, event, value):
        if event == "started":
            self.set_server(True)
            self.activity.setText("Ready to receive text")
        elif event == "stopped":
            self.set_server(False)
            self.set_phone(None)
            if not self.activity.text().startswith("Cannot open port"):
                self.activity.setText("Server stopped")
        elif event == "connected":
            self.set_phone(value)
            self.activity.setText("Ready to receive text")
        elif event == "disconnected":
            self.set_phone(None)
        elif event == "received":
            self.last_time.setText(f"Last message: {datetime.now():%H:%M:%S}")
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
