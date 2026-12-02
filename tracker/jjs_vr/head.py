"""Нода головы: 6DoF поза головы из лицевых ориентиров (face landmarker).

Считает позицию, yaw/pitch по глазам/лбу/подбородку и базовую точку лица,
относительно которой руки вычисляют свою позицию.
"""

import math

import numpy as np

from .math3d import clamp


def extract_unflipped_face(flm, w: int, h: int):
    """Поза головы из landmarks. Возвращает (raw_pos, yaw, pitch, nose, face_cam)."""
    # Внутренние ориентиры (глаза, лоб, подбородок, нос) — наушники по бокам не сбивают угол!
    nose = flm[1]
    eye_r, eye_l, fore, chin = flm[33], flm[263], flm[10], flm[152]

    def p3(lm):
        return np.array([-lm.x, -lm.y * (h / max(w, 1)), lm.z], dtype=np.float64)

    v_right = p3(eye_r) - p3(eye_l)
    v_up = p3(fore) - p3(chin)
    nr, nu = float(np.linalg.norm(v_right)), float(np.linalg.norm(v_up))
    if nr > 1e-5 and nu > 1e-5:
        v_right /= nr
        v_up /= nu
        v_out = np.cross(v_up, v_right)
        vo = float(np.linalg.norm(v_out))
        if vo > 1e-5:
            v_out /= vo
            yaw_deg = clamp(math.degrees(math.atan2(-v_out[0], -v_out[2])), -75.0, 75.0)
            pitch_deg = clamp(math.degrees(math.atan2(v_out[1], math.hypot(v_out[0], v_out[2]))), -60.0, 60.0)
        else:
            yaw_deg = pitch_deg = 0.0
    else:
        yaw_deg = pitch_deg = 0.0

    mid_x = 0.5 * (eye_r.x + eye_l.x)
    mid_y = 0.5 * (fore.y + chin.y)
    eye_px = max(math.hypot((eye_l.x - eye_r.x) * w, (eye_l.y - eye_r.y) * h), 14.0)
    face_z_m = clamp((w * 0.90 * 0.095) / eye_px, 0.25, 1.50)
    raw_pos = [(0.5 - mid_x) * 0.55, (0.5 - mid_y) * 0.45, (0.60 - face_z_m) * 0.65]
    return raw_pos, yaw_deg, pitch_deg, nose, (mid_x, mid_y, face_z_m)
