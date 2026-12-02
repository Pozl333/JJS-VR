"""Конфигурация трекера: константы, пути и персистентные настройки (AppConfig)."""

import json
import threading
from pathlib import Path

from .math3d import is_valid_mat3

CAMERA_INDEX = 0
CAM_WIDTH, CAM_HEIGHT, CAM_FPS = 640, 480, 30
DRIVER_HOST, DRIVER_PORT = "127.0.0.1", 5555
PHONE_HTTPS_PORT, PHONE_HTTP_PORT = 8443, 8080
PLAYER_EYE_HEIGHT = 1.65
HAND_HEAD_BASE = [0.24, -0.28, -0.44]
MAX_ARM_LENGTH_M = 0.72
PINCH_ON = 0.34
HAND_LOSS_GRACE_SEC = 1.00

BASE_TRACKER_DIR = Path(r"C:\JJS_VR\tracker")
MODELS_DIR = BASE_TRACKER_DIR / "models"
SSL_DIR = BASE_TRACKER_DIR / "ssl"
ADB_DIR = BASE_TRACKER_DIR / "adb"
SETTINGS_FILE = BASE_TRACKER_DIR / "settings.json"
HAND_MODEL_URL = "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task"
FACE_MODEL_URL = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/latest/face_landmarker.task"
ADB_ZIP_URL = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"

HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8),
    (0, 9), (9, 10), (10, 11), (11, 12), (0, 13), (13, 14), (14, 15), (15, 16),
    (0, 17), (17, 18), (18, 19), (19, 20), (5, 9), (9, 13), (13, 17),
]
I3 = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]


class AppConfig:
    DEFAULTS = {
        "mirror_preview": True, "swap_hands": False, "mouse_mode": 0, "flip_180": True,
        "left_base_pitch": 0.0, "left_base_roll": 0.0, "right_base_pitch": 0.0, "right_base_roll": 0.0,
        "inv_right_pitch": False, "inv_right_roll": False, "laser_pitch_deg": -40.0, "stick_y_offset": -0.24,
        "head_locked": False, "inv_yaw": False, "inv_pitch": False, "head_autoturn": True, "turn_method": 0,
        "autoturn_deg": 20.0, "autoturn_speed_deg": 95.0, "fast_exp": False, "hand_scale": 1.65, "smooth_cutoff": 1.6,
        "M_game_pos": I3, "M_game_rot": I3, "M_head_rot": I3,
        "use_stereo": True, "use_stereo_rot": True, "stereo_calibrated": False,
        "stereo_R_AB": I3, "stereo_t_AB": [0.45, 0.0, 0.0], "stereo_phone_f": 0.80, "stereo_info": "",
        "left_zero_rel": [-0.18, -0.14, -0.18], "right_zero_rel": [0.18, -0.14, -0.18],
        "left_q0_inv": [1.0, 0.0, 0.0, 0.0], "right_q0_inv": [1.0, 0.0, 0.0, 0.0],
        "pinned": True, "win_x": -1, "win_y": -1,
    }

    def __init__(self):
        self.lock = threading.Lock()
        for k, v in self.DEFAULTS.items():
            setattr(self, k, json.loads(json.dumps(v)) if isinstance(v, list) else v)
        self.paused = self.req_quick_center = self.req_cam_dialog = self.req_apply_exp = False
        self.game_calib_step = 0
        self.usb_cam_idx = -1
        self.stereo_calib_active = self.stereo_calib_finish_now = False
        self.touch_x = self.touch_y = 0.0
        self.touch_lmb = self.touch_rmb = False
        self.touch_click_until = 0.0
        self.load()

    def load(self):
        try:
            if SETTINGS_FILE.exists():
                data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
                for k in self.DEFAULTS:
                    if k in data:
                        val = data[k]
                        if k in ("M_game_pos", "M_game_rot", "M_head_rot", "stereo_R_AB") and not is_valid_mat3(val):
                            continue
                        setattr(self, k, val)
        except Exception:
            pass

    def reset_defaults(self):
        with self.lock:
            for k, v in self.DEFAULTS.items():
                if k not in ("win_x", "win_y", "pinned"):
                    setattr(self, k, json.loads(json.dumps(v)) if isinstance(v, list) else v)
            self.game_calib_step = 0
            self.stereo_calib_active = False
        self.save()

    def save(self):
        try:
            SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
            with self.lock:
                data = {k: getattr(self, k) for k in self.DEFAULTS}
            SETTINGS_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass