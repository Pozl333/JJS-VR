"""Точка входа приложения JJS VR Tracker."""

import socket
import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from .config import AppConfig
from .ui.window import JJSGlassWindow

_SINGLETON = None


def _acquire_single_instance() -> bool:
    """Не даём запустить вторую копию: камера/UDP-порт будут заняты."""
    global _SINGLETON
    _SINGLETON = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _SINGLETON.bind(("127.0.0.1", 55556))
        return True
    except OSError:
        return False


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)  # жизнь продолжается в трее
    if not _acquire_single_instance():
        QMessageBox.information(
            None, "JJS VR Tracker",
            "Трекер уже запущен.\n\n"
            "Найди значок JJS VR в трее (возле часов) или нажми Insert, "
            "чтобы вернуть окно.")
        return
    win = JJSGlassWindow(AppConfig())
    win.show()
    sys.exit(app.exec())
