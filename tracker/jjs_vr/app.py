"""Точка входа приложения JJS VR Tracker."""

import sys

from PySide6.QtWidgets import QApplication

from .config import AppConfig
from .ui.window import JJSGlassWindow


def main():
    app = QApplication(sys.argv)
    win = JJSGlassWindow(AppConfig())
    win.show()
    sys.exit(app.exec())
