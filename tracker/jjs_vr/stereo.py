"""Нода стерео: калибровка 2-й камеры и триангуляция 3D-глубины рук.

Сопоставляет лучи из основной камеры и телефона (essential matrix + RANSAC),
калибрует базу/фокус, затем по midpoint-триангуляции даёт метрический Z.
"""

import math

import cv2
import numpy as np

from .math3d import clamp

C_FLIP = np.diag([-1.0, -1.0, 1.0])

# Точки кисти для стерео: ладонь (стабильна) + кончики (форма).
PALM_IDS = (0, 5, 9, 13, 17)
STEREO_IDS = (0, 5, 9, 13, 17, 4, 8, 12, 16, 20)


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
    if best is not None:
        try:
            R_ref, t_ref, f_ref = refine_stereo_pose(
                samples, w_A, h_A, w_B, h_B, best[0], best[1], best[2])
            best = (R_ref, t_ref, f_ref, best[3])
        except Exception:
            pass
    return (True, best[0], best[1], best[2], best[3]) if best else (
        False, None, None, 0.80, "Поставьте камеры под углом 30–75° и плавно водите рукой")


def _obs_points(obs):
    return obs.get("lm_all") or obs.get("lm5") or []


def stereo_pair_cost(ha, hb, w_A, h_A, w_B, h_B, R_AB, t_AB, f_B, ids=PALM_IDS):
    """Робастная стоимость соответствия двух рук по нескольким точкам.

    Возвращает медианную невязку триангуляции (м) или None, если пара не сходится.
    """
    pA, pB = _obs_points(ha), _obs_points(hb)
    if len(pA) < max(ids) + 1 or len(pB) < max(ids) + 1:
        return None
    misses = []
    for i in ids:
        uA = norm_to_ray_xy(pA[i][0], pA[i][1], w_A, h_A, 0.90, False)
        uB = norm_to_ray_xy(pB[i][0], pB[i][1], w_B, h_B, f_B, True)
        _, miss = triangulate_ray_midpoint(uA, uB, R_AB, t_AB)
        if miss < 0.12:
            misses.append(miss)
    if len(misses) < 3:
        return None
    return float(np.median(misses)) + 0.03 * (len(ids) - len(misses))


def triangulate_hand(ha, hb, w_A, h_A, w_B, h_B, R_AB, t_AB, f_B, ids=STEREO_IDS):
    """Мультиточечная триангуляция кисти: робастный 3D-центр и глубина.

    Вместо одной точки p9 (шумно) триангулируются ладонь + пальцы,
    выбросы отсекаются по медиане, итог — взвешенный центр.
    """
    pA, pB = _obs_points(ha), _obs_points(hb)
    if len(pA) < max(ids) + 1 or len(pB) < max(ids) + 1:
        return None
    records = []
    for i in ids:
        uA = norm_to_ray_xy(pA[i][0], pA[i][1], w_A, h_A, 0.90, False)
        uB = norm_to_ray_xy(pB[i][0], pB[i][1], w_B, h_B, f_B, True)
        p3, miss = triangulate_ray_midpoint(uA, uB, R_AB, t_AB)
        if p3 is None or miss > 0.10:
            continue
        records.append((i, np.asarray(p3, dtype=np.float64), float(miss)))
    if len(records) < 3:
        return None

    P = np.array([r[1] for r in records])
    med = np.median(P, axis=0)
    d = np.linalg.norm(P - med, axis=1)
    mad = float(np.median(d)) + 1e-6
    keep = d < max(0.045, 3.0 * mad)
    if int(keep.sum()) < 3:
        keep = d <= float(np.percentile(d, 60))
    kept = [r for r, k in zip(records, keep) if k]
    Pk = np.array([r[1] for r in kept])
    wk = np.array([1.0 / (0.01 + r[2]) for r in kept])
    center = np.average(Pk, axis=0, weights=wk)

    z_by_id = {r[0]: float(r[1][2]) for r in kept}
    # Центр ладони (медиана по точкам) — робастная опора кадра.
    z_center = float(np.median(Pk[:, 2]))
    # Базовая глубина — сама точка 9 (она же используется трекером), но только
    # если ладонь подтверждает её: так отсекаются срывы на плохой калибровке.
    z_p9 = z_by_id.get(9, z_center)
    if abs(z_p9 - z_center) > 0.06:
        z_p9 = z_center

    spread = float(np.median(np.linalg.norm(Pk - center, axis=1)))
    med_miss = float(np.median([r[2] for r in kept]))
    conf = clamp((0.07 - med_miss) / 0.06, 0.0, 1.0)
    conf *= clamp(len(kept) / 5.0, 0.0, 1.0)
    conf *= clamp(1.0 - spread / 0.12, 0.2, 1.0)
    return {
        "z": z_p9,
        "z_center": z_center,
        "center": center,
        "conf": conf,
        "inliers": len(kept),
        "spread": spread,
        "miss": med_miss,
    }


def _ray_unit(nx, ny, w, h, f_rel, use_max_dim):
    f_px = f_rel * (max(w, h) if use_max_dim else w)
    u = np.stack([((nx - 0.5) * w) / f_px, ((ny - 0.5) * h) / f_px,
                  np.ones_like(np.asarray(nx, dtype=np.float64))], axis=-1)
    u /= np.maximum(np.linalg.norm(u, axis=-1, keepdims=True), 1e-8)
    return u


def _triangulate_midpoint_batch(uA, dB, R_AB, t_AB):
    """Векторная midpoint-триангуляция: uA/dB — массивы (..., 3)."""
    v = dB @ R_AB
    O_B = -(R_AB.T @ np.asarray(t_AB, dtype=np.float64))
    w0 = -O_B
    b = np.sum(uA * v, axis=-1)
    denom = 1.0 - b * b
    d = uA @ w0
    e = v @ w0
    safe = np.where(np.abs(denom) < 1e-8, 1e-8, denom)
    s_best = (b * e - d) / safe
    t_best = (e - b * d) / safe
    valid = (denom >= 0.015) & (s_best >= 0.14) & (s_best <= 2.00) & (t_best >= 0.14) & (t_best <= 2.00)
    pA = s_best[..., None] * uA
    pB = O_B + t_best[..., None] * v
    return 0.5 * (pA + pB), valid


def refine_stereo_pose(samples, w_A, h_A, w_B, h_B, R_AB, t_AB, f_B, iters: int = 12):
    """Робастное уточнение (R, t, f) по всем кадрам калибровки.

    LM-оптимизация репроекционной ошибки в камере B: каждая точка
    триангулируется, проецируется обратно в B и сравнивается с детекцией.
    Уменьшает ошибку поворота/направления базы, которая и даёт основной
    вклад в ошибку глубины на расстоянии.
    """
    A = np.array([[lm[0], lm[1]] for s in samples for lm in s["lmA_5"]], dtype=np.float64)
    B = np.array([[lm[0], lm[1]] for s in samples for lm in s["lmB_5"]], dtype=np.float64)
    if len(A) < 30:
        return R_AB, t_AB, f_B
    uA = _ray_unit(A[:, 0], A[:, 1], w_A, h_A, 0.90, False)
    gtB = np.stack([B[:, 0] * w_B, B[:, 1] * h_B], axis=-1)
    rvec0, _ = cv2.Rodrigues(R_AB)
    x = np.array([*rvec0.reshape(3), *np.asarray(t_AB, dtype=np.float64), float(f_B)], dtype=np.float64)
    scale_px = float(max(w_B, h_B))

    def residuals(p):
        R = cv2.Rodrigues(p[:3])[0]
        t = p[3:6]
        dB = _ray_unit(B[:, 0], B[:, 1], w_B, h_B, p[6], True)
        p3, valid = _triangulate_midpoint_batch(uA, dB, R, t)
        camB = p3 @ R.T + t
        z = np.clip(camB[:, 2:3], 1e-4, None)
        fx = p[6] * scale_px
        proj = np.concatenate([(camB[:, 0:1] / z) * fx + w_B * 0.5,
                               (camB[:, 1:2] / z) * fx + h_B * 0.5], axis=1)
        r = ((proj - gtB) / scale_px).reshape(-1)
        r[~valid.repeat(2)] = 1.0
        return r

    lam = 1e-3
    r0 = residuals(x)
    cost = float(r0 @ r0)
    for _ in range(iters):
        J = np.zeros((len(r0), 7), dtype=np.float64)
        for j in range(7):
            step = 1e-5 if j < 6 else 1e-4
            xp = x.copy()
            xp[j] += step
            J[:, j] = (residuals(xp) - r0) / step
        A_mat = J.T @ J + lam * np.eye(7)
        g = J.T @ r0
        try:
            dx = -np.linalg.solve(A_mat, g)
        except np.linalg.LinAlgError:
            break
        xn = x + dx
        if not (0.30 < xn[6] < 2.0 and np.all(np.isfinite(xn))):
            lam *= 4.0
            continue
        rn = residuals(xn)
        cn = float(rn @ rn)
        if cn < cost:
            x, r0, cost = xn, rn, cn
            lam = max(lam * 0.5, 1e-6)
            if float(np.linalg.norm(dx)) < 1e-7:
                break
        else:
            lam *= 4.0
            if lam > 1e6:
                break
    R_ref = cv2.Rodrigues(x[:3])[0]
    t_ref = x[3:6]
    # Масштаб после уточнения снова приводим к метрам по известной длине ладони.
    scales = []
    for k in range(0, len(A), 5):
        p3s = []
        for j in range(5):
            uA_s = norm_to_ray_xy(A[k + j][0], A[k + j][1], w_A, h_A, 0.90, False)
            uB_s = norm_to_ray_xy(B[k + j][0], B[k + j][1], w_B, h_B, x[6], True)
            p3, _ = triangulate_ray_midpoint(uA_s, uB_s, R_ref, t_ref)
            if p3 is None:
                p3s = []
                break
            p3s.append(p3)
        if len(p3s) == 5:
            d09 = float(np.linalg.norm(p3s[2] - p3s[0]))
            d517 = float(np.linalg.norm(p3s[4] - p3s[1]))
            if d09 > 1e-4:
                scales.append(samples[k // 5]["d09_m"] / d09)
            if d517 > 1e-4:
                scales.append(samples[k // 5]["d517_m"] / d517)
    if len(scales) >= 8:
        sc = float(np.median(scales))
        if 0.12 <= sc <= 2.60:
            t_ref = t_ref * sc
    return R_ref, t_ref, float(x[6])
