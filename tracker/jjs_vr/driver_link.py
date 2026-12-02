"""Нода линка: UDP-стрим 90Hz в SteamVR-драйвер + раскладка состояния трекера.

Собирает target-снимок головы/рук из состояния приложения и шлёт бинарные
пакеты в драйвер. Здесь же живёт раскладка SteamVR-координат (head/hand targets).
"""

import math
import socket
import struct
import threading
import time

from .config import DRIVER_HOST, DRIVER_PORT, PLAYER_EYE_HEIGHT
from .math3d import lerp_vec, nlerp_wxyz, quat_mul_wxyz

PACKET_MAGIC = 0x4A4A5356
PACKET_FMT = "<I3f4f" + "B3f4f4f4B" * 2


def make_target() -> dict:
    return {
        "head_pos": [0.0, PLAYER_EYE_HEIGHT, 0.0],
        "head_quat": [0.0, 0.0, 0.0, 1.0],
        "Left": {"active": 0, "pos": [-0.24, 1.37, -0.44], "quat": [1, 0, 0, 0],
                    "in": (0.0, 0.0, 0.0, 0.0, 0, 0, 0, 0)},
        "Right": {"active": 1, "pos": [0.24, 1.37, -0.44], "quat": [1, 0, 0, 0],
                     "in": (0.0, 0.0, 0.0, 0.0, 0, 0, 0, 0)},
    }


def vr_sender_90hz(target: dict, state_lock: threading.Lock, stop_event: threading.Event):
    """Поток-отправитель: сглаживает target и шлёт UDP-пакеты ~90 Гц."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    cur_hp, cur_hq = [0.0, PLAYER_EYE_HEIGHT, 0.0], [0.0, 0.0, 0.0, 1.0]
    cur_h = {
        "Left": {"pos": [-0.24, 1.37, -0.44], "quat": [1.0, 0.0, 0.0, 0.0]},
        "Right": {"pos": [0.24, 1.37, -0.44], "quat": [1.0, 0.0, 0.0, 0.0]},
    }
    while not stop_event.is_set():
        with state_lock:
            thp, thq = target["head_pos"][:], target["head_quat"][:]
            l_a, l_p, l_q, l_i = target["Left"]["active"], target["Left"]["pos"][:], target["Left"]["quat"][:], target["Left"]["in"]
            r_a, r_p, r_q, r_i = target["Right"]["active"], target["Right"]["pos"][:], target["Right"]["quat"][:], target["Right"]["in"]
        cur_hp, cur_hq = lerp_vec(cur_hp, thp, 0.45), nlerp_wxyz(cur_hq, thq, 0.45)
        cur_h["Left"]["pos"] = lerp_vec(cur_h["Left"]["pos"], l_p, 0.55)
        cur_h["Left"]["quat"] = nlerp_wxyz(cur_h["Left"]["quat"], l_q, 0.55)
        cur_h["Right"]["pos"] = lerp_vec(cur_h["Right"]["pos"], r_p, 0.55)
        cur_h["Right"]["quat"] = nlerp_wxyz(cur_h["Right"]["quat"], r_q, 0.55)
        tk = time.perf_counter()
        ka_hp = [cur_hp[0] + 0.0004 * math.sin(tk * 1.7),
                 cur_hp[1] + 0.0004 * math.cos(tk * 2.3), cur_hp[2]]
        ka_hq = quat_mul_wxyz(cur_hq, [1.0, 0.0003 * math.sin(tk * 1.9),
                                        0.0003 * math.cos(tk * 1.3), 0.0])
        kn = math.sqrt(sum(v * v for v in ka_hq))
        ka_hq = [v / kn for v in ka_hq] if kn >= 1e-6 else cur_hq
        sock.sendto(struct.pack(
            PACKET_FMT, PACKET_MAGIC, *ka_hp, *ka_hq,
            l_a, *cur_h["Left"]["pos"], *cur_h["Left"]["quat"], *l_i,
            r_a, *cur_h["Right"]["pos"], *cur_h["Right"]["quat"], *r_i,
        ), (DRIVER_HOST, DRIVER_PORT))
        time.sleep(0.011)
