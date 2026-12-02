"""Нода UI-виджетов: стеклянные переключатели, сегменты, кнопки, слайдеры."""

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSlider, QVBoxLayout, QWidget

from ..math3d import clamp


def make_font(pt: float, weight=QFont.Weight.Normal) -> QFont:
    f = QFont("Segoe UI")
    f.setPointSizeF(pt)
    f.setWeight(weight)
    return f
class GlassToggleSwitch(QWidget):
    toggled = Signal(bool)
    def __init__(self, checked=False, accent="#38BDF8", parent=None):
        super().__init__(parent); self.setFixedSize(42, 22); self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._checked, self._accent, self._thumb_x = checked, QColor(accent), (22.0 if checked else 3.0)
        self._anim = QPropertyAnimation(self, b"thumb_x", self); self._anim.setDuration(140); self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    def get_thumb_x(self): return self._thumb_x
    def set_thumb_x(self, val): self._thumb_x = val; self.update()
    thumb_x = Property(float, get_thumb_x, set_thumb_x)
    def setChecked(self, val: bool):
        if self._checked == val: return
        self._checked = val; self._anim.stop(); self._anim.setStartValue(self._thumb_x); self._anim.setEndValue(22.0 if val else 3.0); self._anim.start()
    def mousePressEvent(self, e): self.setChecked(not self._checked); self.toggled.emit(self._checked)
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bg = QColor(self._accent.red(), self._accent.green(), self._accent.blue(), 175) if self._checked else QColor(255, 255, 255, 24)
        bd = QColor(self._accent.red(), self._accent.green(), self._accent.blue(), 230) if self._checked else QColor(255, 255, 255, 55)
        p.setPen(QPen(bd, 1.0)); p.setBrush(bg); p.drawRoundedRect(QRectF(0.8, 0.8, self.width() - 1.6, self.height() - 1.6), 10, 10)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(255, 255, 255, 240)); p.drawEllipse(QRectF(self._thumb_x, 3.0, 16.0, 16.0))


class GlassToggleCard(QWidget):
    toggled = Signal(bool)
    def __init__(self, title: str, hotkey: str = "", checked=False, accent="#38BDF8", height=34, parent=None):
        super().__init__(parent); self._hover = False; self.setFixedHeight(height); self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = QHBoxLayout(self); lay.setContentsMargins(14, 0, 12, 0)
        lbl = QLabel(title); lbl.setStyleSheet("color: rgba(245,248,255,235); font-size: 11px; font-weight: 500; background: transparent;")
        lay.addWidget(lbl); lay.addStretch()
        if hotkey:
            hk = QLabel(hotkey); hk.setStyleSheet("color: rgba(200,215,240,145); font-size: 9.8px; padding: 2px 7px; border-radius: 6px; background: rgba(255,255,255,14);")
            lay.addWidget(hk); lay.addSpacing(8)
        self.sw = GlassToggleSwitch(checked, accent); self.sw.toggled.connect(self.toggled.emit); lay.addWidget(self.sw)
    def setChecked(self, v: bool): self.sw.setChecked(v)
    def enterEvent(self, e): self._hover = True; self.update()
    def leaveEvent(self, e): self._hover = False; self.update()
    def mousePressEvent(self, e): self.sw.setChecked(not self.sw._checked); self.toggled.emit(self.sw._checked)
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(255, 255, 255, 24 if self._hover else 13)); p.setPen(QPen(QColor(255, 255, 255, 50 if self._hover else 26), 1.0)); p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 10, 10)


class GlassSegmentedControl(QWidget):
    changed = Signal(int)
    def __init__(self, items: list[str], index=0, height=36, font_pt=8.5, parent=None):
        super().__init__(parent); self.items, self._idx, self._hover_idx, self._pill_x, self._font_pt = items, index, -1, float(index), font_pt
        self.setFixedHeight(height); self.setMouseTracking(True); self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._anim = QPropertyAnimation(self, b"pill_x", self); self._anim.setDuration(180); self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    def get_pill_x(self): return self._pill_x
    def set_pill_x(self, v): self._pill_x = v; self.update()
    pill_x = Property(float, get_pill_x, set_pill_x)
    def setIndex(self, idx: int):
        if self._idx == idx: return
        self._idx = idx; self._anim.stop(); self._anim.setStartValue(self._pill_x); self._anim.setEndValue(float(idx)); self._anim.start()
    def mouseMoveEvent(self, e): self._hover_idx = int(clamp(e.position().x() // (self.width() / len(self.items)), 0, len(self.items) - 1)); self.update()
    def leaveEvent(self, e): self._hover_idx = -1; self.update()
    def mousePressEvent(self, e): idx = int(clamp(e.position().x() // (self.width() / len(self.items)), 0, len(self.items) - 1)); self.setIndex(idx); self.changed.emit(idx)
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(255, 255, 255, 14)); p.setPen(QPen(QColor(255, 255, 255, 34), 1.0)); p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 12, 12)
        n = len(self.items); seg_w = (self.width() - 6) / n; pr = QRectF(3 + self._pill_x * seg_w, 3, seg_w, self.height() - 6)
        gr = QLinearGradient(pr.topLeft(), pr.bottomRight()); gr.setColorAt(0.0, QColor(56, 189, 248, 175)); gr.setColorAt(1.0, QColor(99, 102, 241, 165))
        p.setBrush(QBrush(gr)); p.setPen(QPen(QColor(255, 255, 255, 95), 1.0)); p.drawRoundedRect(pr, 9, 9); p.setFont(make_font(self._font_pt, QFont.Weight.DemiBold))
        for i, text in enumerate(self.items):
            p.setPen(QColor(255, 255, 255, 250) if i == self._idx else QColor(220, 230, 245, 200 if i == self._hover_idx else 145))
            p.drawText(QRectF(3 + i * seg_w, 0, seg_w, self.height()), Qt.AlignmentFlag.AlignCenter, text)


class GlassActionPill(QWidget):
    clicked = Signal()
    def __init__(self, text: str, primary=False, height=38, parent=None):
        super().__init__(parent); self.text, self.primary, self._hover, self._pressed = text, primary, False, False
        self.setFixedHeight(height); self.setCursor(Qt.CursorShape.PointingHandCursor)
    def setText(self, text: str): self.text = text; self.update()
    def setPrimary(self, primary: bool): self.primary = primary; self.update()
    def setEnabled(self, en: bool):
        super().setEnabled(en)
        if not en: self._hover = self._pressed = False
        self.setCursor(Qt.CursorShape.PointingHandCursor if en else Qt.CursorShape.ArrowCursor); self.update()
    def enterEvent(self, e):
        if self.isEnabled(): self._hover = True; self.update()
    def leaveEvent(self, e): self._hover = self._pressed = False; self.update()
    def mousePressEvent(self, e):
        if self.isEnabled() and e.button() == Qt.MouseButton.LeftButton: self._pressed = True; self.update()
    def mouseReleaseEvent(self, e):
        if not self.isEnabled(): return
        was = self._pressed; self._pressed = False; self.update()
        if was and self.rect().contains(e.position().toPoint()): self.clicked.emit()
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing); r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        if not self.isEnabled(): p.setBrush(QColor(255, 255, 255, 7)); p.setPen(QPen(QColor(255, 255, 255, 16), 1.0)); p.drawRoundedRect(r, 11, 11); p.setPen(QColor(200, 210, 225, 70))
        elif self.primary: p.setBrush(QColor(56, 189, 248, 135 if self._pressed else (195 if self._hover else 160))); p.setPen(QPen(QColor(186, 230, 253, 180), 1.0)); p.drawRoundedRect(r, 11, 11); p.setPen(QColor(255, 255, 255, 248))
        else: p.setBrush(QColor(255, 255, 255, 18 if self._pressed else (38 if self._hover else 20))); p.setPen(QPen(QColor(255, 255, 255, 65 if self._hover else 34), 1.0)); p.drawRoundedRect(r, 11, 11); p.setPen(QColor(255, 255, 255, 242))
        p.setFont(make_font(8.3, QFont.Weight.DemiBold)); p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text)


def make_slider_card(title: str, mn: int, mx: int, val: int, fmt_fn, on_change):
    card = QWidget(); card.setFixedHeight(48); card.setStyleSheet("QWidget { background: rgba(255,255,255,13); border: 1px solid rgba(255,255,255,26); border-radius: 12px; }")
    lay = QVBoxLayout(card); lay.setContentsMargins(12, 4, 12, 4); lay.setSpacing(2); top = QHBoxLayout()
    lbl = QLabel(title); lbl.setStyleSheet("color: rgba(245,248,255,235); font-size: 11.5px; font-weight: 500; border: none; background: transparent;")
    val_lbl = QLabel(fmt_fn(val)); val_lbl.setStyleSheet("color: #38BDF8; font-size: 11.5px; font-weight: 700; border: none; background: transparent;")
    top.addWidget(lbl); top.addStretch(); top.addWidget(val_lbl)
    sl = QSlider(Qt.Orientation.Horizontal); sl.setRange(mn, mx); sl.setValue(val)
    sl.setStyleSheet("QSlider{border:none;background:transparent} QSlider::groove:horizontal{height:5px;border-radius:2px;background:rgba(255,255,255,35)} QSlider::sub-page:horizontal{border-radius:2px;background:rgba(56,189,248,210)} QSlider::handle:horizontal{width:14px;height:14px;margin:-5px 0;border-radius:7px;background:white}")
    sl.valueChanged.connect(lambda v: (val_lbl.setText(fmt_fn(v)), on_change(v))); lay.addLayout(top); lay.addWidget(sl)
    return card, sl, val_lbl


def describe_mat3(M, is_rot=False) -> str:
    labels = {(1, 0, 0): "Вверх↑", (-1, 0, 0): "Вниз↓", (0, 1, 0): "Влево←", (0, -1, 0): "Вправо→", (0, 0, 1): "Крен↺", (0, 0, -1): "Крен↻"} if is_rot else {(1, 0, 0): "Вправо", (-1, 0, 0): "Влево", (0, 1, 0): "Вверх", (0, -1, 0): "Вниз", (0, 0, -1): "Вперёд", (0, 0, 1): "Назад"}
    return "  |  ".join(f"{ax}→{labels.get(tuple(int(round(v)) for v in M[i]), '?')}" for i, ax in enumerate(["+X", "+Y", "+Z"]))

