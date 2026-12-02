"""Нода-оркестратор: главный цикл трекинга головы/рук (QThread).

Собирает воедино ноды: webcam (кадры), head (голова), hands (кисти),
stereo (2-я камера), phone (мост/зрение), driver_link (UDP в SteamVR).
Сама остаётся тонкой: только синхронизация состояния и UI-телеметрия.
"""

import math
import threading
import time
import winsound
from collections import deque

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from .config import (
    FACE_MODEL_URL,
    HAND_CONNECTIONS,
    HAND_HEAD_BASE,
    HAND_LOSS_GRACE_SEC,
    HAND_MODEL_URL,
    PLAYER_EYE_HEIGHT,
)
from .driver_link import make_target, vr_sender_90hz
from .hands import analyze_unflipped_hand, clamp_to_shoulder_sphere
from .head import extract_unflipped_face
from .math3d import (
    GestureDebouncer,
    OneEuroFilter,
    QuatFilterWXYZ,
    VectorFilter,
    axis_angle_to_quat_wxyz,
    clamp,
    lerp_vec,
    nlerp_wxyz,
    quat_conj_wxyz,
    quat_from_yaw_pitch_roll,
    quat_mul_wxyz,
    quat_to_rot_axis_angle,
    quat_to_rot_matrix_wxyz,
    transform_quat_by_basis,
    yaw_quat_wxyz,
)
from .models import ensure_model
from .phone.vision import PhoneVisionWorker
from .stereo import (
    C_FLIP,
    solve_stereo_calibration,
    stereo_pair_cost,
    triangulate_hand,
)
from .webcam import enhance_for_ai, open_best_camera
from .win32 import get_mouse_in_roblox_window, key_down, lower_process_priority


class TrackerWorker(QThread):
    frame_ready = Signal(QImage, dict)
    phone_preview_ready = Signal(QImage, dict)
    stereo_status_ready = Signal(dict)
    state_synced = Signal(dict)
    error_signal = Signal(str)

    def __init__(self, cfg, bridge):
        super().__init__()
        self.cfg, self.bridge, self.running = cfg, bridge, True

    def stop(self):
        self.running = False
        self.wait(3000)

    def run(self):
        try:
            lower_process_priority()
            hand_model, face_model = ensure_model(HAND_MODEL_URL, "hand_landmarker.task"), ensure_model(FACE_MODEL_URL, "face_landmarker.task")
            hand_opts = vision.HandLandmarkerOptions(base_options=mp_python.BaseOptions(model_asset_path=hand_model), running_mode=vision.RunningMode.VIDEO, num_hands=2, min_hand_detection_confidence=0.25, min_hand_presence_confidence=0.22, min_tracking_confidence=0.20)
            face_opts = vision.FaceLandmarkerOptions(base_options=mp_python.BaseOptions(model_asset_path=face_model), running_mode=vision.RunningMode.VIDEO, num_faces=1, min_face_detection_confidence=0.25, min_face_presence_confidence=0.22, min_tracking_confidence=0.22)
            cap = open_best_camera()
            phone_vw = PhoneVisionWorker(self.cfg, self.bridge, hand_model, self.phone_preview_ready.emit); phone_vw.start()
            state_lock, stop_event = threading.Lock(), threading.Event()
            target = make_target()


            sender_th = threading.Thread(
                target=vr_sender_90hz, args=(target, state_lock, stop_event), daemon=True)
            sender_th.start()
            head_pos_f, head_rot_f, head_zero = VectorFilter(3, 1.4, 0.08), QuatFilterWXYZ(1.8, 0.12), None
            last_face_cam, last_head_local_pos, last_head_local_quat = (0.50, 0.42, 0.60), [0.0, PLAYER_EYE_HEIGHT, 0.0], [1.0, 0.0, 0.0, 0.0]
            last_rel_yaw = last_head_seen = virtual_yaw = fly_pitch_bias = 0.0; prev_calib_step = 0
            cam_a_ring, stereo_samples, last_sample_p9, last_phone_used_ts = deque(maxlen=15), [], None, -1.0

            with self.cfg.lock:
                hands = {s: {
                    "pos_f": VectorFilter(3, 1.6, 0.16), "rot_f": QuatFilterWXYZ(1.8, 0.18), "z_st_f": OneEuroFilter(1.8, 0.14),
                    "deb": {"peace": GestureDebouncer(2, 2), "horns": GestureDebouncer(2, 2), "prim": GestureDebouncer(2, 2), "sec": GestureDebouncer(2, 2)},
                    "zero_rel_head": (self.cfg.left_zero_rel if s == "Left" else self.cfg.right_zero_rel)[:],
                    "q0_inv": (self.cfg.left_q0_inv if s == "Left" else self.cfg.right_q0_inv)[:],
                    "q_bias_AB": [1.0, 0.0, 0.0, 0.0], "palm_in": True,
                    "joy_anchor": None, "last_seen": 0.0,
                    "head_rel_pos": [(-HAND_HEAD_BASE[0] if s == "Left" else HAND_HEAD_BASE[0]), HAND_HEAD_BASE[1], HAND_HEAD_BASE[2]],
                    "head_rel_quat": [1.0, 0.0, 0.0, 0.0], "vel": [0.0, 0.0, 0.0],
                    "last_valid_z": HAND_HEAD_BASE[2], "last_valid_quat": [1.0, 0.0, 0.0, 0.0],
                    "stereo_conf": 0.0, "space_cache": None, "pnp_pose": None,
                    "was_lost": True, "reentry_alpha": 1.0,
                    "analog": (0.0, 0.0), "raw_joy": (0.0, 0.0, 0), "btns": (0, 0, 0),
                    "move_x": 0.0, "move_y": 0.0, "sprint": 0, "fly_dir": 0,
                } for s in ("Left", "Right")}

            last_ts, cam_fps, ai_ms, face_ok, nose_norm = 0, 30.0, 0.0, False, None
            hotkey_latch, center_at, last_beep_sec, toast_msg, toast_until, prev_loop_t, frame_idx = {}, None, -1, "", 0.0, time.perf_counter(), 0

            try:
                with vision.HandLandmarker.create_from_options(hand_opts) as hand_det, vision.FaceLandmarker.create_from_options(face_opts) as face_det:
                    while self.running:
                        t_cam0 = time.perf_counter(); ok, raw_frame = cap.read(); t_cam1 = time.perf_counter()
                        if not ok: continue
                        cam_fps = 0.85 * cam_fps + 0.15 * (1.0 / max(t_cam1 - t_cam0, 1e-3)); frame_idx += 1

                        def edge(vk): cur = key_down(vk); was = hotkey_latch.get(vk, False); hotkey_latch[vk] = cur; return cur and not was
                        synced, now = False, time.perf_counter(); now_ms = now * 1000.0
                        with self.cfg.lock:
                            if edge(0x70): self.cfg.mouse_mode = (self.cfg.mouse_mode + 1) % 3; synced = True
                            if edge(0x71): self.cfg.inv_yaw = not self.cfg.inv_yaw; synced = True
                            if edge(0x72): self.cfg.inv_pitch = not self.cfg.inv_pitch; synced = True
                            if edge(0x73): self.cfg.req_cam_dialog = True
                            if edge(0x74): self.cfg.fast_exp = not self.cfg.fast_exp; self.cfg.req_apply_exp = True; synced = True
                            if edge(0x75): self.cfg.flip_180 = not self.cfg.flip_180; synced = True
                            if edge(0x76): self.cfg.head_locked = not self.cfg.head_locked; synced = True
                            if edge(0x77): self.cfg.req_quick_center = True
                            if edge(0x78): self.cfg.head_autoturn = not self.cfg.head_autoturn; synced = True
                            if edge(0x79): self.cfg.paused = not self.cfg.paused; synced = True

                            mouse_mode, flip_180 = self.cfg.mouse_mode, self.cfg.flip_180
                            lbp, lbr, rbp, rbr, irp, irr = self.cfg.left_base_pitch, self.cfg.left_base_roll, self.cfg.right_base_pitch, self.cfg.right_base_roll, self.cfg.inv_right_pitch, self.cfg.inv_right_roll
                            laser_pitch_deg, stick_y_offset, head_locked, inv_yaw, inv_pitch = self.cfg.laser_pitch_deg, self.cfg.stick_y_offset, self.cfg.head_locked, self.cfg.inv_yaw, self.cfg.inv_pitch
                            head_autoturn, turn_method, autoturn_deg, autoturn_speed_deg = self.cfg.head_autoturn, self.cfg.turn_method, self.cfg.autoturn_deg, self.cfg.autoturn_speed_deg
                            smooth_cutoff, paused, hand_scale, mirror_preview, swap_hands = self.cfg.smooth_cutoff, self.cfg.paused, self.cfg.hand_scale, self.cfg.mirror_preview, self.cfg.swap_hands
                            M_game_pos, M_game_rot, M_head_rot = np.array(self.cfg.M_game_pos, dtype=np.float64), np.array(self.cfg.M_game_rot, dtype=np.float64), np.array(self.cfg.M_head_rot, dtype=np.float64)
                            game_calib_step, use_stereo, use_stereo_rot, stereo_calibrated = self.cfg.game_calib_step, self.cfg.use_stereo, self.cfg.use_stereo_rot, self.cfg.stereo_calibrated
                            R_AB, t_AB, phone_f = np.array(self.cfg.stereo_R_AB, dtype=np.float64), np.array(self.cfg.stereo_t_AB, dtype=np.float64), self.cfg.stereo_phone_f
                            stereo_calib_active, stereo_calib_finish = self.cfg.stereo_calib_active, self.cfg.stereo_calib_finish_now
                            self.cfg.stereo_calib_finish_now = False
                            touch_x, touch_y, touch_lmb, touch_rmb = self.cfg.touch_x, self.cfg.touch_y, self.cfg.touch_lmb or (now < self.cfg.touch_click_until), self.cfg.touch_rmb
                            if self.cfg.req_quick_center: self.cfg.req_quick_center, center_at, last_beep_sec = False, now + 2.0, 3
                            cam_dlg_req, self.cfg.req_cam_dialog = self.cfg.req_cam_dialog, False
                            exp_req, self.cfg.req_apply_exp, fast_exp = self.cfg.req_apply_exp, False, self.cfg.fast_exp
                            snapshot = {"mouse_mode": mouse_mode, "flip_180": flip_180, "head_locked": head_locked, "inv_yaw": inv_yaw, "inv_pitch": inv_pitch, "head_autoturn": head_autoturn, "turn_method": turn_method, "fast_exp": fast_exp, "paused": paused}

                        if synced: self.state_synced.emit(snapshot); self.cfg.save()
                        if cam_dlg_req: cap.set(cv2.CAP_PROP_SETTINGS, 1)
                        if exp_req:
                            if fast_exp: cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25); cap.set(cv2.CAP_PROP_EXPOSURE, -5); cap.set(cv2.CAP_PROP_GAIN, 160)
                            else: cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.75)

                        for s_st in hands.values(): s_st["pos_f"].set_params(smooth_cutoff, smooth_cutoff * 0.1); s_st["rot_f"].set_params(smooth_cutoff + 0.2, (smooth_cutoff + 0.2) * 0.1)
                        h, w = raw_frame.shape[:2]; dt_frame = clamp(now - prev_loop_t, 0.004, 0.12); prev_loop_t = now

                        capture_center = False
                        if center_at is not None:
                            rem = center_at - now; sec_left = int(math.ceil(rem))
                            if rem <= 0.0:
                                capture_center, center_at, last_beep_sec = True, None, -1; toast_msg, toast_until = "STANCE SAVED!", now + 1.5
                                threading.Thread(target=winsound.Beep, args=(1150, 180), daemon=True).start()
                            elif sec_left < last_beep_sec and sec_left in (1, 2):
                                last_beep_sec = sec_left; threading.Thread(target=winsound.Beep, args=(660, 75), daemon=True).start()

                        ts_ms = max(int(now_ms), last_ts + 1); last_ts = ts_ms; t_ai0 = time.perf_counter()
                        rgb_raw = cv2.cvtColor(raw_frame, cv2.COLOR_BGR2RGB)
                        ai_face = cv2.resize(rgb_raw, (320, 240), interpolation=cv2.INTER_LINEAR)
                        ai_hand = enhance_for_ai(cv2.resize(rgb_raw, (480, 360), interpolation=cv2.INTER_LINEAR))

                        if (frame_idx % 2 == 1) or capture_center:
                            face_res = face_det.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=ai_face), ts_ms)
                            if face_res.face_landmarks:
                                face_ok, last_head_seen = True, now
                                raw_hp, raw_yaw, raw_pitch, nose, last_face_cam = extract_unflipped_face(face_res.face_landmarks[0], w, h)
                                nose_norm = (nose.x, nose.y)
                                # На старте центр углов = 0° (прямо в камеру), сброс угла только по F8
                                if head_zero is None:
                                    head_zero = (raw_hp[:], 0.0, 0.0)
                                elif capture_center:
                                    head_zero = (raw_hp[:], raw_yaw, raw_pitch)
                                    virtual_yaw = 0.0
                                z_hp, z_yaw, z_pitch = head_zero
                                rel_hp = [clamp(raw_hp[0] - z_hp[0], -0.4, 0.4), clamp(PLAYER_EYE_HEIGHT + (raw_hp[1] - z_hp[1]), 1.1, 2.1), clamp(raw_hp[2] - z_hp[2], -0.4, 0.4)]
                                rel_yaw_1st, rel_pitch_1st = clamp(raw_yaw - z_yaw, -70.0, 70.0), clamp(raw_pitch - z_pitch, -55.0, 55.0)
                                last_rel_yaw, last_head_local_pos, last_head_local_quat = rel_yaw_1st, head_pos_f(rel_hp, now), head_rot_f(quat_from_yaw_pitch_roll(rel_yaw_1st, rel_pitch_1st), now)
                            else:
                                face_ok, nose_norm = False, None

                        hand_res = hand_det.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=ai_hand), ts_ms)
                        ai_ms = 0.85 * ai_ms + 0.15 * ((time.perf_counter() - t_ai0) * 1000.0)
                        disp_rgb = cv2.flip(rgb_raw, 1) if mirror_preview else rgb_raw.copy()

                        def to_disp_px(nx, ny): return (int(clamp((1.0 - nx) if mirror_preview else nx, 0.0, 1.0) * w), int(clamp(ny, 0.0, 1.0) * h))
                        face_px = to_disp_px(last_face_cam[0], last_face_cam[1])
                        if nose_norm and not head_locked: cv2.circle(disp_rgb, to_disp_px(*nose_norm), 6, (56, 189, 248), -1)

                        obs_a_hands, detected_items = [], []
                        if not paused and hand_res.hand_landmarks and hand_res.hand_world_landmarks and hand_res.handedness:
                            for i in range(len(hand_res.hand_landmarks)):
                                nlm, wlm = hand_res.hand_landmarks[i], hand_res.hand_world_landmarks[i]
                                wpts = np.array([[lm.x, lm.y, lm.z] for lm in wlm], dtype=np.float64)
                                obs_a_hands.append({"p9": (nlm[9].x, nlm[9].y), "lm5": [(nlm[k].x, nlm[k].y) for k in (0, 1, 5, 9, 17)],
                                                    "lm_all": [(lm.x, lm.y) for lm in nlm],
                                                    "d09_m": float(np.linalg.norm(wpts[9] - wpts[0])), "d517_m": float(np.linalg.norm(wpts[17] - wpts[5]))})
                                detected_items.append((-(nlm[9].x - last_face_cam[0]), hand_res.handedness[i][0].category_name, nlm, wlm, i))
                        cam_a_ring.append({"ts_ms": now_ms - 18.0, "hands": obs_a_hands})

                        with phone_vw.lock: p_obs = phone_vw.latest_obs
                        with self.bridge.lock:
                            ws_alive = self.bridge.connected and ((now - self.bridge.last_rx_time) < 1.5)
                            ws_fps, http_hits, bridge_err = (self.bridge.rx_fps if ws_alive else 0.0), self.bridge.http_hits, self.bridge.last_err
                        phone_alive = phone_vw.usb_alive or ws_alive
                        phone_fps = phone_vw.usb_fps if phone_vw.usb_alive else ws_fps

                        if not stereo_calib_active:
                            stereo_samples.clear(); last_sample_p9 = None
                        elif p_obs is not None and (now - p_obs["rx_time"]) < 0.25:
                            if p_obs["ts_ms"] != last_phone_used_ts and len(p_obs["hands"]) == 1 and len(cam_a_ring) >= 2:
                                last_phone_used_ts = p_obs["ts_ms"]
                                best_a = min(cam_a_ring, key=lambda it: abs(it["ts_ms"] - p_obs["ts_ms"]))
                                if abs(best_a["ts_ms"] - p_obs["ts_ms"]) <= 40.0 and len(best_a["hands"]) == 1:
                                    ha, hb = best_a["hands"][0], p_obs["hands"][0]
                                    dist_m = math.hypot(ha["p9"][0] - last_sample_p9[0], ha["p9"][1] - last_sample_p9[1]) if last_sample_p9 else 0.05
                                    if 0.020 < dist_m < 0.14:
                                        last_sample_p9 = ha["p9"]
                                        stereo_samples.append({"lmA_5": ha["lm5"], "lmB_5": hb["lm5"], "d09_m": ha["d09_m"], "d517_m": ha["d517_m"]})
                                        if len(stereo_samples) % 10 == 0: threading.Thread(target=winsound.Beep, args=(760, 45), daemon=True).start()
                            if len(stereo_samples) >= 65 or stereo_calib_finish:
                                ok_st, r_ab, t_ab, f_b, st_info = solve_stereo_calibration(stereo_samples, w, h, p_obs["w"], p_obs["h"])
                                with self.cfg.lock:
                                    self.cfg.stereo_calib_active, self.cfg.stereo_info = False, st_info
                                    if ok_st: self.cfg.stereo_calibrated = self.cfg.use_stereo = True; self.cfg.stereo_R_AB, self.cfg.stereo_t_AB, self.cfg.stereo_phone_f = r_ab.tolist(), t_ab.tolist(), f_b
                                if ok_st:
                                    for st_h in hands.values(): st_h["q_bias_AB"] = [1.0, 0.0, 0.0, 0.0]
                                    self.cfg.save(); threading.Thread(target=winsound.Beep, args=(1250, 220), daemon=True).start(); toast_msg, toast_until = "2-CAM CALIB OK!", now + 2.0
                                else: threading.Thread(target=winsound.Beep, args=(380, 220), daemon=True).start()
                                stereo_samples.clear(); self.stereo_status_ready.emit({"calib_done": True, "ok": ok_st, "info": st_info, "samples": 0})

                        stereo_active = bool(use_stereo and stereo_calibrated and phone_alive and p_obs is not None and (now - p_obs["rx_time"]) < 0.25)
                        matched_stereo = {}
                        R_conv = (C_FLIP @ R_AB.T @ C_FLIP) if stereo_active else None
                        if stereo_active and obs_a_hands and p_obs["hands"]:
                            pw_b, ph_b = p_obs["w"], p_obs["h"]
                            best_a_sync = min(cam_a_ring, key=lambda it: abs(it["ts_ms"] - p_obs["ts_ms"]))
                            a_ref = best_a_sync["hands"] if (len(best_a_sync["hands"]) == len(obs_a_hands) and abs(best_a_sync["ts_ms"] - p_obs["ts_ms"]) <= 70.0) else obs_a_hands
                            pairs = []
                            for ia, ha in enumerate(a_ref):
                                for ib, hb in enumerate(p_obs["hands"]):
                                    cost = stereo_pair_cost(ha, hb, w, h, pw_b, ph_b, R_AB, t_AB, phone_f)
                                    if cost is not None:
                                        pairs.append((cost, ia, ib))
                            pairs.sort(key=lambda x: x[0]); used_a, used_b = set(), set()
                            for _, ia, ib in pairs:
                                if ia in used_a or ib in used_b: continue
                                used_a.add(ia); used_b.add(ib)
                                ha, hb = a_ref[ia], p_obs["hands"][ib]
                                tri = triangulate_hand(ha, hb, w, h, pw_b, ph_b, R_AB, t_AB, phone_f)
                                if tri is None:
                                    continue
                                matched_stereo[ia] = {
                                    "z": clamp(tri["z"], 0.14, 1.80),
                                    "conf": tri["conf"],
                                    "wlm": hb["wlm"],
                                    "wlm_conf": hb["conf"],
                                }

                        assigned = []
                        if len(detected_items) == 2:
                            detected_items.sort(key=lambda item: item[0])
                            assigned.append((("Right" if swap_hands else "Left"), detected_items[0][2], detected_items[0][3], detected_items[0][4]))
                            assigned.append((("Left" if swap_hands else "Right"), detected_items[1][2], detected_items[1][3], detected_items[1][4]))
                        elif len(detected_items) == 1:
                            _, mp_side, nlm, wlm, ia = detected_items[0]
                            assigned.append(((("Right" if mp_side == "Left" else "Left") if swap_hands else mp_side), nlm, wlm, ia))

                        seen, stereo_used_cnt = set(), 0
                        for side, nlm, wlm, ia in assigned:
                            st = hands[side]
                            st["move_x"] = st["move_y"] = 0.0; st["sprint"] = st["fly_dir"] = 0
                            st["space_cache"] = None  # свежий PnP-расчёт для этого кадра
                            match = matched_stereo.get(ia)
                            if match is not None:
                                stereo_used_cnt += 1
                                z_st, st["stereo_conf"] = match["z"], match["conf"]
                                wlm_B, conf_B = match["wlm"], match["wlm_conf"]
                                z_final = st["z_st_f"](z_st, now)
                            else:
                                st["stereo_conf"] = 0.0
                                z_final = None
                                wlm_B, conf_B = None, 0.0

                            res = analyze_unflipped_hand(nlm, wlm, side, w, h, last_face_cam, st["deb"], st, z_final, wlm_B, R_conv, conf_B, use_stereo_rot)
                            if capture_center: st["zero_rel_head"], st["q0_inv"] = res["rel_head_raw"][:], quat_conj_wxyz(res["raw_quat"])
                            q_rel_hand = quat_mul_wxyz(res["raw_quat"], st["q0_inv"])
                            raw_rel = clamp_to_shoulder_sphere([(-1.0 if side == "Left" else 1.0) * HAND_HEAD_BASE[0] + (res["rel_head_raw"][0] - st["zero_rel_head"][0]) * hand_scale, HAND_HEAD_BASE[1] + (res["rel_head_raw"][1] - st["zero_rel_head"][1]) * hand_scale, HAND_HEAD_BASE[2] + (res["rel_head_raw"][2] - st["zero_rel_head"][2]) * hand_scale], side)
                            seen.add(side); st["last_seen"] = now; ec = res["edge_conf"]
                            if ec >= 0.45: st["last_valid_z"], st["last_valid_quat"] = raw_rel[2], q_rel_hand[:]
                            else: raw_rel[2] = lerp_vec([st["last_valid_z"]], [raw_rel[2]], ec)[0]
                            target_quat = nlerp_wxyz(st["last_valid_quat"], q_rel_hand, ec)
                            st["reentry_alpha"] = 0.50 if st["was_lost"] else min(1.0, st["reentry_alpha"] + 0.25); st["was_lost"] = False
                            prev_pos = st["head_rel_pos"][:]; new_pos = st["pos_f"](lerp_vec(st["head_rel_pos"], raw_rel, st["reentry_alpha"]), now)
                            st["vel"] = lerp_vec(st["vel"], [clamp((n - o) / dt_frame, -2.5, 2.5) for n, o in zip(new_pos, prev_pos)], 0.35)
                            st["head_rel_pos"], st["head_rel_quat"] = new_pos, st["rot_f"](target_quat, now)
                            prev_t, prev_g = st["analog"]; trig, grip = clamp(prev_t + 0.72 * (res["trigger"] - prev_t), 0.0, 1.0), clamp(prev_g + 0.72 * (res["grip"] - prev_g), 0.0, 1.0)

                            # === МУЛЬТИ-ЖЕСТЫ (2 пальца и рожки: ладонь ВНУТРЬ / ВНЕШНЕ) ===
                            b_prim = 1 if res["prim"] else 0
                            b_sec = 1 if res["sec"] else 0
                            r_turn = 0.0
                            if res["peace"] or res["horns"]:
                                if st["joy_anchor"] is None: st["joy_anchor"] = res["rel_head_raw"][:]
                                jx = clamp((res["rel_head_raw"][0] - st["joy_anchor"][0]) / 0.10, -1.0, 1.0)
                                palm_in = res["palm_in"]
                                if res["peace"]:
                                    if side == "Left":
                                        if palm_in:
                                            st["move_x"], st["move_y"] = jx, 1.0     # Левая 2п внутрь = Вперёд (+стрейф)
                                        else:
                                            b_prim = 1; st["fly_dir"] = 1             # Левая 2п внешне = Вверх / Прыжок
                                    else:
                                        if palm_in:
                                            st["move_y"], r_turn = -1.0, jx           # Правая 2п внутрь = Назад (+поворот)
                                        else:
                                            b_sec = 1; st["fly_dir"] = -1             # Правая 2п внешне = Вниз / Кнопка B
                                else:  # horns
                                    if side == "Left":
                                        st["move_x"], st["move_y"], st["sprint"] = jx, 1.0, 1
                                        if not palm_in: b_prim = 1                    # Левая рожки внешне = Спринт + Прыжок
                                    else:
                                        if palm_in: r_turn = jx                       # Правая рожки внутрь = Поворот L/R
                                        else: b_sec = 1                               # Правая рожки внешне = Кнопка B/Y
                            else:
                                st["joy_anchor"] = None

                            st["raw_joy"] = (r_turn, 0.0, 0)
                            st["btns"] = (b_prim, b_sec, 0)
                            st["analog"] = (trig, grip)
                            col = (52, 211, 153) if side == "Right" else (251, 191, 36); pxs = [to_disp_px(lm.x, lm.y) for lm in nlm]
                            cv2.line(disp_rgb, face_px, pxs[9], (120, 140, 180), 1)
                            for a, b in HAND_CONNECTIONS: cv2.line(disp_rgb, pxs[a], pxs[b], col, 2)
                            for px, py in pxs: cv2.circle(disp_rgb, (px, py), 3, (255, 255, 255), -1)
                            cv2.putText(disp_rgb, f"{side[0]}:{res['tag']}{' [3D]' if ia in matched_stereo else ''}", (clamp(pxs[0][0] - 25, 6, w - 135), clamp(pxs[0][1] + 22, 18, h - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.44, col, 2)

                        with self.bridge.lock: self.bridge.status_payload = {"hands": len(seen), "stereo": stereo_active}
                        if capture_center:
                            with self.cfg.lock: self.cfg.left_zero_rel, self.cfg.right_zero_rel, self.cfg.left_q0_inv, self.cfg.right_q0_inv = hands["Left"]["zero_rel_head"][:], hands["Right"]["zero_rel_head"][:], hands["Left"]["q0_inv"][:], hands["Right"]["q0_inv"][:]
                            self.cfg.save()

                        for side, st in hands.items():
                            if side not in seen and not paused:
                                dt_lost = now - st["last_seen"]
                                st["move_x"] = st["move_y"] = 0.0; st["sprint"] = st["fly_dir"] = 0
                                if st["last_seen"] > 0.0 and dt_lost <= HAND_LOSS_GRACE_SEC:
                                    if dt_lost > 0.18:
                                        st["was_lost"], st["joy_anchor"] = True, None
                                        st["pnp_pose"] = None
                                    if dt_lost <= 0.25:
                                        st["vel"] = [v * math.exp(-8.0 * dt_frame) for v in st["vel"]]; pred = [p + v * dt_frame for p, v in zip(st["head_rel_pos"], st["vel"])]
                                    else:
                                        st["vel"] = [0.0, 0.0, 0.0]; pred = lerp_vec(st["head_rel_pos"], [(-0.24 if side == "Left" else 0.24), -0.40, -0.32], clamp(4.0 * dt_frame, 0.0, 0.25))
                                    st["head_rel_pos"] = clamp_to_shoulder_sphere(pred, side)
                                    if dt_lost > 0.20: st["analog"], st["raw_joy"], st["btns"] = (st["analog"][0] * 0.7, st["analog"][1] * 0.7), (0.0, 0.0, 0), (0, 0, 0)

                        kb_lx, kb_ly = (1.0 if key_down(0x44) else 0.0) - (1.0 if key_down(0x41) else 0.0), (1.0 if key_down(0x57) else 0.0) - (1.0 if key_down(0x53) else 0.0)
                        kb_sprint, kb_jump = (1 if key_down(0x10) else 0), (1 if key_down(0x20) else 0)
                        kb_turn = (1.0 if (key_down(0x45) or key_down(0x27)) else 0.0) - (1.0 if (key_down(0x51) or key_down(0x25)) else 0.0)
                        kb_fly_y = (1.0 if (key_down(0x26) or key_down(0x52)) else 0.0) - (1.0 if (key_down(0x28) or key_down(0x46)) else 0.0)

                        g_lx = clamp(hands["Left"]["move_x"] + hands["Right"]["move_x"], -1.0, 1.0)
                        g_ly = clamp(hands["Left"]["move_y"] + hands["Right"]["move_y"], -1.0, 1.0)
                        g_sprint = max(hands["Left"]["sprint"], hands["Right"]["sprint"])
                        g_fly = hands["Left"]["fly_dir"] if hands["Left"]["fly_dir"] != 0 else hands["Right"]["fly_dir"]
                        fly_dir = kb_fly_y if kb_fly_y != 0.0 else float(g_fly)
                        fly_pitch_bias += ((38.0 if fly_dir > 0 else (-42.0 if fly_dir < 0 else 0.0)) - fly_pitch_bias) * clamp(10.0 * dt_frame, 0.0, 1.0)
                        using_move = (kb_lx != 0.0 or kb_ly != 0.0 or kb_sprint != 0 or kb_fly_y != 0.0 or g_lx != 0.0 or g_ly != 0.0 or g_sprint != 0)

                        head_turn_val = 0.0
                        if head_autoturn and not head_locked and game_calib_step == 0 and (now - last_head_seen) < 1.2 and abs(last_rel_yaw) > autoturn_deg:
                            strength = 0.35 + 0.65 * clamp((abs(last_rel_yaw) - autoturn_deg) / 22.0, 0.0, 1.0)
                            head_turn_val = -strength if last_rel_yaw > 0 else strength
                        r_joy_x = hands["Right"]["raw_joy"][0] if (not paused and (now - hands["Right"]["last_seen"]) <= HAND_LOSS_GRACE_SEC) else 0.0
                        total_turn, stick_turn_out = clamp(r_joy_x + kb_turn + head_turn_val, -1.0, 1.0), 0.0
                        if game_calib_step == 0:
                            if turn_method == 0: virtual_yaw -= total_turn * math.radians(autoturn_speed_deg) * dt_frame
                            else: stick_turn_out = total_turn

                        if mouse_mode == 1: dx_cur, dy_cur, m_lmb, m_rmb, m_mmb = touch_x, touch_y, (1.0 if touch_lmb else 0.0), (1.0 if touch_rmb else 0.0), 0
                        elif mouse_mode == 2: dx_cur, dy_cur = get_mouse_in_roblox_window(); m_lmb, m_rmb, m_mmb = (1.0 if key_down(0x01) else 0.0), (1.0 if key_down(0x02) else 0.0), (1 if key_down(0x04) else 0)
                        else: dx_cur = dy_cur = m_lmb = m_rmb = 0.0; m_mmb = 0

                        base_head_pos = [0.0, PLAYER_EYE_HEIGHT, 0.0] if head_locked else last_head_local_pos
                        base_head_quat = [1.0, 0.0, 0.0, 0.0] if head_locked else last_head_local_quat
                        if abs(fly_pitch_bias) > 0.2 and game_calib_step == 0: base_head_quat = quat_mul_wxyz(base_head_quat, quat_from_yaw_pitch_roll(0.0, fly_pitch_bias))
                        if game_calib_step != 0:
                            if prev_calib_step == 0: virtual_yaw = 0.0
                            q_world_1st = base_head_quat
                        else: q_world_1st = quat_mul_wxyz(yaw_quat_wxyz(virtual_yaw), base_head_quat)
                        prev_calib_step = game_calib_step
                        q_head_steam = transform_quat_by_basis(q_world_1st, M_head_rot @ np.diag([-1.0 if inv_pitch else 1.0, -1.0 if inv_yaw else 1.0, 1.0]))
                        out_head_quat = quat_mul_wxyz(q_head_steam, [0.0, 0.0, 0.0, 1.0]) if flip_180 else q_head_steam

                        if game_calib_step != 0:
                            phase = (now * 0.55) % 1.0
                            ramp = 0.0 if phase < 0.15 else (((phase - 0.15) / 0.50) if phase < 0.65 else (1.0 if phase < 0.88 else 0.0))
                            if game_calib_step in (7, 8):
                                t_hq = axis_angle_to_quat_wxyz([0.0, 1.0, 0.0] if game_calib_step == 7 else [1.0, 0.0, 0.0], math.radians((38.0 if game_calib_step == 7 else 30.0) * ramp))
                                out_hq = quat_mul_wxyz(t_hq, [0.0, 0.0, 0.0, 1.0]) if flip_180 else t_hq
                                with state_lock:
                                    target["head_pos"], target["head_quat"] = base_head_pos[:], out_hq[:]
                                    for s_nm, sx in (("Left", -0.20), ("Right", 0.20)):
                                        bp = M_game_pos @ np.array([sx, -0.24, -0.46], dtype=np.float64)
                                        target[s_nm]["active"], target[s_nm]["pos"], target[s_nm]["quat"], target[s_nm]["in"] = 1, [base_head_pos[0] + float(bp[0]), base_head_pos[1] + float(bp[1]), base_head_pos[2] + float(bp[2])], [1.0, 0.0, 0.0, 0.0], (0.0, 0.0, 0.0, 0.0, 0, 0, 0, 0)
                            else:
                                test_dp, test_q = [0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]
                                if game_calib_step in (1, 2, 3): test_dp[game_calib_step - 1] = ramp * 0.34
                                elif game_calib_step in (4, 5, 6): ax = [0.0, 0.0, 0.0]; ax[game_calib_step - 4] = 1.0; test_q = axis_angle_to_quat_wxyz(ax, math.radians(60.0 * ramp))
                                with state_lock:
                                    target["head_pos"], target["head_quat"] = base_head_pos[:], out_head_quat[:]
                                    for s_nm, sx in (("Left", -0.20), ("Right", 0.20)):
                                        if game_calib_step in (4, 5, 6):
                                            bp = M_game_pos @ np.array([sx, -0.24, -0.46], dtype=np.float64)
                                            pos_out = [base_head_pos[0] + float(bp[0]), base_head_pos[1] + float(bp[1]), base_head_pos[2] + float(bp[2])]
                                        else: pos_out = [base_head_pos[0] + sx + test_dp[0], base_head_pos[1] - 0.24 + test_dp[1], base_head_pos[2] - 0.46 + test_dp[2]]
                                        target[s_nm]["active"], target[s_nm]["pos"], target[s_nm]["quat"], target[s_nm]["in"] = 1, pos_out, test_q[:], (0.0, 0.0, 0.0, 0.0, 0, 0, 0, 0)
                        else:
                            R_world_1st, head_origin = quat_to_rot_matrix_wxyz(q_world_1st), np.array(base_head_pos, dtype=np.float64)
                            aim_q_desired = quat_from_yaw_pitch_roll(clamp(-dx_cur * 75.0, -82.0, 82.0), clamp(dy_cur * 65.0 + laser_pitch_deg, -85.0, 85.0), 0.0)
                            with state_lock:
                                target["head_pos"], target["head_quat"] = base_head_pos[:], out_head_quat[:]
                                for side in ("Left", "Right"):
                                    st = hands[side]; active = (not paused) and ((side in seen) or ((now - st["last_seen"]) <= HAND_LOSS_GRACE_SEC))
                                    trig, grip = st["analog"] if active else (0.0, 0.0); b_prim, b_sec, b_sys = st["btns"] if active else (0, 0, 0)
                                    out_pos = (head_origin + (M_game_pos @ (R_world_1st @ np.array(st["head_rel_pos"], dtype=np.float64)))).tolist()
                                    q_hl = st["head_rel_quat"]
                                    if side == "Right" and (irp or irr):
                                        ax_h, ang_h = quat_to_rot_axis_angle(q_hl)
                                        if irp: ax_h[0] = -ax_h[0]
                                        if irr: ax_h[2] = -ax_h[2]
                                        q_hl = axis_angle_to_quat_wxyz(ax_h, ang_h)
                                    out_quat = transform_quat_by_basis(quat_mul_wxyz(q_world_1st, quat_mul_wxyz(q_hl, quat_from_yaw_pitch_roll(0.0, lbp if side == "Left" else rbp, lbr if side == "Left" else rbr))), M_game_rot)
                                    if side == "Left":
                                        if using_move and not paused: active = True
                                        jx = clamp(g_lx + kb_lx, -1.0, 1.0)
                                        jy = clamp(g_ly + kb_ly + (1.0 if kb_fly_y != 0.0 else 0.0), -1.0, 1.0)
                                        jc = max(g_sprint, kb_sprint)
                                    else:
                                        if (stick_turn_out != 0.0 or kb_fly_y != 0.0 or g_fly != 0) and not paused: active = True
                                        jx = stick_turn_out
                                        jy = clamp(kb_fly_y + (float(g_fly) if g_fly != 0 else 0.0), -1.0, 1.0)
                                        b_prim = max(b_prim, kb_jump, 1 if hands["Left"]["fly_dir"] > 0 else 0)
                                        jc = 0
                                        if mouse_mode in (1, 2) and not paused:
                                            active = True
                                            out_pos = (head_origin + (M_game_pos @ (R_world_1st @ np.array([0.14, stick_y_offset, -0.38], dtype=np.float64)))).tolist()
                                            out_quat = transform_quat_by_basis(quat_mul_wxyz(q_world_1st, aim_q_desired), M_game_rot)
                                            trig, grip, b_sec = max(trig, m_lmb), max(grip, m_rmb), max(b_sec, m_mmb)
                                    target[side]["active"], target[side]["pos"], target[side]["quat"], target[side]["in"] = (1 if active else 0), out_pos, out_quat, (trig, grip, jx, jy, jc, b_prim, b_sec, b_sys)

                        if not seen and not paused and game_calib_step == 0 and not stereo_calib_active:
                            cv2.putText(disp_rgb, "NO HANDS DETECTED", (w // 2 - 115, h - 22), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (251, 113, 133), 2)
                        if stereo_calib_active: cv2.putText(disp_rgb, f"2-CAM CALIB: WAVE 1 HAND [{len(stereo_samples)}/65]", (32, h // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (56, 189, 248), 2)
                        elif game_calib_step != 0: cv2.putText(disp_rgb, f"GAME CALIB STEP {game_calib_step}/8", (54, h // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (56, 189, 248), 3)
                        elif center_at is not None: cv2.putText(disp_rgb, f"HOLD STANCE [{max(1, int(math.ceil(center_at - now)))}]", (90, h // 2), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (56, 189, 248), 3)
                        elif now < toast_until: cv2.putText(disp_rgb, toast_msg, (100, h // 2), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (52, 211, 153), 3)

                        if frame_idx % 2 == 0 or center_at is not None:
                            disp = cv2.resize(disp_rgb, (384, 210), interpolation=cv2.INTER_NEAREST)
                            self.frame_ready.emit(QImage(disp.data, 384, 210, 384 * 3, QImage.Format.Format_RGB888).copy(), {"cam_fps": cam_fps, "ai_ms": ai_ms, "face_ok": face_ok, "yaw": last_rel_yaw, "turn": head_turn_val, "mouse_mode": mouse_mode, "tx": touch_x, "ty": touch_y, "stereo_active": stereo_active, "stereo_used": stereo_used_cnt, "l_trig": target["Left"]["in"][0], "l_grip": target["Left"]["in"][1], "r_trig": target["Right"]["in"][0], "r_grip": target["Right"]["in"][1]})
                            self.stereo_status_ready.emit({"calib_done": False, "phone_alive": phone_alive, "phone_fps": phone_fps, "calib_active": stereo_calib_active, "samples": len(stereo_samples), "http_hits": http_hits, "err": bridge_err})
                        time.sleep(0.001)
            finally:
                phone_vw.stop_event.set(); phone_vw.join(timeout=1.5); stop_event.set(); sender_th.join(timeout=1.0); cap.release()
        except Exception as e:
            self.error_signal.emit(str(e))
