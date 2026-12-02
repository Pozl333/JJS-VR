"""Нода главного окна: HUD с вкладками, калибровка, настройки, управление."""

import json
import subprocess
import threading
import winsound

import numpy as np

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..config import I3, PHONE_HTTP_PORT, PHONE_HTTPS_PORT, AppConfig
from ..netutils import find_or_install_adb, get_all_local_ips
from ..phone.bridge import PhoneBridgeServer
from ..win32 import enable_native_acrylic_glass, open_windows_firewall
from ..worker import TrackerWorker
from .viewports import CameraGlassViewport, PhoneGlassPreview
from .widgets import (
    GlassActionPill,
    GlassSegmentedControl,
    GlassToggleCard,
    describe_mat3,
    make_slider_card,
)
class JJSGlassWindow(QWidget):
    POS_OPTIONS = [("⬅ Влево", 0, [-1.0, 0.0, 0.0]), ("➡ Вправо", 0, [1.0, 0.0, 0.0]), ("⬆ Вверх", 1, [0.0, 1.0, 0.0]), ("⬇ Вниз", 1, [0.0, -1.0, 0.0]), ("⏬ Вперёд (от себя)", 2, [0.0, 0.0, -1.0]), ("⏫ Назад (к себе)", 2, [0.0, 0.0, 1.0])]
    ROT_OPTIONS = [("⬆ Нос/Луч Вверх ↑", 0, [1.0, 0.0, 0.0]), ("⬇ Нос/Луч Вниз ↓", 0, [-1.0, 0.0, 0.0]), ("⬅ Поворот Влево ←", 1, [0.0, 1.0, 0.0]), ("➡ Поворот Вправо →", 1, [0.0, -1.0, 0.0]), ("↺ Крен (верх влево)", 2, [0.0, 0.0, 1.0]), ("↻ Крен (верх вправо)", 2, [0.0, 0.0, -1.0])]
    HEAD_OPTIONS = [("⬅ Взгляд Влево ←", 1, [0.0, 1.0, 0.0]), ("➡ Взгляд Вправо →", 1, [0.0, -1.0, 0.0]), ("⬆ Взгляд Вверх ↑", 0, [1.0, 0.0, 0.0]), ("⬇ Взгляд Вниз ↓", 0, [-1.0, 0.0, 0.0]), ("↺ Крен влево", 2, [0.0, 0.0, 1.0]), ("↻ Крен вправо", 2, [0.0, 0.0, -1.0])]
    adb_msg_signal = Signal(str, str)

    def __init__(self, cfg: AppConfig):
        super().__init__()
        self.cfg, self._drag_pos, self._hand_edit_mode, self._adb_busy = cfg, None, 0, False
        self._calib_pos_rows, self._calib_rot_rows, self._calib_head_rows = [None, None, None], [None, None, None], [None, None]
        self.all_ips = get_all_local_ips()
        self.bridge = PhoneBridgeServer(self.all_ips, PHONE_HTTPS_PORT, PHONE_HTTP_PORT); self.bridge.start()

        self.setFixedWidth(416); self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | (Qt.WindowType.WindowStaysOnTopHint if cfg.pinned else Qt.WindowType.Widget))
        self.setWindowTitle("JJS VR • Glass Control v21")
        if cfg.win_x >= 0 and cfg.win_y >= 0: self.move(cfg.win_x, cfg.win_y)

        root = QVBoxLayout(self); root.setContentsMargins(16, 12, 16, 14); root.setSpacing(8)
        top = QHBoxLayout()
        self.dot = QLabel("●"); self.dot.setStyleSheet("color: #34D399; font-size: 11px; background: transparent;")
        title = QLabel("JJS VR  •  GLASS HUD v21"); title.setStyleSheet("color: rgba(248,250,255,245); font-size: 11.5px; font-weight: 700; letter-spacing: 0.5px; background: transparent;")
        self.pin_pill = GlassActionPill("📌 Поверх" if cfg.pinned else "📌 Обычн.", height=28); self.pin_pill.setFixedWidth(74); self.pin_pill.clicked.connect(self.toggle_pin)
        min_pill = GlassActionPill("—", height=28); min_pill.setFixedWidth(28); min_pill.clicked.connect(self.hide_to_tray)
        cls_pill = GlassActionPill("✕", height=28); cls_pill.setFixedWidth(28); cls_pill.clicked.connect(self.quit_app)
        top.addWidget(self.dot); top.addSpacing(4); top.addWidget(title); top.addStretch(); top.addWidget(self.pin_pill); top.addSpacing(4); top.addWidget(min_pill); top.addSpacing(4); top.addWidget(cls_pill)
        root.addLayout(top)

        self.tabs = GlassSegmentedControl(["🎮 Глав.", "🎯 Оси", "🧭 Руки", "⚙ Настр.", "📱 2-Кам"], index=0, height=34, font_pt=7.9)
        self.stack = QStackedWidget(); self.tabs.changed.connect(self.stack.setCurrentIndex); root.addWidget(self.tabs); root.addWidget(self.stack)

        # === ВКЛАДКА 1: ГЛАВНАЯ ===
        p1 = QWidget(); l1 = QVBoxLayout(p1); l1.setContentsMargins(0, 2, 0, 0); l1.setSpacing(7)
        self.viewport = CameraGlassViewport(cfg); l1.addWidget(self.viewport, alignment=Qt.AlignmentFlag.AlignCenter)
        self.seg_mode = GlassSegmentedControl(["🎥 Вебка", "🎯 Луч-Тачпад", "🖱 Луч-Экран"], index=cfg.mouse_mode)
        self.seg_mode.changed.connect(lambda idx: self._set_and_save("mouse_mode", idx)); l1.addWidget(self.seg_mode)
        c_lpitch, self.sl_lpitch, _ = make_slider_card("Наклон луча мыши (Pitch — для меню)", -90, 90, int(cfg.laser_pitch_deg), lambda v: f"{v:+d}°", lambda v: self._set_and_save("laser_pitch_deg", float(v)))
        c_sticky, self.sl_sticky, _ = make_slider_card("Высота стика луча (Y)", -65, 35, int(round(cfg.stick_y_offset * 100)), lambda v: f"{v/100:+.2f}м", lambda v: self._set_and_save("stick_y_offset", v / 100.0))
        l1.addWidget(c_lpitch); l1.addWidget(c_sticky)
        dock1 = QHBoxLayout(); b_cal = GlassActionPill("🎯 Калибр. Игры", primary=True); b_2c = GlassActionPill("📱 2-я Камера"); b_q = GlassActionPill("⚡ Центр (F8)")
        b_cal.clicked.connect(lambda: self._switch_tab(1)); b_2c.clicked.connect(lambda: self._switch_tab(4)); b_q.clicked.connect(lambda: self._set_cfg("req_quick_center", True))
        dock1.addWidget(b_cal, 3); dock1.addWidget(b_2c, 3); dock1.addWidget(b_q, 2); l1.addLayout(dock1)
        dock2 = QHBoxLayout(); b_cam = GlassActionPill("⚙ Камера (F4)"); self.btn_pause = GlassActionPill("⏸ Пауза (F10)")
        b_cam.clicked.connect(lambda: self._set_cfg("req_cam_dialog", True)); self.btn_pause.clicked.connect(self.on_pause_clicked)
        dock2.addWidget(b_cam); dock2.addWidget(self.btn_pause); l1.addLayout(dock2); l1.addStretch(); self.stack.addWidget(p1)

        # === ВКЛАДКА 2: КАЛИБРОВКА (1..8) ===
        p_cal = QWidget(); l_cal = QVBoxLayout(p_cal); l_cal.setContentsMargins(0, 2, 0, 0); l_cal.setSpacing(7)
        cal_info = QWidget(); cal_info.setStyleSheet("QWidget { background: rgba(56,189,248,22); border: 1px solid rgba(56,189,248,70); border-radius: 12px; }")
        ci_lay = QVBoxLayout(cal_info); ci_lay.setContentsMargins(12, 8, 12, 8); ci_lay.setSpacing(3)
        self.lbl_cal_title = QLabel(); self.lbl_cal_title.setStyleSheet("color: #7DD3FC; font-size: 12px; font-weight: 700; border: none; background: transparent;")
        self.lbl_cal_desc = QLabel(); self.lbl_cal_desc.setWordWrap(True); self.lbl_cal_desc.setStyleSheet("color: rgba(240,246,255,225); font-size: 10.8px; border: none; background: transparent;")
        ci_lay.addWidget(self.lbl_cal_title); ci_lay.addWidget(self.lbl_cal_desc); l_cal.addWidget(cal_info)
        cal_ctrl = QHBoxLayout(); self.btn_cal_start = GlassActionPill("▶ Полная калибр. (1–8)", primary=True, height=36); self.btn_cal_head = GlassActionPill("👤 Голова (7–8)", height=36)
        self.btn_cal_start.clicked.connect(self._on_calib_start_cancel); self.btn_cal_head.clicked.connect(self._on_calib_head_only)
        cal_ctrl.addWidget(self.btn_cal_start, 3); cal_ctrl.addWidget(self.btn_cal_head, 2); l_cal.addLayout(cal_ctrl)
        grid = QGridLayout(); grid.setSpacing(6); self.cal_dir_btns = []
        for idx in range(6):
            btn = GlassActionPill("", height=38); btn.clicked.connect(lambda i=idx: self._on_calib_answer(i)); grid.addWidget(btn, idx // 2, idx % 2); self.cal_dir_btns.append(btn)
        l_cal.addLayout(grid)
        mat_card = QWidget(); mat_card.setStyleSheet("QWidget { background: rgba(255,255,255,11); border: 1px solid rgba(255,255,255,24); border-radius: 12px; }")
        ml = QVBoxLayout(mat_card); ml.setContentsMargins(11, 7, 11, 7); ml.setSpacing(2)
        mh = QLabel("Активные оси (SteamVR → Roblox):"); mh.setStyleSheet("color: rgba(200,215,240,165); font-size: 10px; font-weight: 600; border: none; background: transparent;")
        self.lbl_cal_mat_pos = QLabel(); self.lbl_cal_mat_pos.setStyleSheet("color: #34D399; font-size: 10px; font-weight: 600; border: none; background: transparent;")
        self.lbl_cal_mat_rot = QLabel(); self.lbl_cal_mat_rot.setStyleSheet("color: #FBBF24; font-size: 10px; font-weight: 600; border: none; background: transparent;")
        self.lbl_cal_mat_head = QLabel(); self.lbl_cal_mat_head.setStyleSheet("color: #7DD3FC; font-size: 10px; font-weight: 600; border: none; background: transparent;")
        ml.addWidget(mh); ml.addWidget(self.lbl_cal_mat_pos); ml.addWidget(self.lbl_cal_mat_rot); ml.addWidget(self.lbl_cal_mat_head); l_cal.addWidget(mat_card)
        cal_bot = QHBoxLayout(); self.btn_cal_rot = GlassActionPill("↻ Руки (4–6)", height=36); self.btn_cal_back = GlassActionPill("← Назад", height=36); b_cr = GlassActionPill("↺ Сброс (I)", height=36)
        self.btn_cal_rot.clicked.connect(self._on_calib_rot_only); self.btn_cal_back.clicked.connect(self._on_calib_back); b_cr.clicked.connect(self._on_calib_reset_matrices)
        cal_bot.addWidget(self.btn_cal_rot); cal_bot.addWidget(self.btn_cal_back); cal_bot.addWidget(b_cr); l_cal.addLayout(cal_bot); l_cal.addStretch(); self.stack.addWidget(p_cal)
        self._refresh_calib_ui()

        # === ВКЛАДКА 3: ОСИ И РУКИ ===
        p2 = QWidget(); l2 = QVBoxLayout(p2); l2.setContentsMargins(0, 2, 0, 0); l2.setSpacing(5)
        self.seg_hand_edit = GlassSegmentedControl(["Обе (зерк.)", "Только Левая", "Только Правая"], index=0, height=32, font_pt=8.2)
        self.seg_hand_edit.changed.connect(self._on_hand_edit_mode_changed); l2.addWidget(self.seg_hand_edit)
        c_hp, self.sl_hpitch, self.lbl_hpitch_val = make_slider_card("Базовый наклон кулака (Pitch)", -180, 180, int(cfg.left_base_pitch), lambda v: f"{v:+d}°", self._on_hand_pitch_changed)
        c_hr, self.sl_hroll, self.lbl_hroll_val = make_slider_card("Базовый крен кулака (Roll)", -180, 180, int(cfg.left_base_roll), lambda v: f"{v:+d}°", self._on_hand_roll_changed)
        l2.addWidget(c_hp); l2.addWidget(c_hr)
        self.sw_irp = GlassToggleCard("Инверсия Pitch правой (динамика)", "", cfg.inv_right_pitch, "#34D399", 33)
        self.sw_irr = GlassToggleCard("Инверсия Roll правой (динамика)", "", cfg.inv_right_roll, "#34D399", 33)
        self.sw_flip = GlassToggleCard("Переворот камеры (180° Roll)", "F6", cfg.flip_180, "#38BDF8", 33)
        self.sw_lock = GlassToggleCard("Зафиксировать голову (для меню)", "F7", cfg.head_locked, "#FBBF24", 33)
        self.sw_swap = GlassToggleCard("Поменять Левую ↔ Правую руку", "", cfg.swap_hands, "#38BDF8", 33)
        self.sw_mir = GlassToggleCard("Отзеркалить картинку превью", "", cfg.mirror_preview, "#38BDF8", 33)
        self.sw_iyaw = GlassToggleCard("Инверсия взгляда Влево ↔ Вправо", "F2", cfg.inv_yaw, "#A78BFA", 33)
        self.sw_ipitch = GlassToggleCard("Инверсия взгляда Вверх ↕ Вниз", "F3", cfg.inv_pitch, "#A78BFA", 33)
        for sw, attr in ((self.sw_irp, "inv_right_pitch"), (self.sw_irr, "inv_right_roll"), (self.sw_flip, "flip_180"), (self.sw_lock, "head_locked"), (self.sw_swap, "swap_hands"), (self.sw_mir, "mirror_preview"), (self.sw_iyaw, "inv_yaw"), (self.sw_ipitch, "inv_pitch")):
            sw.toggled.connect(lambda v, a=attr: self._set_and_save(a, v)); l2.addWidget(sw)
        l2.addStretch(); self.stack.addWidget(p2)

        # === ВКЛАДКА 4: НАСТРОЙКИ + ЖЕСТЫ ===
        p3 = QWidget(); l3 = QVBoxLayout(p3); l3.setContentsMargins(0, 2, 0, 0); l3.setSpacing(6)
        self.sw_auto = GlassToggleCard("Непрерывный поворот 360° за краем", "F9", cfg.head_autoturn, "#34D399", 34)
        self.sw_auto.toggled.connect(lambda v: self._set_and_save("head_autoturn", v)); l3.addWidget(self.sw_auto)
        self.seg_tmethod = GlassSegmentedControl(["Поворот: Плавный 90Hz", "Поворот: Стик игры"], index=cfg.turn_method, height=34)
        self.seg_tmethod.changed.connect(lambda idx: self._set_and_save("turn_method", idx)); l3.addWidget(self.seg_tmethod)
        c_deg, self.sl_deg, _ = make_slider_card("Порог угла автоповорота", 8, 35, int(cfg.autoturn_deg), lambda v: f"{v}°", lambda v: self._set_and_save("autoturn_deg", float(v)))
        c_spd, self.sl_spd, _ = make_slider_card("Скорость поворота 360°", 30, 180, int(cfg.autoturn_speed_deg), lambda v: f"{v}°/с", lambda v: self._set_and_save("autoturn_speed_deg", float(v)))
        c_scl, self.sl_scl, _ = make_slider_card("Размах движения рук", 100, 350, int(cfg.hand_scale * 100), lambda v: f"{v/100:.2f}x", lambda v: self._set_and_save("hand_scale", v / 100.0))
        c_smt, self.sl_smt, _ = make_slider_card("Отклик / Резкость", 6, 32, int(cfg.smooth_cutoff * 10), lambda v: f"{v/10:.1f}", lambda v: self._set_and_save("smooth_cutoff", v / 10.0))
        for c in (c_deg, c_spd, c_scl, c_smt): l3.addWidget(c)
        self.sw_exp = GlassToggleCard("Турбо-выдержка камеры (FPS)", "F5", cfg.fast_exp, "#FB7185", 34)
        self.sw_exp.toggled.connect(self.on_exp_toggled); l3.addWidget(self.sw_exp)
        g_card = QLabel("Мульти-жесты (✌️ 2 пальца / 🤘 рожки):\n• Лев ✌️ внутрь: Вперёд (+стрейф)  |  внешне: Вверх/Прыжок\n• Прав ✌️ внутрь: Назад (+поворот) |  внешне: Вниз/B\n• Лев 🤘: Спринт (+прыжок внешне) | Прав 🤘: Поворот / B")
        g_card.setStyleSheet("color: rgba(215,230,250,190); font-size: 9.8px; padding: 6px 10px; background: rgba(255,255,255,10); border: 1px solid rgba(255,255,255,22); border-radius: 10px;")
        l3.addWidget(g_card)
        b_rst = GlassActionPill("↺ Сбросить все настройки", height=34); b_rst.clicked.connect(self.on_reset_defaults); l3.addWidget(b_rst); l3.addStretch(); self.stack.addWidget(p3)

        # === ВКЛАДКА 5: 2-Я КАМЕРА ===
        p_c2 = QWidget(); l_c2 = QVBoxLayout(p_c2); l_c2.setContentsMargins(0, 2, 0, 0); l_c2.setSpacing(6)
        uc = QWidget(); uc.setStyleSheet("QWidget { background: rgba(56,189,248,18); border: 1px solid rgba(56,189,248,60); border-radius: 12px; }")
        ul = QVBoxLayout(uc); ul.setContentsMargins(10, 7, 10, 7); ul.setSpacing(3)
        ut = QHBoxLayout()
        self.lbl_phone_url = QLabel(); self.lbl_phone_url.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_phone_url.setStyleSheet("color: #7DD3FC; font-size: 10.8px; font-weight: 700; border: none; background: transparent;")
        self.btn_next_ip = GlassActionPill(f"IP 1/{len(self.all_ips)}", height=25); self.btn_next_ip.setFixedWidth(56); self.btn_next_ip.clicked.connect(self._on_next_ip)
        b_rescan = GlassActionPill("⟳", height=25); b_rescan.setFixedWidth(28); b_rescan.clicked.connect(self._on_rescan_ips)
        b_cp = GlassActionPill("📋", height=25); b_cp.setFixedWidth(28); b_cp.clicked.connect(self._on_copy_url)
        ut.addWidget(self.lbl_phone_url); ut.addStretch(); ut.addWidget(self.btn_next_ip); ut.addSpacing(3); ut.addWidget(b_rescan); ut.addSpacing(3); ut.addWidget(b_cp)
        self.lbl_phone_net = QLabel(); self.lbl_phone_net.setStyleSheet("color: rgba(220,235,255,185); font-size: 9.6px; border: none; background: transparent;")
        self.lbl_phone_stat = QLabel("⚪ Ожидание телефона..."); self.lbl_phone_stat.setWordWrap(True)
        self.lbl_phone_stat.setStyleSheet("color: #FBBF24; font-size: 10.3px; font-weight: 600; border: none; background: transparent;")
        ul.addLayout(ut); ul.addWidget(self.lbl_phone_net); ul.addWidget(self.lbl_phone_stat); l_c2.addWidget(uc); self._refresh_url_labels(0, "")

        net_btns = QHBoxLayout()
        b_fw = GlassActionPill("🛡 Firewall", height=32); b_adb = GlassActionPill("🔌 USB ADB", height=32)
        self.btn_usb_cam = GlassActionPill("📷 USB-Кам", height=32)
        b_fw.clicked.connect(self._on_open_firewall); b_adb.clicked.connect(self._on_try_adb); self.btn_usb_cam.clicked.connect(self._on_cycle_usb_cam)
        net_btns.addWidget(b_fw); net_btns.addWidget(b_adb); net_btns.addWidget(self.btn_usb_cam); l_c2.addLayout(net_btns)

        self.phone_preview = PhoneGlassPreview(); l_c2.addWidget(self.phone_preview, alignment=Qt.AlignmentFlag.AlignCenter)
        self.sw_use_stereo = GlassToggleCard("Использовать 2-ю камеру (3D глубина Z)", "", cfg.use_stereo, "#34D399", 33)
        self.sw_use_stereo.toggled.connect(lambda v: self._set_and_save("use_stereo", v)); l_c2.addWidget(self.sw_use_stereo)
        self.sw_use_srot = GlassToggleCard("Сливать повороты с 2-й камеры (при боке)", "", cfg.use_stereo_rot, "#38BDF8", 33)
        self.sw_use_srot.toggled.connect(lambda v: self._set_and_save("use_stereo_rot", v)); l_c2.addWidget(self.sw_use_srot)

        c2b = QHBoxLayout()
        self.btn_stereo_cal = GlassActionPill("🔗 Калибр. 2 камеры", primary=True, height=36)
        self.btn_stereo_fin = GlassActionPill("✓ Готово", height=36); self.btn_stereo_fin.setEnabled(False)
        b_sr = GlassActionPill("↺ Сброс", height=36)
        self.btn_stereo_cal.clicked.connect(self._on_stereo_cal_toggle); self.btn_stereo_fin.clicked.connect(self._on_stereo_cal_finish); b_sr.clicked.connect(self._on_stereo_reset)
        c2b.addWidget(self.btn_stereo_cal, 3); c2b.addWidget(self.btn_stereo_fin, 2); c2b.addWidget(b_sr, 2); l_c2.addLayout(c2b)
        l_c2.addStretch(); self.stack.addWidget(p_c2)

        self.adb_msg_signal.connect(self._on_adb_msg)
        self.worker = TrackerWorker(self.cfg, self.bridge)
        self.worker.frame_ready.connect(self.viewport.update_frame)
        self.worker.phone_preview_ready.connect(self.phone_preview.update_preview)
        self.worker.stereo_status_ready.connect(self._on_stereo_status)
        self.worker.state_synced.connect(self.sync_from_hotkeys)
        self.worker.error_signal.connect(self.viewport.show_error)
        self.worker.start()

        # Трей + глобальный Insert: окно можно скрыть/вернуть из любого приложения.
        from .shell import WindowShell
        self.shell = WindowShell(self, QApplication.instance())
        self._force_quit = False

    def _switch_tab(self, idx: int): self.tabs.setIndex(idx); self.stack.setCurrentIndex(idx)

    def _refresh_url_labels(self, hits: int, err: str):
        self.lbl_phone_url.setText(self.bridge.url if not self.bridge.error else f"ERR: {self.bridge.error}")
        self.btn_next_ip.setText(f"IP {self.bridge.ip_idx + 1}/{len(self.all_ips)}")
        self.lbl_phone_net.setText(f"Тест: {self.bridge.http_url}  •  Запросов: {hits}" + (f" | {err}" if err else ""))

    def _on_next_ip(self):
        self.bridge.next_ip()
        with self.bridge.lock: hits, err = self.bridge.http_hits, self.bridge.last_err
        self._refresh_url_labels(hits, err)

    def _on_rescan_ips(self):
        self.all_ips = get_all_local_ips(); self.bridge.refresh_ips(self.all_ips)
        with self.bridge.lock: hits, err = self.bridge.http_hits, self.bridge.last_err
        self._refresh_url_labels(hits, err); self._on_adb_msg("#7DD3FC", f"⟳ Найдены IP: {', '.join(self.all_ips)}")

    def _on_copy_url(self):
        if QApplication.clipboard(): QApplication.clipboard().setText(self.bridge.url)
        self._on_adb_msg("#7DD3FC", f"📋 Скопировано: {self.bridge.url}")

    def _on_open_firewall(self):
        ok = open_windows_firewall((self.bridge.tls_port, self.bridge.http_port))
        if ok: self._on_adb_msg("#34D399", "🛡 Порты 8443/8080 и Python открыты — обновите сайт на телефоне!")
        else: self._on_adb_msg("#FB7185", "⚠ Запрос Firewall отменён (нужно подтвердить окно администратора)")

    def _on_cycle_usb_cam(self):
        with self.cfg.lock:
            cur = self.cfg.usb_cam_idx
            nxt = 1 if cur == -1 else (2 if cur == 1 else -1)
            self.cfg.usb_cam_idx = nxt
        self.btn_usb_cam.setText("📷 Сайт/WiFi" if nxt >= 1 else "📷 USB-Кам")
        self.btn_usb_cam.setPrimary(nxt >= 1)
        if nxt >= 1: self._on_adb_msg("#7DD3FC", f"📷 Поиск USB-камеры #{nxt} (DroidCam / Iriun / 2-я вебка)...")
        else: self.phone_preview.set_disconnected(); self._on_adb_msg("#94A3B8", "🌐 Возврат на сайт с телефона")

    def _on_adb_msg(self, color: str, msg: str):
        self.lbl_phone_stat.setStyleSheet(f"color: {color}; font-size: 10.3px; font-weight: 600; border: none; background: transparent;")
        self.lbl_phone_stat.setText(msg)

    def _on_try_adb(self):
        if self._adb_busy: return
        self._adb_busy = True
        self._on_adb_msg("#7DD3FC", "🔌 Проверка ADB (если нет — скачаю Google platform-tools ~6МБ)...")

        def worker_adb():
            try:
                adb = find_or_install_adb(); cwd = str(adb.parent)
                out = subprocess.check_output([str(adb), "devices"], cwd=cwd, creationflags=0x08000000, timeout=8).decode("utf-8", errors="ignore")
                lines = [ln.strip() for ln in out.splitlines()[1:] if ln.strip()]
                if not lines:
                    self.adb_msg_signal.emit("#FB7185", "⚠ Телефон не виден по ADB! Включите «Отладка по USB» на Android (или «USB-модем» + ⟳).")
                    return
                if any("unauthorized" in ln for ln in lines):
                    self.adb_msg_signal.emit("#FBBF24", "📱 Посмотрите на экран телефона, нажмите «Разрешить отладку по USB» и жмите 🔌 снова!")
                    return
                subprocess.check_call([str(adb), "reverse", f"tcp:{self.bridge.http_port}", f"tcp:{self.bridge.http_port}"], cwd=cwd, creationflags=0x08000000, timeout=5)
                subprocess.check_call([str(adb), "reverse", f"tcp:{self.bridge.tls_port}", f"tcp:{self.bridge.tls_port}"], cwd=cwd, creationflags=0x08000000, timeout=5)
                url_usb = f"http://127.0.0.1:{self.bridge.http_port}"
                subprocess.call([str(adb), "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url_usb], cwd=cwd, creationflags=0x08000000, timeout=5)
                self.adb_msg_signal.emit("#34D399", f"🔌 USB ADB OK! Открыл на телефоне: {url_usb} → жмите «Запустить камеру»!")
            except Exception as e:
                self.adb_msg_signal.emit("#FB7185", f"⚠ Ошибка ADB: {str(e)[:70]}")
            finally:
                self._adb_busy = False

        threading.Thread(target=worker_adb, daemon=True).start()

    def _on_stereo_cal_toggle(self):
        with self.cfg.lock: self.cfg.stereo_calib_active = not self.cfg.stereo_calib_active; act = self.cfg.stereo_calib_active
        self.btn_stereo_fin.setEnabled(False)
        if not act: self.btn_stereo_cal.setText("🔗 Калибр. 2 камеры")

    def _on_stereo_cal_finish(self):
        with self.cfg.lock: self.cfg.stereo_calib_finish_now = True

    def _on_stereo_reset(self):
        with self.cfg.lock:
            self.cfg.stereo_calib_active = self.cfg.stereo_calibrated = False
            self.cfg.stereo_R_AB, self.cfg.stereo_t_AB, self.cfg.stereo_phone_f, self.cfg.stereo_info = json.loads(json.dumps(I3)), [0.45, 0.0, 0.0], 0.80, ""
        self.cfg.save(); self._on_adb_msg("#94A3B8", "↺ Стерео-калибровка сброшена")

    def _on_stereo_status(self, st: dict):
        if st.get("calib_done"):
            self.btn_stereo_cal.setText("🔗 Калибр. 2 камеры"); self.btn_stereo_fin.setEnabled(False)
            self._on_adb_msg("#34D399" if st.get("ok") else "#FB7185", ("✅ " if st.get("ok") else "⚠ ") + st.get("info", ""))
            return
        self._refresh_url_labels(st.get("http_hits", 0), st.get("err", ""))
        if self._adb_busy: return
        alive, fps, cal_act, samp = st.get("phone_alive", False), st.get("phone_fps", 0.0), st.get("calib_active", False), st.get("samples", 0)
        if not alive: self.phone_preview.set_disconnected()
        self.btn_stereo_fin.setEnabled(cal_act and samp >= 20)
        if cal_act:
            self.btn_stereo_cal.setText(f"⏹ Стоп ({samp}/65)")
            self._on_adb_msg("#7DD3FC", f"🔄 Плавно водите 1 открытой рукой перед 2 камерами: {samp}/65")
        else:
            self.btn_stereo_cal.setText("🔗 Калибр. 2 камеры")
            with self.cfg.lock: cal_ok, info_txt = self.cfg.stereo_calibrated, self.cfg.stereo_info
            if alive and cal_ok: self._on_adb_msg("#34D399", f"🟢 Стерео активно ({fps:.0f} FPS) • {info_txt}")
            elif alive: self._on_adb_msg("#FBBF24", f"🟡 Камера 2 подключена ({fps:.0f} FPS) — нажмите «Калибр. 2 камеры»")

    def _on_hand_edit_mode_changed(self, idx: int):
        self._hand_edit_mode = idx
        with self.cfg.lock: pv, rv = (int(self.cfg.right_base_pitch), int(self.cfg.right_base_roll)) if idx == 2 else (int(self.cfg.left_base_pitch), int(self.cfg.left_base_roll))
        self.sl_hpitch.blockSignals(True); self.sl_hroll.blockSignals(True); self.sl_hpitch.setValue(pv); self.sl_hroll.setValue(rv); self.lbl_hpitch_val.setText(f"{pv:+d}°"); self.lbl_hroll_val.setText(f"{rv:+d}°"); self.sl_hpitch.blockSignals(False); self.sl_hroll.blockSignals(False)

    def _on_hand_pitch_changed(self, v: int):
        with self.cfg.lock:
            if self._hand_edit_mode in (0, 1): self.cfg.left_base_pitch = float(v)
            if self._hand_edit_mode in (0, 2): self.cfg.right_base_pitch = float(v)
        self.cfg.save()

    def _on_hand_roll_changed(self, v: int):
        with self.cfg.lock:
            if self._hand_edit_mode == 0: self.cfg.left_base_roll, self.cfg.right_base_roll = float(v), float(-v)
            elif self._hand_edit_mode == 1: self.cfg.left_base_roll = float(v)
            else: self.cfg.right_base_roll = float(v)
        self.cfg.save()

    def _on_calib_start_cancel(self):
        with self.cfg.lock:
            if self.cfg.game_calib_step == 0: self._calib_pos_rows, self._calib_rot_rows, self._calib_head_rows = [None, None, None], [None, None, None], [None, None]; self.cfg.game_calib_step = 1
            else: self.cfg.game_calib_step = 0
        self._refresh_calib_ui()

    def _on_calib_rot_only(self):
        with self.cfg.lock: self._calib_rot_rows = [None, None, None]; self.cfg.game_calib_step = 4
        self._refresh_calib_ui()
    def _on_calib_head_only(self):
        with self.cfg.lock: self._calib_head_rows = [None, None]; self.cfg.game_calib_step = 7
        self._refresh_calib_ui()

    def _on_calib_back(self):
        with self.cfg.lock:
            st = self.cfg.game_calib_step
            if st > 1:
                ns = st - 1
                if ns <= 3: self._calib_pos_rows[ns - 1] = None
                elif ns <= 6: self._calib_rot_rows[ns - 4] = None
                else: self._calib_head_rows[ns - 7] = None
                self.cfg.game_calib_step = ns
        self._refresh_calib_ui()

    def _on_calib_reset_matrices(self):
        with self.cfg.lock:
            self.cfg.M_game_pos, self.cfg.M_game_rot, self.cfg.M_head_rot = json.loads(json.dumps(I3)), json.loads(json.dumps(I3)), json.loads(json.dumps(I3))
            self.cfg.game_calib_step = 0; self._calib_pos_rows, self._calib_rot_rows, self._calib_head_rows = [None, None, None], [None, None, None], [None, None]
        self.cfg.save(); self._refresh_calib_ui()

    def _on_calib_answer(self, btn_idx: int):
        saved_now = reset_head_inv = False
        with self.cfg.lock:
            step = self.cfg.game_calib_step
            if step == 0: return
            if step in (1, 2, 3):
                self._calib_pos_rows[step - 1] = self.POS_OPTIONS[btn_idx][2][:]
                if step < 3: self.cfg.game_calib_step = step + 1
                else: self.cfg.M_game_pos = [r[:] for r in self._calib_pos_rows]; self.cfg.game_calib_step = 4; saved_now = True
            elif step in (4, 5, 6):
                self._calib_rot_rows[step - 4] = self.ROT_OPTIONS[btn_idx][2][:]
                if step < 6: self.cfg.game_calib_step = step + 1
                else: self.cfg.M_game_rot = [r[:] for r in self._calib_rot_rows]; self.cfg.game_calib_step = 7; saved_now = True
            elif step in (7, 8):
                self._calib_head_rows[step - 7] = self.HEAD_OPTIONS[btn_idx][2][:]
                if step == 7: self.cfg.game_calib_step = 8
                else:
                    ry, rx = self._calib_head_rows[0], self._calib_head_rows[1]
                    self.cfg.M_head_rot = [rx[:], ry[:], np.cross(np.array(rx, dtype=np.float64), np.array(ry, dtype=np.float64)).tolist()]
                    self.cfg.inv_yaw = self.cfg.inv_pitch = False; self.cfg.game_calib_step = 0; saved_now = reset_head_inv = True
        if reset_head_inv: self.sw_iyaw.setChecked(False); self.sw_ipitch.setChecked(False)
        if saved_now: self.cfg.save(); threading.Thread(target=winsound.Beep, args=(1200, 180), daemon=True).start()
        else: threading.Thread(target=winsound.Beep, args=(820, 90), daemon=True).start()
        self._refresh_calib_ui()

    def _refresh_calib_ui(self):
        with self.cfg.lock: step, mp_m, mr_m, mh_m = self.cfg.game_calib_step, self.cfg.M_game_pos, self.cfg.M_game_rot, self.cfg.M_head_rot
        self.lbl_cal_mat_pos.setText("Позиция: " + describe_mat3(mp_m, False))
        self.lbl_cal_mat_rot.setText("Кисти:    " + describe_mat3(mr_m, True))
        self.lbl_cal_mat_head.setText("Голова:  " + describe_mat3(mh_m, True))
        if step == 0:
            self.lbl_cal_title.setText("Калибровка осей и камеры по Roblox"); self.lbl_cal_desc.setText("1–3: позиция рук, 4–6: поворот кистей/луча, 7–8: камера головы.")
            self.btn_cal_start.setText("▶ Полная калибр. (1–8)"); self.btn_cal_start.setPrimary(True); self.btn_cal_head.setEnabled(True); self.btn_cal_rot.setEnabled(True); self.btn_cal_back.setEnabled(False)
            for i, b in enumerate(self.cal_dir_btns): b.setText(self.POS_OPTIONS[i][0]); b.setEnabled(False)
            return
        self.btn_cal_start.setText("⏹ Отмена"); self.btn_cal_start.setPrimary(False); self.btn_cal_head.setEnabled(False); self.btn_cal_rot.setEnabled(False); self.btn_cal_back.setEnabled(step > 1)
        if step in (1, 2, 3):
            self.lbl_cal_title.setText(f"ШАГ {step}/8 • ПОЗИЦИЯ РУК ({('+X','+Y','+Z')[step-1]})"); self.lbl_cal_desc.setText("Смотрите в Roblox: куда плавно уезжают руки от центра?")
            used = {max(range(3), key=lambda k: abs(r[k])) for r in self._calib_pos_rows[:step - 1] if r is not None}
            for i, (lbl, ax, _) in enumerate(self.POS_OPTIONS): self.cal_dir_btns[i].setText(lbl); self.cal_dir_btns[i].setEnabled(ax not in used)
        elif step in (4, 5, 6):
            self.lbl_cal_title.setText(f"ШАГ {step}/8 • ПОВОРОТ КИСТИ/ЛУЧА ({('+X','+Y','+Z')[step-4]})"); self.lbl_cal_desc.setText("Смотрите на кончик пальцев/луч: вверх-вниз, влево-вправо или креном?")
            used = {max(range(3), key=lambda k: abs(r[k])) for r in self._calib_rot_rows[:step - 4] if r is not None}
            for i, (lbl, ax, _) in enumerate(self.ROT_OPTIONS): self.cal_dir_btns[i].setText(lbl); self.cal_dir_btns[i].setEnabled(ax not in used)
        else:
            self.lbl_cal_title.setText(f"ШАГ {step}/8 • КАМЕРА ГОЛОВЫ ({'+Y' if step == 7 else '+X'})"); self.lbl_cal_desc.setText("Смотрите в Roblox: куда поворачивается ВЗГЛЯД КАМЕРЫ?")
            used = {max(range(3), key=lambda k: abs(self._calib_head_rows[0][k]))} if (step == 8 and self._calib_head_rows[0] is not None) else set()
            for i, (lbl, ax, _) in enumerate(self.HEAD_OPTIONS): self.cal_dir_btns[i].setText(lbl); self.cal_dir_btns[i].setEnabled(ax not in used)

    def showEvent(self, e):
        super().showEvent(e)
        enable_native_acrylic_glass(int(self.winId()))

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.hide_to_tray()
        else:
            super().keyPressEvent(e)

    def hide_to_tray(self):
        if getattr(self, "shell", None) is not None:
            self.shell.hide_to_tray()
        else:
            self.showMinimized()

    def quit_app(self):
        self._force_quit = True
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def toggle_pin(self):
        with self.cfg.lock: self.cfg.pinned = not self.cfg.pinned; pin = self.cfg.pinned
        self.pin_pill.setText("📌 Поверх" if pin else "📌 Обычн.")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | (Qt.WindowType.WindowStaysOnTopHint if pin else Qt.WindowType.Widget))
        self.show(); enable_native_acrylic_glass(int(self.winId())); self.cfg.save()

    def _set_cfg(self, attr: str, val):
        with self.cfg.lock: setattr(self.cfg, attr, val)

    def _set_and_save(self, attr: str, val): self._set_cfg(attr, val); self.cfg.save()

    def _update_pause_visual(self, paused: bool):
        self.btn_pause.setText("▶ Продолжить (F10)" if paused else "⏸ Пауза (F10)"); self.btn_pause.setPrimary(paused)
        self.dot.setStyleSheet(f"color: {'#F59E0B' if paused else '#34D399'}; font-size: 11px; background: transparent;")

    def on_exp_toggled(self, val: bool):
        with self.cfg.lock: self.cfg.fast_exp, self.cfg.req_apply_exp = val, True
        self.cfg.save()

    def on_pause_clicked(self):
        with self.cfg.lock: self.cfg.paused = not self.cfg.paused; p = self.cfg.paused
        self._update_pause_visual(p)

    def on_reset_defaults(self):
        self.cfg.reset_defaults(); self.seg_mode.setIndex(self.cfg.mouse_mode); self.seg_tmethod.setIndex(self.cfg.turn_method)
        for sw, v in ((self.sw_irp, self.cfg.inv_right_pitch), (self.sw_irr, self.cfg.inv_right_roll), (self.sw_flip, self.cfg.flip_180), (self.sw_lock, self.cfg.head_locked), (self.sw_swap, self.cfg.swap_hands), (self.sw_mir, self.cfg.mirror_preview), (self.sw_iyaw, self.cfg.inv_yaw), (self.sw_ipitch, self.cfg.inv_pitch), (self.sw_auto, self.cfg.head_autoturn), (self.sw_exp, self.cfg.fast_exp), (self.sw_use_stereo, self.cfg.use_stereo), (self.sw_use_srot, self.cfg.use_stereo_rot)):
            sw.setChecked(v)
        self.sl_lpitch.setValue(int(self.cfg.laser_pitch_deg)); self.sl_sticky.setValue(int(round(self.cfg.stick_y_offset * 100)))
        self._on_hand_edit_mode_changed(self._hand_edit_mode); self.sl_deg.setValue(int(self.cfg.autoturn_deg)); self.sl_spd.setValue(int(self.cfg.autoturn_speed_deg))
        self.sl_scl.setValue(int(self.cfg.hand_scale * 100)); self.sl_smt.setValue(int(self.cfg.smooth_cutoff * 10))
        self._calib_pos_rows, self._calib_rot_rows, self._calib_head_rows = [None, None, None], [None, None, None], [None, None]
        self._refresh_calib_ui(); self._update_pause_visual(False)

    def sync_from_hotkeys(self, snap: dict):
        self.seg_mode.setIndex(snap["mouse_mode"]); self.seg_tmethod.setIndex(snap["turn_method"])
        self.sw_flip.setChecked(snap["flip_180"]); self.sw_lock.setChecked(snap["head_locked"]); self.sw_iyaw.setChecked(snap["inv_yaw"]); self.sw_ipitch.setChecked(snap["inv_pitch"])
        self.sw_auto.setChecked(snap["head_autoturn"]); self.sw_exp.setChecked(snap["fast_exp"]); self._update_pause_visual(snap["paused"])

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and e.position().y() < 42: self._drag_pos = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag_pos is not None: self.move(e.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, e):
        if self._drag_pos is not None:
            self._drag_pos = None
            with self.cfg.lock: self.cfg.win_x, self.cfg.win_y = self.x(), self.y()
            self.cfg.save()

    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        gr = QLinearGradient(0, 0, 0, self.height()); gr.setColorAt(0.0, QColor(255, 255, 255, 18)); gr.setColorAt(0.3, QColor(18, 24, 38, 25)); gr.setColorAt(1.0, QColor(10, 14, 24, 45))
        p.setBrush(QBrush(gr)); p.setPen(QPen(QColor(255, 255, 255, 65), 1.0)); p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 16, 16)

    def closeEvent(self, e):
        if not getattr(self, "_force_quit", False) and getattr(self, "shell", None) is not None:
            # Крестик/Alt+F4 прячет в трей, а не убивает трекинг.
            e.ignore()
            self.hide_to_tray()
            return
        with self.cfg.lock: self.cfg.game_calib_step = 0; self.cfg.stereo_calib_active = False; self.cfg.win_x, self.cfg.win_y = self.x(), self.y()
        self.cfg.save(); self.worker.stop(); self.bridge.stop(); super().closeEvent(e)

