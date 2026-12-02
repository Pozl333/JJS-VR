"""Нода зрения телефона: hand landmarker по кадрам 2-й камеры (WiFi или USB)."""

import threading
import time

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision

from ..config import HAND_CONNECTIONS
from ..math3d import clamp
from ..webcam import enhance_for_ai
from PySide6.QtGui import QImage


def _edge_conf(nlm) -> float:
    return clamp((min(
        min(nlm[k].x for k in (0, 5, 9, 17)),
        1.0 - max(nlm[k].x for k in (0, 5, 9, 17)),
        min(nlm[k].y for k in (0, 5, 9, 17)),
        1.0 - max(nlm[k].y for k in (0, 5, 9, 17)),
    ) - 0.01) / 0.06, 0.0, 1.0)


class PhoneVisionWorker(threading.Thread):
    def __init__(self, cfg, bridge, hand_model: str, preview_cb):
        super().__init__(daemon=True)
        self.cfg, self.bridge, self.hand_model, self.preview_cb = cfg, bridge, hand_model, preview_cb
        self.stop_event, self.lock, self.latest_obs = threading.Event(), threading.Lock(), None
        self.usb_alive, self.usb_fps = False, 0.0

    def run(self):
        opts = vision.HandLandmarkerOptions(base_options=mp_python.BaseOptions(model_asset_path=self.hand_model), running_mode=vision.RunningMode.VIDEO, num_hands=2, min_hand_detection_confidence=0.25, min_hand_presence_confidence=0.22, min_tracking_confidence=0.22)
        last_ts, idx, usb_cap, opened_idx = 0, 0, None, -1
        with vision.HandLandmarker.create_from_options(opts) as det:
            while not self.stop_event.is_set():
                with self.cfg.lock: req_usb = self.cfg.usb_cam_idx
                if req_usb != opened_idx:
                    if usb_cap is not None: usb_cap.release(); usb_cap = None
                    self.usb_alive, opened_idx = False, req_usb
                    if req_usb >= 1:
                        c = cv2.VideoCapture(req_usb, cv2.CAP_DSHOW)
                        if not c.isOpened(): c = cv2.VideoCapture(req_usb)
                        if c.isOpened():
                            c.set(cv2.CAP_PROP_FRAME_WIDTH, 320); c.set(cv2.CAP_PROP_FRAME_HEIGHT, 240); c.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                            usb_cap = c
                if usb_cap is not None:
                    t0 = time.perf_counter(); ok, bgr = usb_cap.read(); t1 = time.perf_counter()
                    if not ok: self.usb_alive = False; time.sleep(0.02); continue
                    self.usb_alive = True; self.usb_fps = 0.85 * self.usb_fps + 0.15 * (1.0 / max(t1 - t0, 1e-3))
                    cap_ms, rx_fps = (t1 * 1000.0) - 18.0, self.usb_fps
                else:
                    if not self.bridge.frame_event.wait(0.08): continue
                    self.bridge.frame_event.clear()
                    with self.bridge.lock: pkt, rx_fps = self.bridge.latest_frame, self.bridge.rx_fps
                    if pkt is None: continue
                    cap_ms, jpg = pkt; bgr = cv2.imdecode(np.frombuffer(jpg, dtype=np.uint8), cv2.IMREAD_COLOR)
                    if bgr is None: continue
                idx += 1; rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB); ph, pw = rgb.shape[:2]
                ts_ms = max(int(time.perf_counter() * 1000), last_ts + 1); last_ts = ts_ms
                res = det.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=enhance_for_ai(rgb)), ts_ms)
                hands_b = []
                if res.hand_landmarks and res.hand_world_landmarks:
                    for i in range(len(res.hand_landmarks)):
                        nlm, wlm = res.hand_landmarks[i], res.hand_world_landmarks[i]
                        ec_B = _edge_conf(nlm)
                        hands_b.append({"p9": (nlm[9].x, nlm[9].y), "lm5": [(nlm[k].x, nlm[k].y) for k in (0, 1, 5, 9, 17)], "lm_all": [(lm.x, lm.y) for lm in nlm], "wlm": wlm, "conf": ec_B})
                        pxs = [(int(clamp(lm.x, 0, 1) * pw), int(clamp(lm.y, 0, 1) * ph)) for lm in nlm]
                        for a, b in HAND_CONNECTIONS: cv2.line(rgb, pxs[a], pxs[b], (56, 189, 248), 2)
                with self.lock: self.latest_obs = {"ts_ms": cap_ms, "rx_time": time.perf_counter(), "w": pw, "h": ph, "hands": hands_b}
                if idx % 2 == 0:
                    disp = cv2.resize(rgb, (384, 132), interpolation=cv2.INTER_NEAREST)
                    self.preview_cb(QImage(disp.data, 384, 132, 384 * 3, QImage.Format.Format_RGB888).copy(), {"connected": True, "fps": rx_fps, "hands": len(hands_b), "w": pw, "h": ph})
        if usb_cap is not None: usb_cap.release()

