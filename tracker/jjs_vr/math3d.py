"""Математика 3D: кватернионы, векторы, фильтры One Euro и дебаунсер жестов.

Чистая математика без зависимостей от остального трекера — общая база для
нод головы, рук, стерео и линков.
"""

import math

import numpy as np


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def lerp_vec(a, b, alpha: float):
    return [x + alpha * (y - x) for x, y in zip(a, b)]


def is_valid_mat3(m) -> bool:
    return isinstance(m, list) and len(m) == 3 and all(isinstance(r, list) and len(r) == 3 for r in m)


def nlerp_wxyz(q1, q2, alpha: float):
    if sum(a * b for a, b in zip(q1, q2)) < 0.0:
        q2 = [-b for b in q2]
    res = [a + alpha * (b - a) for a, b in zip(q1, q2)]
    n = math.sqrt(sum(v * v for v in res))
    return [v / n for v in res] if n >= 1e-6 else [1.0, 0.0, 0.0, 0.0]


def quat_angle_deg(q1, q2) -> float:
    dot = abs(sum(a * b for a, b in zip(q1, q2)))
    return math.degrees(2.0 * math.acos(clamp(dot, 0.0, 1.0)))


def quat_to_rot_axis_angle(q):
    w, x, y, z = (-q[0], -q[1], -q[2], -q[3]) if q[0] < 0.0 else q
    v = np.array([x, y, z], dtype=np.float64)
    vn = float(np.linalg.norm(v))
    return (np.array([1.0, 0.0, 0.0]), 0.0) if vn < 1e-5 else (v / vn, 2.0 * math.atan2(vn, max(w, 0.0)))


def axis_angle_to_quat_wxyz(axis, angle: float):
    n = float(np.linalg.norm(axis))
    if n < 1e-6 or abs(angle) < 1e-6:
        return [1.0, 0.0, 0.0, 0.0]
    u = np.array(axis, dtype=np.float64) / n
    s = math.sin(angle * 0.5)
    return [math.cos(angle * 0.5), float(u[0] * s), float(u[1] * s), float(u[2] * s)]


def transform_quat_by_basis(q, B: np.ndarray):
    ax, ang = quat_to_rot_axis_angle(q)
    return [1.0, 0.0, 0.0, 0.0] if ang < 1e-6 else axis_angle_to_quat_wxyz(B @ ax, ang)


def rot_matrix_to_quat_wxyz(R: np.ndarray):
    tr = R[0, 0] + R[1, 1] + R[2, 2]
    if tr > 0:
        s = math.sqrt(tr + 1.0) * 2.0
        return [0.25 * s, (R[2, 1] - R[1, 2]) / s, (R[0, 2] - R[2, 0]) / s, (R[1, 0] - R[0, 1]) / s]
    elif R[0, 0] > R[1, 1] and R[0, 0] > R[2, 2]:
        s = math.sqrt(1.0 + R[0, 0] - R[1, 1] - R[2, 2]) * 2.0
        return [(R[2, 1] - R[1, 2]) / s, 0.25 * s, (R[0, 1] + R[1, 0]) / s, (R[0, 2] + R[2, 0]) / s]
    elif R[1, 1] > R[2, 2]:
        s = math.sqrt(1.0 + R[1, 1] - R[0, 0] - R[2, 2]) * 2.0
        return [(R[0, 2] - R[2, 0]) / s, (R[0, 1] + R[1, 0]) / s, 0.25 * s, (R[1, 2] + R[2, 1]) / s]
    s = math.sqrt(1.0 + R[2, 2] - R[0, 0] - R[1, 1]) * 2.0
    return [(R[1, 0] - R[0, 1]) / s, (R[0, 2] + R[2, 0]) / s, (R[1, 2] + R[2, 1]) / s, 0.25 * s]


def quat_to_rot_matrix_wxyz(q):
    w, x, y, z = q
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
    ], dtype=np.float64)


def quat_mul_wxyz(q1, q2):
    w1, x1, y1, z1 = q1
    w2, x2, y2, z2 = q2
    return [
        w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
        w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
        w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
        w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
    ]


def quat_conj_wxyz(q):
    return [q[0], -q[1], -q[2], -q[3]]


def quat_from_yaw_pitch_roll(yaw_deg: float, pitch_deg: float, roll_deg: float = 0.0):
    yr = math.radians(yaw_deg) * 0.5
    pr = math.radians(pitch_deg) * 0.5
    rr = math.radians(roll_deg) * 0.5
    return quat_mul_wxyz(
        quat_mul_wxyz([math.cos(yr), 0.0, math.sin(yr), 0.0], [math.cos(pr), math.sin(pr), 0.0, 0.0]),
        [math.cos(rr), 0.0, 0.0, math.sin(rr)],
    )


def yaw_quat_wxyz(yaw_rad: float):
    return [math.cos(yaw_rad * 0.5), 0.0, math.sin(yaw_rad * 0.5), 0.0]


class LowPassFilter:
    def __init__(self):
        self.s, self.init = 0.0, False

    def filter(self, val: float, alpha: float) -> float:
        self.s = val if not self.init else alpha * val + (1.0 - alpha) * self.s
        self.init = True
        return self.s


class OneEuroFilter:
    def __init__(self, min_cutoff=1.0, beta=0.05, d_cutoff=1.0):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.xf, self.dxf, self.last_t, self.last_x = LowPassFilter(), LowPassFilter(), None, 0.0

    @staticmethod
    def _alpha(dt: float, cutoff: float) -> float:
        return 1.0 / (1.0 + (1.0 / (2.0 * math.pi * cutoff)) / dt)

    def __call__(self, x: float, t: float) -> float:
        if self.last_t is None:
            self.last_t, self.last_x = t, x
            self.xf.filter(x, 1.0)
            self.dxf.filter(0.0, 1.0)
            return x
        dt = max(t - self.last_t, 1e-4)
        edx = self.dxf.filter((x - self.last_x) / dt, self._alpha(dt, self.d_cutoff))
        res = self.xf.filter(x, self._alpha(dt, self.min_cutoff + self.beta * abs(edx)))
        self.last_t, self.last_x = t, res
        return res


class VectorFilter:
    def __init__(self, dim: int, min_cutoff=1.0, beta=0.05):
        self.f = [OneEuroFilter(min_cutoff, beta) for _ in range(dim)]

    def set_params(self, min_cutoff: float, beta: float):
        for fl in self.f:
            fl.min_cutoff, fl.beta = min_cutoff, beta

    def __call__(self, v, t: float):
        return [fl(float(x), t) for fl, x in zip(self.f, v)]


class QuatFilterWXYZ:
    def __init__(self, min_cutoff=1.5, beta=0.1):
        self.f, self.prev = [OneEuroFilter(min_cutoff, beta) for _ in range(4)], None

    def set_params(self, min_cutoff: float, beta: float):
        for fl in self.f:
            fl.min_cutoff, fl.beta = min_cutoff, beta

    def __call__(self, q, t: float):
        q = np.array(q, dtype=np.float64)
        if self.prev is not None and np.dot(q, self.prev) < 0.0:
            q = -q
        fq = np.array([fl(float(x), t) for fl, x in zip(self.f, q)], dtype=np.float64)
        n = np.linalg.norm(fq)
        if n > 1e-6:
            fq /= n
        self.prev = fq
        return fq.tolist()


class GestureDebouncer:
    def __init__(self, on_frames=4, off_frames=3):
        self.on_frames, self.off_frames, self.state, self.cnt = on_frames, off_frames, False, 0

    def update(self, raw_active: bool) -> bool:
        if raw_active == self.state:
            self.cnt = 0
        else:
            self.cnt += 1
            if self.cnt >= (self.on_frames if raw_active else self.off_frames):
                self.state, self.cnt = raw_active, 0
        return self.state