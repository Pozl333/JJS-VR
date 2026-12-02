"""Нода веб-камеры: захват кадров OpenCV и подготовка изображения для ИИ."""

import time

import cv2
import numpy as np

from .config import CAM_FPS, CAM_HEIGHT, CAM_WIDTH, CAMERA_INDEX
_GAMMA_LUT = np.array([min(255, int(((i / 255.0) ** 0.68) * 255.0 + 0.5)) for i in range(256)], dtype=np.uint8)

def enhance_for_ai(rgb_img: np.ndarray) -> np.ndarray:
    return cv2.LUT(rgb_img, _GAMMA_LUT) if float(rgb_img[::8, ::8].mean()) < 118.0 else rgb_img


def open_best_camera():
    def try_backend(backend):
        cap = cv2.VideoCapture(CAMERA_INDEX, backend)
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAM_WIDTH)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAM_HEIGHT)
        cap.set(cv2.CAP_PROP_FPS, CAM_FPS)
        cap.set(cv2.CAP_PROP_AUTOFOCUS, 0)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        if not cap.isOpened():
            return None, 0.0
        for _ in range(3):
            cap.read()
        t0 = time.perf_counter()
        ok_cnt = sum(1 for _ in range(5) if cap.read()[0])
        return cap, ok_cnt / max(time.perf_counter() - t0, 1e-3)

    cap_ds, fps_ds = try_backend(cv2.CAP_DSHOW)
    if cap_ds and fps_ds >= 15.0:
        return cap_ds
    cap_ms, fps_ms = try_backend(cv2.CAP_MSMF)
    if cap_ms and fps_ms > fps_ds:
        if cap_ds:
            cap_ds.release()
        return cap_ms
    if cap_ms:
        cap_ms.release()
    if cap_ds:
        return cap_ds
    raise RuntimeError("Веб-камера не найдена.")
