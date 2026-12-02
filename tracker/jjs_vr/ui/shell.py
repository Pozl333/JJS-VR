"""Нода оболочки окна: трей, глобальный хоткей, скрытие/показ, выход.

Любой пользователь может:
- свернуть/скрыть трекер в системный трей (кнопка «—», Esc, Insert);
- вернуть окно из трея кликом по иконке или Insert из любого приложения;
- полностью выйти через «✕» или меню трея «Выход».
"""

from PySide6.QtCore import QObject, QTimer, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from ..win32 import key_down

VK_INSERT = 0x2D


def make_tray_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(56, 189, 248, 255))
    p.drawEllipse(4, 4, 56, 56)
    p.setBrush(QColor(10, 15, 28, 255))
    p.drawEllipse(15, 15, 34, 34)
    p.setBrush(QColor(52, 211, 153, 255))
    p.drawEllipse(24, 24, 16, 16)
    p.end()
    return QIcon(pm)


class WindowShell(QObject):
    def __init__(self, window, app: QApplication):
        super().__init__(window)
        self.window = window
        self.app = app
        self._insert_was = False
        self.tray = None

        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(make_tray_icon(), self)
            self.tray.setToolTip("JJS VR Tracker — Insert: показать/скрыть")
            menu = QMenu()
            act_toggle = QAction("Показать / Скрыть (Insert)", self)
            act_toggle.triggered.connect(self.toggle_visibility)
            act_quit = QAction("Выход", self)
            act_quit.triggered.connect(self.quit_app)
            menu.addAction(act_toggle)
            menu.addSeparator()
            menu.addAction(act_quit)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(self._on_tray_activated)
            self.tray.show()

        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._poll_hotkey)
        self.timer.start()

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self.toggle_visibility()

    def _poll_hotkey(self):
        cur = key_down(VK_INSERT)
        if cur and not self._insert_was:
            self.toggle_visibility()
        self._insert_was = cur

    def toggle_visibility(self):
        if self.window.isVisible() and not self.window.isMinimized():
            self.hide_to_tray()
        else:
            self.show_window()

    def show_window(self):
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    def hide_to_tray(self):
        self.window.hide()
        if self.tray is not None:
            self.tray.showMessage(
                "JJS VR Tracker",
                "Трекер свёрнут в трей. Insert — вернуть окно.",
                QSystemTrayIcon.MessageIcon.Information,
                1800,
            )

    def quit_app(self):
        self.timer.stop()
        if self.tray is not None:
            self.tray.hide()
        self.window.close()
        self.app.quit()
