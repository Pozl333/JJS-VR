"""Нода понимания руки в 3D-пространстве: метрическая глубина с 1 камеры.

Старый подход (одна «средняя» ладонь 9 см по размеру 0→9) врал при повороте
кисти и у разных людей. Здесь:

1. Метрический PnP: 2D-ориентиры + world_landmarks (3D в метрах) ->
   полная 6DoF поза кисти, глубина берётся из перевода, а не из размера.
2. Непрерывность по времени: предыдущая поза используется как guess,
   поэтому нет flips и скачков при вращении ладони.
3. Адаптивный fallback на размер ладони, если PnP выродился.
4. Слияние моно-глубины со стерео-глубиной по их уверенностям.
5. Коррекция параллакса: рука и лицо проецируются каждое на своей глубине.
"""

import math

import cv2
import numpy as np

from .math3d import clamp
from .stereo import PALM_IDS

FX_REL = 0.90
PNP_MAX_REPROJ_PX = 6.0


def camera_matrix(w: int, h: int, fx_rel: float = FX_REL) -> np.ndarray:
    fx = w * fx_rel
    return np.array([[fx, 0.0, w * 0.5], [0.0, fx, h * 0.5], [0.0, 0.0, 1.0]], dtype=np.float64)


def _world_array(world_lm) -> np.ndarray:
    return np.array([[lm.x, lm.y, lm.z] for lm in world_lm], dtype=np.float64)


def _image_array(norm_lm, w: int, h: int) -> np.ndarray:
    return np.array([[lm.x * w, lm.y * h] for lm in norm_lm], dtype=np.float64)


def _palm_fallback(norm_lm, world_lm, w: int, h: int, palm_m_ema: float | None = None) -> dict:
    """Глубина по размеру ладони, но с индивидуальным метрическим размером из world."""
    fx = w * FX_REL
    p0, p9 = norm_lm[0], norm_lm[9]
    palm_px = max(math.hypot((p9.x - p0.x) * w, (p9.y - p0.y) * h), 10.0)
    # EMA обновляется ТОЛЬКО по кадрам, где PnP прошёл проверку; fallback
    # использует уже накопленный размер руки и не портит его шумом.
    palm_m = palm_m_ema if palm_m_ema is not None else 0.09
    z = clamp((fx * palm_m) / palm_px, 0.14, 1.80)
    return {"z": z, "z_center": z, "conf": 0.30, "reproj": 99.0, "center_cam": None,
            "palm_m_ema": palm_m}


def estimate_mono_space(norm_lm, world_lm, w: int, h: int, st_state: dict | None = None) -> dict:
    """Метрическая глубина/центр ладони в координатах камеры по одной камере.

    Возвращает dict: z (глубина точки 9), z_center (глубина центра ладони),
    conf 0..1, reproj (px), center_cam (XYZ центра ладони или None).
    """
    ema = st_state.get("palm_m_ema") if st_state is not None else None
    if world_lm is None or len(world_lm) < 21:
        fb = _palm_fallback(norm_lm, world_lm, w, h, ema)
        if st_state is not None:
            st_state["palm_m_ema"] = fb["palm_m_ema"]
        return fb

    obj = _world_array(world_lm)
    img = _image_array(norm_lm, w, h)
    if not (np.all(np.isfinite(obj)) and np.all(np.isfinite(img))):
        fb = _palm_fallback(norm_lm, world_lm, w, h, ema)
        if st_state is not None:
            st_state["palm_m_ema"] = fb["palm_m_ema"]
        return fb

    # Стабилизация масштаба world-landmarks: убираем покадровый дрейф размера
    # скелета, сохраняя индивидуальный размер руки (EMA адаптируется к ней).
    d09 = float(np.linalg.norm(obj[9] - obj[0]))
    d517 = float(np.linalg.norm(obj[17] - obj[5]))
    palm_m = float(np.median([d for d in (d09, d517) if 0.03 < d < 0.20] or [0.09]))
    if st_state is not None:
        ema = st_state.get("palm_m_ema")
        ema = palm_m if ema is None else 0.95 * ema + 0.05 * palm_m
        if 0.04 < ema < 0.18 and palm_m > 1e-4:
            obj = obj * (ema / palm_m)

    K = camera_matrix(w, h)
    rvec = tvec = None
    ok = False

    def _reproj_err(rv, tv):
        try:
            proj, _ = cv2.projectPoints(obj, rv, tv, K, None)
            return float(np.sqrt(np.mean(np.sum((proj.reshape(-1, 2) - img) ** 2, axis=1))))
        except cv2.error:
            return 1e9

    # 1) Непрерывное решение от предыдущего кадра — без flips при вращении.
    prev = st_state.get("pnp_pose") if st_state is not None else None
    if prev is not None:
        try:
            ok_prev, rv_prev, tv_prev = cv2.solvePnP(
                obj, img, K, None,
                rvec=prev[0].copy(), tvec=prev[1].copy(),
                useExtrinsicGuess=True, flags=cv2.SOLVEPNP_ITERATIVE,
            )
        except cv2.error:
            ok_prev = False
        if ok_prev:
            z_try = float((cv2.Rodrigues(rv_prev)[0] @ obj[9] + tv_prev.reshape(3))[2])
            err_prev = _reproj_err(rv_prev, tv_prev)
            if 0.10 < z_try < 2.40 and err_prev < 25.0:
                ok, rvec, tvec = True, rv_prev, tv_prev

    # 2) Глобальное решение, если непрерывность потеряна/невалидна.
    if not ok:
        try:
            ok_g, rv_g, tv_g = cv2.solvePnP(obj, img, K, None, flags=cv2.SOLVEPNP_SQPNP)
        except cv2.error:
            ok_g = False
        if ok_g:
            z_g = float((cv2.Rodrigues(rv_g)[0] @ obj[9] + tv_g.reshape(3))[2])
            if 0.10 < z_g < 2.40:
                ok, rvec, tvec = True, rv_g, tv_g

    if not ok:
        return _palm_fallback(norm_lm, world_lm, w, h)

    if not ok:
        return _palm_fallback(norm_lm, world_lm, w, h)

    try:
        rvec, tvec = cv2.solvePnPRefineLM(obj, img, K, None, rvec, tvec)
    except cv2.error:
        pass

    R = cv2.Rodrigues(rvec)[0]
    t = tvec.reshape(3)
    pts_cam = obj @ R.T + t
    z_p9 = float(pts_cam[9][2])
    palm_obj = obj[list(PALM_IDS)].mean(axis=0)
    palm_cam = R @ palm_obj + t
    z_center = float(palm_cam[2])

    err = _reproj_err(rvec, tvec)
    if not (0.10 < z_p9 < 2.40 and 0.10 < z_center < 2.40) or err > PNP_MAX_REPROJ_PX:
        # PnP выродился (шумные world landmarks) — честный fallback на размер ладони.
        if st_state is not None:
            st_state["pnp_pose"] = None
            st_state["palm_m_ema"] = ema
        return _palm_fallback(norm_lm, world_lm, w, h, ema)

    if st_state is not None:
        st_state["pnp_pose"] = (rvec, tvec)
        st_state["palm_m_ema"] = ema

    conf = clamp(1.0 - err / 22.0, 0.05, 1.0)
    # При сильном foreshortening (ладонь ребром) 2D-ориентиры шумнее.
    palm_normal = np.cross(obj[5] - obj[0], obj[17] - obj[0])
    nrm = float(np.linalg.norm(palm_normal))
    if nrm > 1e-6:
        palm_normal /= nrm
        view_cos = abs(float((R @ palm_normal)[2]))
        conf *= clamp(0.45 + 0.55 * view_cos, 0.35, 1.0)

    return {"z": z_p9, "z_center": z_center, "conf": conf, "reproj": err, "center_cam": palm_cam}


def relative_to_head(nx: float, ny: float, z_hand: float, face_cam, w: int, h: int) -> list:
    """Позиция руки относительно головы с коррекцией параллакса.

    Каждая точка (рука и лицо) переводится в метры на СВОЕЙ глубине,
    а не обе на глубине руки, как было раньше.
    """
    fx = w * FX_REL
    face_cx, face_cy, face_z = face_cam
    hand_x = -((nx - 0.5) * w) * z_hand / fx
    hand_y = -((ny - 0.5) * h) * z_hand / fx
    face_x = -((face_cx - 0.5) * w) * face_z / fx
    face_y = -((face_cy - 0.5) * h) * face_z / fx
    return [hand_x - face_x, hand_y - face_y, z_hand - face_z]


def fuse_hand_depth(z_mono, mono_conf: float, z_stereo, stereo_conf: float):
    """Слияние моно и стерео глубины по уверенностям.

    Возвращает (z, used_stereo). Если есть только один источник — он и берётся.
    """
    if z_stereo is None:
        return z_mono, False
    if z_mono is None:
        return z_stereo, True
    w_m = (0.25 + 0.75 * clamp(mono_conf, 0.0, 1.0)) * 0.55
    w_s = 0.20 + 1.10 * clamp(stereo_conf, 0.0, 1.0)
    return (w_m * z_mono + w_s * z_stereo) / (w_m + w_s), True
