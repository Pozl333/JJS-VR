"""Нода стерео: калибровка 2-й камеры и триангуляция 3D-глубины рук.

Сопоставляет лучи из основной камеры и телефона (essential matrix + RANSAC),
калибрует базу/фокус, затем по midpoint-триангуляции даёт метрический Z.
"""

import math

import cv2
import numpy as np

from .math3d import clamp

C_FLIP = np.diag([-1.0, -1.0, 1.0])


def norm_to_ray_xy(nx: float, ny: float, w: int, h: int, f_rel: float, use_max_dim: bool = False):
    f_px = f_rel * (max(w, h) if use_max_dim else w)
    return ((nx - 0.5) * w) / f_px, ((ny - 0.5) * h) / f_px


def triangulate_ray_midpoint(uA_xy, uB_xy, R_AB: np.ndarray, t_AB: np.ndarray):
    u = np.array([uA_xy[0], uA_xy[1], 1.0], dtype=np.float64)
    u /= max(float(np.linalg.norm(u)), 1e-8)
    dB = np.array([uB_xy[0], uB_xy[1], 1.0], dtype=np.float64)
    dB /= max(float(np.linalg.norm(dB)), 1e-8)
    v, O_B = R_AB.T @ dB, -(R_AB.T @ t_AB)
    w0 = -O_B
    b = float(np.dot(u, v))
    denom = 1.0 - b * b
    if denom < 0.015:
        return None, 999.0
    d, e = float(np.dot(u, w0)), float(np.dot(v, w0))
    s_best, t_best = (b * e - d) / denom, (e - b * d) / denom
    if not (0.14 <= s_best <= 2.00 and 0.14 <= t_best <= 2.00):
        return None, 999.0
    pA, pB = s_best * u, O_B + t_best * v
    return 0.5 * (pA + pB), float(np.linalg.norm(pA - pB))


def solve_stereo_calibration(samples: list, w_A: int, h_A: int, w_B: int, h_B: int):
    if len(samples) < 20:
        return False, None, None, 0.80, "Мало кадров (нужно >= 20)"
    best, best_score = None, 1e9
    for f_cand in (0.62, 0.72, 0.80, 0.90, 1.02):
        ptsA = np.array([norm_to_ray_xy(lm[0], lm[1], w_A, h_A, 0.90, False) for s in samples for lm in s["lmA_5"]], dtype=np.float64)
        ptsB = np.array([norm_to_ray_xy(lm[0], lm[1], w_B, h_B, f_cand, True) for s in samples for lm in s["lmB_5"]], dtype=np.float64)
        E, mask = cv2.findEssentialMat(ptsA, ptsB, cameraMatrix=np.eye(3), method=cv2.RANSAC, prob=0.999, threshold=0.008)
        if E is None or mask is None or E.shape != (3, 3):
            continue
        inl_cnt, R_AB, t_dir, pose_mask = cv2.recoverPose(E, ptsA, ptsB, cameraMatrix=np.eye(3), mask=mask)
        if inl_cnt < max(40, len(ptsA) // 3):
            continue
        t_dir = t_dir.reshape(3)
        scales, misses, angles, pm = [], [], [], pose_mask.ravel()
        for k, s in enumerate(samples):
            if not all(pm[k * 5 + j] > 0 for j in range(5)):
                continue
            p_tri, ok_5 = [], True
            for j in range(5):
                uA = norm_to_ray_xy(s["lmA_5"][j][0], s["lmA_5"][j][1], w_A, h_A, 0.90, False)
                uB = norm_to_ray_xy(s["lmB_5"][j][0], s["lmB_5"][j][1], w_B, h_B, f_cand, True)
                p3, ms = triangulate_ray_midpoint(uA, uB, R_AB, t_dir)
                if p3 is None:
                    ok_5 = False
                    break
                p_tri.append(p3)
                misses.append(ms)
                vA, vB = np.array([uA[0], uA[1], 1.0]), R_AB.T @ np.array([uB[0], uB[1], 1.0])
                angles.append(math.degrees(math.acos(clamp(float(np.dot(vA, vB)) / (np.linalg.norm(vA) * np.linalg.norm(vB)), -1.0, 1.0))))
            if not ok_5:
                continue
            d09, d517 = float(np.linalg.norm(p_tri[3] - p_tri[0])), float(np.linalg.norm(p_tri[4] - p_tri[2]))
            if d09 > 1e-4:
                scales.append(s["d09_m"] / d09)
            if d517 > 1e-4:
                scales.append(s["d517_m"] / d517)
        if len(scales) < 12:
            continue
        med_scale, med_ang = float(np.median(scales)), (float(np.median(angles)) if angles else 0.0)
        if not (0.12 <= med_scale <= 2.60) or med_ang < 12.0:
            continue
        med_miss_cm = float(np.median(misses)) * med_scale * 100.0
        score = (float(np.std(scales)) / max(med_scale, 1e-4)) * 10.0 + med_miss_cm * 0.6
        if score < best_score:
            best_score = score
            best = (R_AB, t_dir * med_scale, f_cand,
                    f"База {med_scale:.2f}м • Угол {med_ang:.0f}° • Точн. {med_miss_cm:.1f}см")
    return (True, best[0], best[1], best[2], best[3]) if best else (
        False, None, None, 0.80, "Поставьте камеры под углом 30–75° и плавно водите рукой")
