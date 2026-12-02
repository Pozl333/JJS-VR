"""Нода UI-вьюпортов: превью основной камеры, 2-й камеры и хелперы калибровки."""

import time

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ..math3d import clamp
from ..config import AppConfig
from .widgets import make_font
class CameraGlassViewport(QWidget):
    def __init__(self, cfg: AppConfig, parent=None):
        super().__init__(parent); self.cfg, self.qimg, self.err_text = cfg, None, ""; self.setFixedSize(384, 210); self.setMouseTracking(True)
        self.telem = {"cam_fps": 0, "ai_ms": 0, "face_ok": False, "yaw": 0, "turn": 0, "mouse_mode": 0, "tx": 0, "ty": 0, "stereo_active": False, "stereo_used": 0, "l_trig": 0, "l_grip": 0, "r_trig": 0, "r_grip": 0}
    def update_frame(self, img: QImage, telem: dict): self.err_text = ""; self.qimg = img; self.telem = telem; self.update()
    def show_error(self, msg: str): self.err_text = msg; self.update()
    def mouseMoveEvent(self, e):
        with self.cfg.lock: self.cfg.touch_x, self.cfg.touch_y = clamp((e.position().x() / self.width()) * 2.0 - 1.0, -1.0, 1.0), clamp(1.0 - (e.position().y() / self.height()) * 2.0, -1.0, 1.0)
    def mousePressEvent(self, e):
        self.mouseMoveEvent(e)
        with self.cfg.lock:
            if e.button() == Qt.MouseButton.LeftButton: self.cfg.touch_lmb = True; self.cfg.touch_click_until = time.perf_counter() + 0.12
            elif e.button() == Qt.MouseButton.RightButton: self.cfg.touch_rmb = True
    def mouseReleaseEvent(self, e):
        with self.cfg.lock:
            if e.button() == Qt.MouseButton.LeftButton: self.cfg.touch_lmb = False
            elif e.button() == Qt.MouseButton.RightButton: self.cfg.touch_rmb = False
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height()); clip = QPainterPath(); clip.addRoundedRect(r, 14, 14); p.setClipPath(clip)
        if self.err_text: p.fillRect(r, QColor(35, 14, 20, 190)); p.setPen(QColor(252, 165, 165, 240)); p.setFont(make_font(9.5, QFont.Weight.DemiBold)); p.drawText(r.adjusted(16, 16, -16, -16), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.err_text)
        elif self.qimg is not None: p.drawImage(r, self.qimg)
        else: p.fillRect(r, QColor(15, 20, 32, 160)); p.setPen(QColor(200, 215, 240, 180)); p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Инициализация веб-камеры...")
        if self.telem.get("mouse_mode") == 1:
            p.fillRect(r, QColor(10, 18, 35, 95)); p.setPen(QPen(QColor(56, 189, 248, 55), 1.0)); p.drawLine(self.width() // 2, 0, self.width() // 2, self.height()); p.drawLine(0, self.height() // 2, self.width(), self.height() // 2)
            cx, cy = (self.telem["tx"] + 1.0) * 0.5 * self.width(), (1.0 - self.telem["ty"]) * 0.5 * self.height()
            p.setPen(QPen(QColor(56, 189, 248, 240), 1.8)); p.setBrush(QColor(56, 189, 248, 100)); p.drawEllipse(QRectF(cx - 10, cy - 10, 20, 20)); p.drawLine(int(cx - 15), int(cy), int(cx + 15), int(cy)); p.drawLine(int(cx), int(cy - 15), int(cx), int(cy + 15))
            p.setPen(QColor(220, 240, 255, 220)); p.setFont(make_font(8.5, QFont.Weight.Bold)); p.drawText(QRectF(0, 32, self.width(), 20), Qt.AlignmentFlag.AlignCenter, "ТАЧПАД: ВОДИТЕ МЫШЬЮ ЗДЕСЬ + ЛКМ = КЛИК")
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(10, 14, 24, 155)); p.drawRoundedRect(QRectF(8, 8, 128, 22), 8, 8)
        p.setPen(QColor(56, 189, 248, 245)); p.setFont(make_font(8.0, QFont.Weight.DemiBold)); p.drawText(QRectF(8, 8, 128, 22), Qt.AlignmentFlag.AlignCenter, f"CAM {self.telem['cam_fps']:.0f} FPS • {self.telem['ai_ms']:.0f}ms")
        st_on = self.telem.get("stereo_active", False)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(16, 185, 129, 175) if st_on else QColor(15, 23, 42, 155)); p.drawRoundedRect(QRectF(142, 8, 72, 22), 8, 8)
        p.setPen(QColor(255, 255, 255, 235 if st_on else 160)); p.drawText(QRectF(142, 8, 72, 22), Qt.AlignmentFlag.AlignCenter, f"2-CAM {self.telem.get('stereo_used', 0)}/2" if st_on else "1-CAM")
        face_ok, yaw_v, turn_v = self.telem["face_ok"], self.telem.get("yaw", 0.0), self.telem.get("turn", 0.0)
        head_txt = "<< TURN" if turn_v < -0.1 else ("TURN >>" if turn_v > 0.1 else (f"HEAD {yaw_v:+.0f}°" if face_ok else "NO FACE"))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(245, 158, 11, 195) if abs(turn_v) > 0.1 else (QColor(16, 185, 129, 165) if face_ok else QColor(239, 68, 68, 165)))
        p.drawRoundedRect(QRectF(self.width() - 96, 8, 88, 22), 8, 8); p.setPen(QColor(255, 255, 255, 245)); p.drawText(QRectF(self.width() - 96, 8, 88, 22), Qt.AlignmentFlag.AlignCenter, head_txt)
        for x, lbl, tr, gr, col in ((8, "L", self.telem["l_trig"], self.telem["l_grip"], QColor(251, 191, 36)), (self.width() - 126, "R", self.telem["r_trig"], self.telem["r_grip"], QColor(52, 211, 153))):
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(10, 14, 24, 155)); p.drawRoundedRect(QRectF(x, self.height() - 30, 118, 22), 7, 7)
            p.setPen(QColor(255, 255, 255, 230)); p.setFont(make_font(8.0, QFont.Weight.Bold)); p.drawText(QRectF(x + 6, self.height() - 30, 20, 22), Qt.AlignmentFlag.AlignVCenter, lbl)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(255, 255, 255, 35)); p.drawRoundedRect(QRectF(x + 26, self.height() - 24, 82, 4), 2, 2); p.drawRoundedRect(QRectF(x + 26, self.height() - 16, 82, 4), 2, 2)
            p.setBrush(col); p.drawRoundedRect(QRectF(x + 26, self.height() - 24, 82 * tr, 4), 2, 2); p.setBrush(QColor(167, 139, 250)); p.drawRoundedRect(QRectF(x + 26, self.height() - 16, 82 * gr, 4), 2, 2)
        p.setClipping(False); p.setPen(QPen(QColor(255, 255, 255, 65), 1.2)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawRoundedRect(QRectF(0.6, 0.6, self.width() - 1.2, self.height() - 1.2), 14, 14)


class PhoneGlassPreview(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent); self.setFixedSize(384, 132); self.qimg = None; self.info = {"connected": False, "fps": 0.0, "hands": 0, "w": 0, "h": 0}
    def update_preview(self, img: QImage, info: dict): self.qimg = img; self.info = info; self.update()
    def set_disconnected(self): self.info["connected"] = False; self.qimg = None; self.update()
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing); r = QRectF(0, 0, self.width(), self.height()); clip = QPainterPath(); clip.addRoundedRect(r, 12, 12); p.setClipPath(clip)
        if self.qimg is not None:
            p.drawImage(r, self.qimg); p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(10, 14, 24, 165)); p.drawRoundedRect(QRectF(8, 8, 178, 22), 8, 8)
            p.setPen(QColor(52, 211, 153, 245)); p.setFont(make_font(8.0, QFont.Weight.DemiBold)); p.drawText(QRectF(8, 8, 178, 22), Qt.AlignmentFlag.AlignCenter, f"CAM2 {self.info['fps']:.0f} FPS • {self.info['w']}x{self.info['h']} • Рук: {self.info['hands']}")
        else: p.fillRect(r, QColor(15, 20, 32, 150)); p.setPen(QColor(200, 215, 240, 160)); p.setFont(make_font(9.0, QFont.Weight.DemiBold)); p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Ожидание видеопотока 2-й камеры...")
        p.setClipping(False); p.setPen(QPen(QColor(255, 255, 255, 50), 1.0)); p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 12, 12)


