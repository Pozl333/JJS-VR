"""Нода рук: 6DoF кистей, пальцы, жесты и grip/trigger из hand landmarker.

Берёт 21 ориентир кисти + world-landmarks, строит ориентацию ладони,
считает сгибы пальцев, определяет жесты (peace/horns/pinch/fist/point)
и возвращает позицию/кватернион/аналоги относительно головы.
"""

import math

import numpy as np

from .config import MAX_ARM_LENGTH_M, PINCH_ON
from .hand_space import estimate_mono_space, fuse_hand_depth, relative_to_head
from .math3d import (
    clamp,
    nlerp_wxyz,
    quat_angle_deg,
    quat_conj_wxyz,
    quat_mul_wxyz,
    rot_matrix_to_quat_wxyz,
)


def clamp_to_shoulder_sphere(pos, side: str):
    sh = np.array([(-0.18 if side == "Left" else 0.18), -0.16, 0.0], dtype=np.float64)
    p = np.array(pos, dtype=np.float64)
    d = p - sh
    dist = float(np.linalg.norm(d))
    return (sh + d * (MAX_ARM_LENGTH_M / dist)).tolist() if dist > MAX_ARM_LENGTH_M else p.tolist()


def finger_curl_3d(pts: np.ndarray, mcp_i: int, pip_i: int, tip_i: int) -> float:
    v1, v2 = pts[pip_i] - pts[mcp_i], pts[tip_i] - pts[pip_i]
    n1, n2 = float(np.linalg.norm(v1)), float(np.linalg.norm(v2))
    return 0.5 if (n1 < 1e-5 or n2 < 1e-5) else clamp((0.80 - float(np.dot(v1, v2)) / (n1 * n2)) / 0.65, 0.0, 1.0)


def finger_ext_ratio(pts: np.ndarray, mcp_i: int, tip_i: int) -> float:
    d_mcp = float(np.linalg.norm(pts[mcp_i] - pts[0]))
    return 1.0 if d_mcp < 1e-4 else float(np.linalg.norm(pts[tip_i] - pts[0])) / d_mcp


def compute_hand_rot_from_world(world_lm, side: str):
    pts = np.array([[-lm.x, -lm.y, lm.z] for lm in world_lm], dtype=np.float64)
    w0, w5, w9, w17 = pts[0], pts[5], pts[9], pts[17]
    v_fwd = (w9 - w0) / max(np.linalg.norm(w9 - w0), 1e-6)
    v_norm = np.cross((w17 - w5) if side == "Right" else (w5 - w17), v_fwd)
    v_norm /= max(np.linalg.norm(v_norm), 1e-6)
    v_z = -v_fwd
    v_side = np.cross(v_norm, v_z)
    v_side /= max(np.linalg.norm(v_side), 1e-6)
    return pts, np.column_stack([v_side, v_norm, v_z]), float(v_norm[2])
def analyze_unflipped_hand(norm_lm, world_lm, side: str, w: int, h: int, face_cam, debouncers: dict, st_state: dict, z_stereo=None, wlm_B=None, R_conv=None, conf_B: float = 0.0, use_stereo_rot: bool = True):
    face_cx, face_cy, face_z_m = face_cam
    p0, p9 = norm_lm[0], norm_lm[9]
    edge_min = min(min(norm_lm[i].x for i in (0, 5, 9, 17)), 1.0 - max(norm_lm[i].x for i in (0, 5, 9, 17)), min(norm_lm[i].y for i in (0, 5, 9, 17)), 1.0 - max(norm_lm[i].y for i in (0, 5, 9, 17)))
    edge_conf = clamp((edge_min - 0.01) / 0.04, 0.35, 1.0)

    # Метрическая глубина из 6DoF PnP (world landmarks), а не средний размер ладони.
    mono = st_state.get("space_cache") if st_state is not None else None
    if mono is None:
        mono = estimate_mono_space(norm_lm, world_lm, w, h, st_state)
        if st_state is not None:
            st_state["space_cache"] = mono
    z_mono = mono["z"]
    z_hand, used_stereo = fuse_hand_depth(
        z_mono, mono["conf"], z_stereo,
        st_state.get("stereo_conf", 0.0) if st_state is not None else 0.0)
    z_hand = clamp(z_hand, 0.14, 1.80)

    # X/Y/Z относительно головы: рука и лицо на своих глубинах (параллакс-коррекция)
    rel_x, rel_y, rel_z = relative_to_head(p9.x, p9.y, z_hand, (face_cx, face_cy, face_z_m), w, h)

    pts, R_A, vnorm_z = compute_hand_rot_from_world(world_lm, side)
    fc_A = abs(vnorm_z)
    quat_A = rot_matrix_to_quat_wxyz(R_A)
    quat = quat_A

    # Нормализованное слияние поворота со 2-й камеры с выравниванием остаточного сдвига
    if use_stereo_rot and wlm_B is not None and R_conv is not None and conf_B > 0.10:
        _, R_B, fc_B = compute_hand_rot_from_world(wlm_B, side)
        q_B_raw = rot_matrix_to_quat_wxyz(R_conv @ R_B)
        q_bias = st_state["q_bias_AB"]
        q_B_al = quat_mul_wxyz(q_bias, q_B_raw)
        ang_raw = quat_angle_deg(quat_A, q_B_raw)
        ang_al = quat_angle_deg(quat_A, q_B_al)
        if fc_A >= 0.42 and edge_conf >= 0.60 and ang_raw < 45.0:
            delta_b = quat_mul_wxyz(quat_A, quat_conj_wxyz(q_B_raw))
            st_state["q_bias_AB"] = nlerp_wxyz(q_bias, delta_b, 0.10)
            q_B_al = quat_mul_wxyz(st_state["q_bias_AB"], q_B_raw)
            ang_al = quat_angle_deg(quat_A, q_B_al)
        if ang_al < 65.0:
            # Вебка доминирует когда видит плоско; телефон плавно подхватывает при повороте боком
            if fc_A >= 0.45 and edge_conf >= 0.60:
                w_B = 0.15 * abs(fc_B)
            else:
                need = clamp((0.45 - fc_A) / 0.35 + (0.60 - edge_conf), 0.0, 1.0)
                w_B = clamp(0.20 + 0.48 * need, 0.15, 0.68) * clamp(abs(fc_B) * 1.4, 0.3, 1.0)
            quat = nlerp_wxyz(quat_A, q_B_al, w_B)

    palm_len = max(float(np.linalg.norm(pts[9] - pts[0])), 1e-4)
    c_idx, c_mid, c_rng, c_pnk = finger_curl_3d(pts, 5, 6, 8), finger_curl_3d(pts, 9, 10, 12), finger_curl_3d(pts, 13, 14, 16), finger_curl_3d(pts, 17, 18, 20)
    r_idx, r_mid, r_rng, r_pnk = finger_ext_ratio(pts, 5, 8), finger_ext_ratio(pts, 9, 12), finger_ext_ratio(pts, 13, 16), finger_ext_ratio(pts, 17, 20)
    ext = lambda c, r: (r > 1.40) and (c < 0.48)
    crl = lambda c, r: (r < 1.38) or (c > 0.45)
    is_peace = debouncers["peace"].update(ext(c_idx, r_idx) and ext(c_mid, r_mid) and crl(c_rng, r_rng) and crl(c_pnk, r_pnk))
    is_horns = debouncers["horns"].update(ext(c_idx, r_idx) and crl(c_mid, r_mid) and crl(c_rng, r_rng) and ext(c_pnk, r_pnk))

    # Направление ладони по 2D-векторам ладони (не зависит от глубины Z!)
    vx5, vy5 = norm_lm[5].x - p0.x, norm_lm[5].y - p0.y
    vx17, vy17 = norm_lm[17].x - p0.x, norm_lm[17].y - p0.y
    cross_2d = (vx5 * vy17 - vy5 * vx17) / max(math.hypot(vx5, vy5) * math.hypot(vx17, vy17), 1e-5)
    palm_in_score = cross_2d if side == "Right" else -cross_2d
    if palm_in_score > 0.08:
        st_state["palm_in"] = True
    elif palm_in_score < -0.08:
        st_state["palm_in"] = False
    palm_in = st_state["palm_in"]

    if is_peace or is_horns:
        trigger_val = grip_val = 0.0
        prim_click, sec_click = debouncers["prim"].update(False), debouncers["sec"].update(False)
        if is_peace:
            tag = ("2P-IN:FWD" if palm_in else "2P-OUT:UP") if side == "Left" else ("2P-IN:BACK" if palm_in else "2P-OUT:DOWN")
        else:
            tag = ("RUN" if palm_in else "RUN+JMP") if side == "Left" else ("TURN" if palm_in else "BTN B/Y")
    else:
        grip_val = clamp(max(((c_mid + c_rng + c_pnk) / 3.0 - 0.25) / 0.50, (1.58 - (r_mid + r_rng + r_pnk) / 3.0) / 0.45), 0.0, 1.0)
        idx_trig = max(clamp((c_idx - 0.32) / 0.45, 0.0, 1.0), clamp((1.55 - r_idx) / 0.45, 0.0, 1.0))
        trigger_val = max(clamp((0.54 - float(np.linalg.norm(pts[4] - pts[8])) / palm_len) / 0.28, 0.0, 1.0), idx_trig)
        sec_click = debouncers["sec"].update((float(np.linalg.norm(pts[4] - pts[12])) / palm_len < PINCH_ON) and ext(c_idx, r_idx))
        prim_click = debouncers["prim"].update((float(np.linalg.norm(pts[4] - pts[16])) / palm_len < PINCH_ON) and ext(c_idx, r_idx))
        tag = "FIST" if (grip_val > 0.7 and trigger_val > 0.7) else ("POINT" if grip_val > 0.7 else ("PINCH" if trigger_val > 0.7 else ("BTN A/X" if prim_click else ("BTN B/Y" if sec_click else "OPEN"))))

    return {"rel_head_raw": [rel_x, rel_y, rel_z], "raw_quat": quat, "edge_conf": edge_conf, "mono_conf": mono["conf"], "used_stereo": used_stereo, "trigger": trigger_val, "grip": grip_val, "prim": prim_click, "sec": sec_click, "peace": is_peace, "horns": is_horns, "palm_in": palm_in, "tag": tag}

