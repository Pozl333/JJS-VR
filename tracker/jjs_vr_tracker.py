import base64
import ctypes
import hashlib
import json
import math
import random
import re
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import winsound
import zipfile
from collections import deque
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, QRectF, Qt, QThread, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QGridLayout, QHBoxLayout, QLabel, QSlider, QStackedWidget, QVBoxLayout, QWidget

CAMERA_INDEX = 0
CAM_WIDTH, CAM_HEIGHT, CAM_FPS = 640, 480, 30
DRIVER_HOST, DRIVER_PORT = "127.0.0.1", 5555
PHONE_HTTPS_PORT, PHONE_HTTP_PORT = 8443, 8080
PLAYER_EYE_HEIGHT = 1.65
HAND_HEAD_BASE = [0.24, -0.28, -0.44]
MAX_ARM_LENGTH_M = 0.72
PINCH_ON = 0.34
HAND_LOSS_GRACE_SEC = 1.00

BASE_TRACKER_DIR = Path(r"C:\JJS_VR\tracker")
MODELS_DIR = BASE_TRACKER_DIR / "models"
SSL_DIR = BASE_TRACKER_DIR / "ssl"
ADB_DIR = BASE_TRACKER_DIR / "adb"
SETTINGS_FILE = BASE_TRACKER_DIR / "settings.json"
HAND_MODEL_URL = "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task"
FACE_MODEL_URL = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/latest/face_landmarker.task"
ADB_ZIP_URL = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"

PACKET_MAGIC = 0x4A4A5356
PACKET_FMT = "<I3f4f" + "B3f4f4f4B" * 2
HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8),
    (0, 9), (9, 10), (10, 11), (11, 12), (0, 13), (13, 14), (14, 15), (15, 16),
    (0, 17), (17, 18), (18, 19), (19, 20), (5, 9), (9, 13), (13, 17),
]
I3 = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
C_FLIP = np.diag([-1.0, -1.0, 1.0])
user32 = ctypes.windll.user32


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class MARGINS(ctypes.Structure):
    _fields_ = [("cxLeftWidth", ctypes.c_int), ("cxRightWidth", ctypes.c_int), ("cyTopHeight", ctypes.c_int), ("cyBottomHeight", ctypes.c_int)]


class ACCENT_POLICY(ctypes.Structure):
    _fields_ = [("AccentState", ctypes.c_int), ("AccentFlags", ctypes.c_int), ("GradientColor", ctypes.c_uint32), ("AnimationId", ctypes.c_int)]


class WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
    _fields_ = [("Attribute", ctypes.c_int), ("Data", ctypes.POINTER(ACCENT_POLICY)), ("SizeOfData", ctypes.c_size_t)]


def enable_native_acrylic_glass(hwnd: int):
    try:
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1)), 4)
        dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(ctypes.c_int(2)), 4)
        dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(MARGINS(-1, -1, -1, -1)))
        ac = ACCENT_POLICY(4, 2, 0xAA221812, 0)
        data = WINDOWCOMPOSITIONATTRIBDATA(19, ctypes.pointer(ac), ctypes.sizeof(ac))
        user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data))
    except Exception:
        pass


def make_font(pt: float, weight=QFont.Weight.Normal) -> QFont:
    f = QFont("Segoe UI")
    f.setPointSizeF(pt)
    f.setWeight(weight)
    return f


def is_valid_mat3(m) -> bool:
    return isinstance(m, list) and len(m) == 3 and all(isinstance(r, list) and len(r) == 3 for r in m)


def get_all_local_ips() -> list[str]:
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except Exception:
        pass
    try:
        out = subprocess.check_output(["ipconfig"], creationflags=0x08000000, timeout=2).decode("ascii", errors="ignore")
        for m in re.findall(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b", out):
            if m.startswith(("192.168.", "10.", "172.")):
                try:
                    t = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    t.bind((m, 0))
                    t.close()
                    ips.add(m)
                except OSError:
                    pass
    except Exception:
        pass
    clean = [ip for ip in ips if not ip.startswith(("127.", "169.254."))]

    def rank(ip: str):
        p = [int(x) for x in ip.split(".")]
        if ip.startswith("192.168.") and not ip.startswith("192.168.56."):
            return (0, ip)
        if p[0] == 172 and 16 <= p[1] <= 31:
            return (1, ip)
        if p[0] == 10:
            return (2, ip)
        return (3, ip)

    clean.sort(key=rank)
    return clean or ["127.0.0.1"]


def open_windows_firewall(ports: tuple[int, ...]) -> bool:
    p_str = ",".join(str(p) for p in ports)
    args = (
        f'/c netsh advfirewall firewall delete rule name="JJS_VR_PhoneCam" >nul 2>&1 & '
        f'netsh advfirewall firewall add rule name="JJS_VR_PhoneCam" dir=in action=allow protocol=TCP localport={p_str} profile=any & '
        f'netsh advfirewall firewall delete rule name="JJS_VR_Python" >nul 2>&1 & '
        f'netsh advfirewall firewall add rule name="JJS_VR_Python" dir=in action=allow program="{sys.executable}" profile=any'
    )
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", args, None, 0)
    return rc > 32


def find_or_install_adb() -> Path:
    candidates = [
        ADB_DIR / "adb.exe",
        Path(r"C:\platform-tools\adb.exe"),
        Path.home() / "AppData/Local/Android/Sdk/platform-tools/adb.exe",
    ]
    w = shutil.which("adb")
    if w:
        candidates.insert(1, Path(w))
    for p in candidates:
        if p.exists():
            return p
    ADB_DIR.mkdir(parents=True, exist_ok=True)
    z_path = ADB_DIR / "pt.zip"
    urllib.request.urlretrieve(ADB_ZIP_URL, z_path)
    try:
        with zipfile.ZipFile(z_path, "r") as zf:
            for member in zf.namelist():
                name = Path(member).name
                if member.startswith("platform-tools/") and name in ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll", "libwinpthread-1.dll"):
                    (ADB_DIR / name).write_bytes(zf.read(member))
    finally:
        if z_path.exists():
            z_path.unlink()
    return ADB_DIR / "adb.exe"


# ==========================================
# TLS СЕРТИФИКАТ
# ==========================================
def _der_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    lb = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(lb)]) + lb


def _der_tlv(tag: int, val: bytes) -> bytes:
    return bytes([tag]) + _der_len(len(val)) + val


def _der_int(n: int) -> bytes:
    b = n.to_bytes(max(1, (n.bit_length() + 7) // 8), "big")
    return _der_tlv(0x02, (b"\x00" + b) if (b[0] & 0x80) else b)


def _der_seq(*items: bytes) -> bytes:
    return _der_tlv(0x30, b"".join(items))


def _der_bitstr(b: bytes, unused: int = 0) -> bytes:
    return _der_tlv(0x03, bytes([unused]) + b)


def _gen_prime(bits: int) -> int:
    rng = random.SystemRandom()
    small = [3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67, 71, 73, 79, 83, 89, 97, 101, 103, 107, 109, 113, 127]
    while True:
        n = rng.getrandbits(bits) | (1 << (bits - 1)) | 1
        if any(n % p == 0 for p in small):
            continue
        d, s = n - 1, 0
        while (d & 1) == 0:
            d >>= 1
            s += 1
        ok = True
        for _ in range(16):
            x = pow(rng.randrange(2, n - 1), d, n)
            if x == 1 or x == n - 1:
                continue
            for _ in range(s - 1):
                x = (x * x) % n
                if x == n - 1:
                    break
            else:
                ok = False
                break
        if ok:
            return n


def ensure_self_signed_tls(ips: list[str]) -> tuple[str, str]:
    SSL_DIR.mkdir(parents=True, exist_ok=True)
    cert_p, key_p, ip_p = SSL_DIR / "cert.pem", SSL_DIR / "key.pem", SSL_DIR / "cert_ips_v2.txt"
    tag = ",".join(ips)
    if cert_p.exists() and key_p.exists() and ip_p.exists() and ip_p.read_text(encoding="utf-8").strip() == tag:
        return str(cert_p), str(key_p)

    p, q = _gen_prime(1024), _gen_prime(1024)
    while p == q:
        q = _gen_prime(1024)
    if p < q:
        p, q = q, p
    n, e = p * q, 65537
    d = pow(e, -1, (p - 1) * (q - 1))
    priv_der = _der_seq(_der_int(0), _der_int(n), _der_int(e), _der_int(d), _der_int(p), _der_int(q), _der_int(d % (p - 1)), _der_int(d % (q - 1)), _der_int(pow(q, -1, p)))
    pub_der = _der_seq(_der_int(n), _der_int(e))

    alg_rsa = _der_seq(_der_tlv(0x06, bytes.fromhex("2a864886f70d010101")), b"\x05\x00")
    alg_sha256 = _der_seq(_der_tlv(0x06, bytes.fromhex("2a864886f70d01010b")), b"\x05\x00")
    cn = _der_seq(_der_tlv(0x31, _der_seq(_der_tlv(0x06, bytes.fromhex("550403")), _der_tlv(0x0C, b"JJS VR Phone Cam"))))
    validity = _der_seq(_der_tlv(0x17, b"250101000000Z"), _der_tlv(0x17, b"350101000000Z"))
    spki = _der_seq(alg_rsa, _der_bitstr(pub_der))

    san_items = [_der_tlv(0x82, b"localhost")]
    for ip in ips:
        try:
            san_items.append(_der_tlv(0x87, socket.inet_aton(ip)))
        except Exception:
            pass
    ext_bc = _der_seq(_der_tlv(0x06, bytes.fromhex("551d13")), _der_tlv(0x04, _der_seq()))
    ext_ku = _der_seq(_der_tlv(0x06, bytes.fromhex("551d0f")), _der_tlv(0x04, _der_bitstr(b"\xa0", 5)))
    ext_eku = _der_seq(_der_tlv(0x06, bytes.fromhex("551d25")), _der_tlv(0x04, _der_seq(_der_tlv(0x06, bytes.fromhex("2b06010505070301")))))
    ext_san = _der_seq(_der_tlv(0x06, bytes.fromhex("551d11")), _der_tlv(0x04, _der_seq(*san_items)))

    serial = int.from_bytes(random.SystemRandom().randbytes(16), "big") & ((1 << 127) - 1) or 1
    tbs = _der_seq(_der_tlv(0xA0, _der_int(2)), _der_int(serial), alg_sha256, cn, validity, cn, spki, _der_tlv(0xA3, _der_seq(ext_bc, ext_ku, ext_eku, ext_san)))
    digest_info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(tbs).digest()
    k_bytes = (n.bit_length() + 7) // 8
    em = b"\x00\x01" + (b"\xff" * (k_bytes - 3 - len(digest_info))) + b"\x00" + digest_info
    sig = pow(int.from_bytes(em, "big"), d, n).to_bytes(k_bytes, "big")
    cert_der = _der_seq(tbs, alg_sha256, _der_bitstr(sig))

    key_p.write_text(f"-----BEGIN RSA PRIVATE KEY-----\n{base64.encodebytes(priv_der).decode('ascii')}-----END RSA PRIVATE KEY-----\n", encoding="ascii")
    cert_p.write_text(f"-----BEGIN CERTIFICATE-----\n{base64.encodebytes(cert_der).decode('ascii')}-----END CERTIFICATE-----\n", encoding="ascii")
    ip_p.write_text(tag, encoding="utf-8")
    return str(cert_p), str(key_p)


PHONE_HTML = r"""<!doctype html><html lang="ru"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no"/>
<title>JJS VR Cam 2</title><style>
*{box-sizing:border-box;font-family:-apple-system,Segoe UI,Roboto,sans-serif}
body{margin:0;min-height:100vh;background:#0a0f1c;color:#f1f5f9;display:flex;flex-direction:column;align-items:center;padding:12px;gap:10px}
.c{width:100%;max-width:440px;background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.14);border-radius:15px;padding:12px}
h1{margin:0 0 6px;font-size:16px;color:#7dd3fc}
.p{display:inline-block;padding:4px 10px;border-radius:99px;font-size:12px;font-weight:700;background:#334155}
.ok{background:rgba(16,185,129,.25);color:#6ee7b7;border:1px solid rgba(16,185,129,.45)}
.w{background:rgba(245,158,11,.25);color:#fcd34d;border:1px solid rgba(245,158,11,.45)}
video{width:100%;border-radius:12px;background:#000;max-height:50vh;object-fit:contain;transform:scaleX(var(--m,1))}
.r{display:flex;gap:8px;margin-top:8px}
button{flex:1;padding:11px 8px;border-radius:11px;border:1px solid rgba(255,255,255,.2);background:rgba(255,255,255,.1);color:#fff;font-weight:600;font-size:13px}
button.pri{background:rgba(56,189,248,.35);border-color:rgba(56,189,248,.75)}
.h{font-size:12px;color:#94a3b8;line-height:1.35;margin-top:6px}
</style></head><body>
<div class="c"><h1>📱 JJS VR • Камера №2</h1><span id="st" class="p w">Нажмите «Запустить камеру»</span>
<div id="info" class="h">Поставьте телефон сбоку (30°–75°) так, чтобы обе руки были в кадре.</div></div>
<div class="c" style="padding:10px"><video id="v" autoplay playsinline muted></video><canvas id="cv" style="display:none"></canvas>
<div class="r"><button id="bStart" class="pri">▶ Запустить камеру</button><button id="bFlip">🔄 Фронт.</button></div>
<div class="r"><button id="bMir">🪞 Зеркало: Вкл</button><button id="bStop">⏹ Пауза</button></div></div>
<script>
const v=document.getElementById('v'),cv=document.getElementById('cv'),ctx=cv.getContext('2d',{alpha:false});
const st=document.getElementById('st'),info=document.getElementById('info');
let stream=null,ws=null,facing='user',mir=true,run=false,offMs=0,rtt=40,lp=0,ls=0,cnt=0,ft=performance.now();
function setS(t,c){st.textContent=t;st.className='p '+c}
function upM(){v.style.setProperty('--m',mir?'-1':'1');document.getElementById('bMir').textContent='🪞 Зеркало: '+(mir?'Вкл':'Выкл')}upM();
function conn(){if(ws&&ws.readyState<=1)return;const pr=location.protocol==='https:'?'wss://':'ws://';
ws=new WebSocket(pr+location.host+'/ws');ws.binaryType='arraybuffer';
ws.onopen=()=>{setS('🟢 Подключено к ПК','ok');if(ws.readyState===1)ws.send(JSON.stringify({type:'ping',t:performance.now()}))};
ws.onerror=()=>{info.textContent='⚠ Ошибка WebSocket! Проверьте HTTPS-сертификат.'};
ws.onmessage=(e)=>{try{const m=JSON.parse(e.data);if(m.type==='pong'){const n=performance.now();rtt=n-m.t;offMs=m.pc-(m.t+rtt*.5)}
else if(m.type==='stat'){info.textContent=`ПК видит: ${m.hands} рук(и) | 3D: ${m.stereo?'2 КАМ OK':'ожидание калибр.'} | RTT ${rtt.toFixed(0)}мс`}}catch(ex){}};
ws.onclose=()=>{if(run){setS('🟡 Переподключение...','w');setTimeout(conn,900)}}}
async function startCam(){if(stream)stream.getTracks().forEach(t=>t.stop());
if(!navigator.mediaDevices||!navigator.mediaDevices.getUserMedia){setS('❌ Нужен HTTPS или 127.0.0.1','w');return}
try{stream=await navigator.mediaDevices.getUserMedia({video:{facingMode:facing,width:{ideal:640},height:{ideal:480},frameRate:{ideal:30}},audio:false});
v.srcObject=stream;await v.play();run=true;try{if('wakeLock'in navigator)await navigator.wakeLock.request('screen')}catch(e){}
conn();requestAnimationFrame(pump)}catch(er){setS('❌ Камера: '+er.message,'w')}}
function pump(now){if(!run)return;requestAnimationFrame(pump);
if(now-lp>2000){lp=now;if(ws&&ws.readyState===1)ws.send(JSON.stringify({type:'ping',t:now}))}
if(now-ls<31||!ws||ws.readyState!==1||ws.bufferedAmount>48000)return;
const vw=v.videoWidth,vh=v.videoHeight;if(!vw||!vh)return;
const sc=320/Math.max(vw,vh),tw=Math.round(vw*sc),th=Math.round(vh*sc);
if(cv.width!==tw||cv.height!==th){cv.width=tw;cv.height=th}ctx.drawImage(v,0,0,tw,th);
const ts=now+offMs-6;ls=now;
cv.toBlob(async(b)=>{if(!b||!ws||ws.readyState!==1)return;const buf=new ArrayBuffer(8+b.size);
new DataView(buf).setFloat64(0,ts,true);new Uint8Array(buf,8).set(new Uint8Array(await b.arrayBuffer()));ws.send(buf);
cnt++;if(now-ft>=1000){setS(`🟢 Стрим ${cnt} FPS (${tw}x${th})`,'ok');cnt=0;ft=now}},'image/jpeg',0.68)}
document.getElementById('bStart').onclick=startCam;
document.getElementById('bFlip').onclick=()=>{facing=facing==='user'?'environment':'user';document.getElementById('bFlip').textContent=facing==='user'?'🔄 Фронт.':'🔄 Основн.';if(run)startCam()};
document.getElementById('bMir').onclick=()=>{mir=!mir;upM()};
document.getElementById('bStop').onclick=()=>{run=false;if(stream)stream.getTracks().forEach(t=>t.stop());stream=null;setS('⏸ Пауза','w')};
</script></body></html>"""

HTTP_REDIRECT_HTML = """<!doctype html><html lang="ru"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/></head>
<body style="background:#0a0f1c;color:#f1f5f9;font-family:sans-serif;padding:24px;text-align:center">
<h2 style="color:#34d399">✅ Связь с ПК работает!</h2>
<p>Браузеры разрешают камеру только через <b>HTTPS</b> (или <code>127.0.0.1</code> через USB ADB).</p>
<a id="lnk" style="display:inline-block;margin-top:14px;padding:14px 22px;background:#0284c7;color:#fff;border-radius:12px;text-decoration:none;font-weight:700">
▶ Перейти на HTTPS (порт __TLS__)</a>
<script>document.getElementById('lnk').href='https://'+location.hostname+':__TLS__';</script></body></html>"""


class PhoneBridgeServer:
    def __init__(self, ips: list[str], tls_port: int = PHONE_HTTPS_PORT, http_port: int = PHONE_HTTP_PORT):
        self.ips, self.ip_idx, self.tls_port, self.http_port = ips, 0, tls_port, http_port
        self.stop_event, self.lock, self.frame_event = threading.Event(), threading.Lock(), threading.Event()
        self.latest_frame, self.connected, self.last_rx_time, self.rx_fps = None, False, 0.0, 0.0
        self.http_hits, self.last_err, self.status_payload = 0, "", {"hands": 0, "stereo": False}
        self._socks, self._ssl_ctx, self.error = [], None, ""

    @property
    def current_ip(self) -> str: return self.ips[self.ip_idx % len(self.ips)]
    @property
    def url(self) -> str: return f"https://{self.current_ip}:{self.tls_port}"
    @property
    def http_url(self) -> str: return f"http://{self.current_ip}:{self.http_port}"
    def next_ip(self): self.ip_idx = (self.ip_idx + 1) % len(self.ips)

    def refresh_ips(self, new_ips: list[str]):
        self.ips, self.ip_idx = new_ips, 0
        try:
            cert_file, key_file = ensure_self_signed_tls(self.ips)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert_file, key_file)
            self._ssl_ctx = ctx
        except Exception as e:
            self.last_err = str(e)[:60]

    def start(self):
        try:
            cert_file, key_file = ensure_self_signed_tls(self.ips)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert_file, key_file)
            self._ssl_ctx = ctx

            def bind_port(start_p: int):
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                for p in range(start_p, start_p + 8):
                    try:
                        s.bind(("0.0.0.0", p)); s.listen(8); s.settimeout(0.5)
                        return s, p
                    except OSError:
                        continue
                s.close()
                return None, start_p

            s_tls, self.tls_port = bind_port(self.tls_port)
            if s_tls is None:
                raise RuntimeError("Нет свободного порта HTTPS")
            self._socks.append(s_tls)
            threading.Thread(target=self._accept_loop, args=(s_tls, True), daemon=True).start()

            s_http, self.http_port = bind_port(self.http_port)
            if s_http is not None:
                self._socks.append(s_http)
                threading.Thread(target=self._accept_loop, args=(s_http, False), daemon=True).start()
        except Exception as e:
            self.error = str(e)

    def stop(self):
        self.stop_event.set()
        for s in self._socks:
            try: s.close()
            except Exception: pass

    def _accept_loop(self, srv, use_tls: bool):
        while not self.stop_event.is_set():
            try: conn, _ = srv.accept()
            except socket.timeout: continue
            except Exception: break
            threading.Thread(target=self._handle_client, args=(conn, use_tls), daemon=True).start()

    @staticmethod
    def _ws_send_text(sock, text: str):
        data = text.encode("utf-8"); ln = len(data); hdr = bytearray([0x81])
        if ln < 126: hdr.append(ln)
        elif ln < 65536: hdr.extend([126, *struct.pack("!H", ln)])
        else: hdr.extend([127, *struct.pack("!Q", ln)])
        sock.sendall(bytes(hdr) + data)

    def _handle_client(self, raw_conn, use_tls: bool):
        conn = None
        try:
            raw_conn.settimeout(5.0)
            conn = self._ssl_ctx.wrap_socket(raw_conn, server_side=True) if use_tls else raw_conn
            conn.settimeout(5.0)
            req = b""
            while b"\r\n\r\n" not in req and len(req) < 16384:
                part = conn.recv(4096)
                if not part: return
                req += part
            head, rest = req.split(b"\r\n\r\n", 1)
            lines = head.decode("latin1", errors="ignore").split("\r\n")
            if not lines: return
            parts = lines[0].split(" ")
            path = parts[1] if len(parts) >= 2 else "/"
            hdrs = {ln.split(":", 1)[0].strip().lower(): ln.split(":", 1)[1].strip() for ln in lines[1:] if ":" in ln}
            with self.lock: self.http_hits += 1

            if hdrs.get("upgrade", "").lower() == "websocket" and "sec-websocket-key" in hdrs:
                acc = base64.b64encode(hashlib.sha1((hdrs["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()).decode("ascii")
                conn.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {acc}\r\n\r\n".encode("ascii"))
                self._ws_loop(conn, rest)
            elif path == "/health":
                body = b'{"ok":true}'
                conn.sendall(f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
            else:
                host = hdrs.get("host", "")
                is_local = host.startswith(("127.0.0.1", "localhost"))
                body = (PHONE_HTML if (use_tls or is_local) else HTTP_REDIRECT_HTML.replace("__TLS__", str(self.tls_port))).encode("utf-8")
                conn.sendall(f"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
        except ssl.SSLError as se:
            msg = str(se)
            if "EOF" not in msg and "RESET" not in msg.upper():
                with self.lock: self.last_err = f"SSL: {msg[:55]}"
        except Exception:
            pass
        finally:
            try: (conn or raw_conn).close()
            except Exception: pass

    def _ws_loop(self, conn, initial_buf: bytes):
        conn.settimeout(4.0); buf = bytearray(initial_buf)

        def read_n(n: int):
            while len(buf) < n and not self.stop_event.is_set():
                try: chunk = conn.recv(65536)
                except socket.timeout: continue
                if not chunk: return None
                buf.extend(chunk)
            if len(buf) < n: return None
            out = bytes(buf[:n]); del buf[:n]; return out

        with self.lock: self.connected = True
        last_stat_tx, prev_rx = 0.0, time.perf_counter()
        try:
            while not self.stop_event.is_set():
                b2 = read_n(2)
                if not b2: break
                b0, b1 = b2[0], b2[1]
                opcode, masked, ln = b0 & 0x0F, (b1 & 0x80) != 0, b1 & 0x7F
                if ln == 126:
                    ext = read_n(2)
                    if not ext: break
                    ln = struct.unpack("!H", ext)[0]
                elif ln == 127:
                    ext = read_n(8)
                    if not ext: break
                    ln = struct.unpack("!Q", ext)[0]
                if ln > 2_000_000: break
                mask = read_n(4) if masked else b"\x00\x00\x00\x00"
                payload = read_n(ln) if ln > 0 else b""
                if payload is None or mask is None: break
                if masked and ln > 0:
                    pa = np.frombuffer(payload, dtype=np.uint8).copy()
                    pa ^= np.frombuffer(mask, dtype=np.uint8)[np.arange(ln) & 3]
                    payload = pa.tobytes()

                if opcode == 0x8: break
                elif opcode == 0x9: conn.sendall(bytes([0x8A, 0]))
                elif opcode == 0x1:
                    try:
                        msg = json.loads(payload.decode("utf-8"))
                        if msg.get("type") == "ping":
                            self._ws_send_text(conn, json.dumps({"type": "pong", "t": msg.get("t", 0), "pc": time.perf_counter() * 1000.0}))
                    except Exception: pass
                elif opcode == 0x2 and len(payload) > 16:
                    cap_ms, jpg = struct.unpack("<d", payload[:8])[0], payload[8:]
                    now = time.perf_counter(); dt = max(now - prev_rx, 1e-3); prev_rx = now
                    with self.lock:
                        self.connected, self.last_rx_time, self.rx_fps, self.latest_frame = True, now, 0.85 * self.rx_fps + 0.15 * (1.0 / dt), (cap_ms, jpg)
                        stat = dict(self.status_payload)
                    self.frame_event.set()
                    if now - last_stat_tx > 0.45:
                        last_stat_tx = now; self._ws_send_text(conn, json.dumps({"type": "stat", **stat}))
        finally:
            with self.lock: self.connected = False


class AppConfig:
    DEFAULTS = {
        "mirror_preview": True, "swap_hands": False, "mouse_mode": 0, "flip_180": True,
        "left_base_pitch": 0.0, "left_base_roll": 0.0, "right_base_pitch": 0.0, "right_base_roll": 0.0,
        "inv_right_pitch": False, "inv_right_roll": False, "laser_pitch_deg": -40.0, "stick_y_offset": -0.24,
        "head_locked": False, "inv_yaw": False, "inv_pitch": False, "head_autoturn": True, "turn_method": 0,
        "autoturn_deg": 20.0, "autoturn_speed_deg": 95.0, "fast_exp": False, "hand_scale": 1.65, "smooth_cutoff": 1.6,
        "M_game_pos": I3, "M_game_rot": I3, "M_head_rot": I3,
        "use_stereo": True, "use_stereo_rot": True, "stereo_calibrated": False,
        "stereo_R_AB": I3, "stereo_t_AB": [0.45, 0.0, 0.0], "stereo_phone_f": 0.80, "stereo_info": "",
        "left_zero_rel": [-0.18, -0.14, -0.18], "right_zero_rel": [0.18, -0.14, -0.18],
        "left_q0_inv": [1.0, 0.0, 0.0, 0.0], "right_q0_inv": [1.0, 0.0, 0.0, 0.0],
        "pinned": True, "win_x": -1, "win_y": -1,
    }

    def __init__(self):
        self.lock = threading.Lock()
        for k, v in self.DEFAULTS.items(): setattr(self, k, json.loads(json.dumps(v)) if isinstance(v, list) else v)
        self.paused = self.req_quick_center = self.req_cam_dialog = self.req_apply_exp = False
        self.game_calib_step = 0
        self.usb_cam_idx = -1
        self.stereo_calib_active = self.stereo_calib_finish_now = False
        self.touch_x = self.touch_y = 0.0
        self.touch_lmb = self.touch_rmb = False
        self.touch_click_until = 0.0
        self.load()

    def load(self):
        try:
            if SETTINGS_FILE.exists():
                data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
                for k in self.DEFAULTS:
                    if k in data:
                        val = data[k]
                        if k in ("M_game_pos", "M_game_rot", "M_head_rot", "stereo_R_AB") and not is_valid_mat3(val): continue
                        setattr(self, k, val)
        except Exception: pass

    def reset_defaults(self):
        with self.lock:
            for k, v in self.DEFAULTS.items():
                if k not in ("win_x", "win_y", "pinned"): setattr(self, k, json.loads(json.dumps(v)) if isinstance(v, list) else v)
            self.game_calib_step = 0; self.stereo_calib_active = False
        self.save()

    def save(self):
        try:
            SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
            with self.lock: data = {k: getattr(self, k) for k in self.DEFAULTS}
            SETTINGS_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception: pass


def lower_process_priority():
    try: ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)
    except Exception: pass

def key_down(vk: int) -> bool: return (user32.GetAsyncKeyState(vk) & 0x8000) != 0

def get_mouse_in_roblox_window():
    pt = POINT(); user32.GetCursorPos(ctypes.byref(pt))
    hwnd = user32.FindWindowW(None, "Roblox") or user32.GetForegroundWindow(); rc = RECT()
    if hwnd and user32.GetClientRect(hwnd, ctypes.byref(rc)) and rc.right > 200 and rc.bottom > 200:
        tl = POINT(0, 0); user32.ClientToScreen(hwnd, ctypes.byref(tl))
        cx, cy, sc = tl.x + rc.right * 0.5, tl.y + rc.bottom * 0.5, max(rc.bottom * 0.5, 120.0)
        return clamp((pt.x - cx) / sc, -1.4, 1.4), clamp((cy - pt.y) / sc, -1.2, 1.2)
    sw, sh = max(user32.GetSystemMetrics(0), 1), max(user32.GetSystemMetrics(1), 1)
    return clamp((pt.x - sw * 0.5) / (sh * 0.5), -1.4, 1.4), clamp((sh * 0.5 - pt.y) / (sh * 0.5), -1.2, 1.2)

def clamp(v: float, lo: float, hi: float) -> float: return max(lo, min(hi, v))
def lerp_vec(a, b, alpha: float): return [x + alpha * (y - x) for x, y in zip(a, b)]

def clamp_to_shoulder_sphere(pos, side: str):
    sh = np.array([(-0.18 if side == "Left" else 0.18), -0.16, 0.0], dtype=np.float64)
    p = np.array(pos, dtype=np.float64); d = p - sh; dist = float(np.linalg.norm(d))
    return (sh + d * (MAX_ARM_LENGTH_M / dist)).tolist() if dist > MAX_ARM_LENGTH_M else p.tolist()

def nlerp_wxyz(q1, q2, alpha: float):
    if sum(a * b for a, b in zip(q1, q2)) < 0.0: q2 = [-b for b in q2]
    res = [a + alpha * (b - a) for a, b in zip(q1, q2)]
    n = math.sqrt(sum(v * v for v in res))
    return [v / n for v in res] if n >= 1e-6 else [1.0, 0.0, 0.0, 0.0]

def quat_angle_deg(q1, q2) -> float:
    dot = abs(sum(a * b for a, b in zip(q1, q2)))
    return math.degrees(2.0 * math.acos(clamp(dot, 0.0, 1.0)))

def quat_to_rot_axis_angle(q):
    w, x, y, z = (-q[0], -q[1], -q[2], -q[3]) if q[0] < 0.0 else q
    v = np.array([x, y, z], dtype=np.float64); vn = float(np.linalg.norm(v))
    return (np.array([1.0, 0.0, 0.0]), 0.0) if vn < 1e-5 else (v / vn, 2.0 * math.atan2(vn, max(w, 0.0)))

def axis_angle_to_quat_wxyz(axis, angle: float):
    n = float(np.linalg.norm(axis))
    if n < 1e-6 or abs(angle) < 1e-6: return [1.0, 0.0, 0.0, 0.0]
    u = np.array(axis, dtype=np.float64) / n; s = math.sin(angle * 0.5)
    return [math.cos(angle * 0.5), float(u[0] * s), float(u[1] * s), float(u[2] * s)]

def transform_quat_by_basis(q, B: np.ndarray):
    ax, ang = quat_to_rot_axis_angle(q)
    return [1.0, 0.0, 0.0, 0.0] if ang < 1e-6 else axis_angle_to_quat_wxyz(B @ ax, ang)

def ensure_model(url: str, filename: str) -> str:
    MODELS_DIR.mkdir(parents=True, exist_ok=True); p = MODELS_DIR / filename
    if not p.exists(): urllib.request.urlretrieve(url, p)
    return str(p)


class LowPassFilter:
    def __init__(self): self.s, self.init = 0.0, False
    def filter(self, val: float, alpha: float) -> float:
        self.s = val if not self.init else alpha * val + (1.0 - alpha) * self.s; self.init = True; return self.s

class OneEuroFilter:
    def __init__(self, min_cutoff=1.0, beta=0.05, d_cutoff=1.0):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.xf, self.dxf, self.last_t, self.last_x = LowPassFilter(), LowPassFilter(), None, 0.0
    @staticmethod
    def _alpha(dt: float, cutoff: float) -> float: return 1.0 / (1.0 + (1.0 / (2.0 * math.pi * cutoff)) / dt)
    def __call__(self, x: float, t: float) -> float:
        if self.last_t is None:
            self.last_t, self.last_x = t, x; self.xf.filter(x, 1.0); self.dxf.filter(0.0, 1.0); return x
        dt = max(t - self.last_t, 1e-4)
        edx = self.dxf.filter((x - self.last_x) / dt, self._alpha(dt, self.d_cutoff))
        res = self.xf.filter(x, self._alpha(dt, self.min_cutoff + self.beta * abs(edx)))
        self.last_t, self.last_x = t, res; return res

class VectorFilter:
    def __init__(self, dim: int, min_cutoff=1.0, beta=0.05): self.f = [OneEuroFilter(min_cutoff, beta) for _ in range(dim)]
    def set_params(self, min_cutoff: float, beta: float):
        for fl in self.f: fl.min_cutoff, fl.beta = min_cutoff, beta
    def __call__(self, v, t: float): return [fl(float(x), t) for fl, x in zip(self.f, v)]

class QuatFilterWXYZ:
    def __init__(self, min_cutoff=1.5, beta=0.1): self.f, self.prev = [OneEuroFilter(min_cutoff, beta) for _ in range(4)], None
    def set_params(self, min_cutoff: float, beta: float):
        for fl in self.f: fl.min_cutoff, fl.beta = min_cutoff, beta
    def __call__(self, q, t: float):
        q = np.array(q, dtype=np.float64)
        if self.prev is not None and np.dot(q, self.prev) < 0.0: q = -q
        fq = np.array([fl(float(x), t) for fl, x in zip(self.f, q)], dtype=np.float64)
        n = np.linalg.norm(fq)
        if n > 1e-6: fq /= n
        self.prev = fq; return fq.tolist()

class GestureDebouncer:
    def __init__(self, on_frames=4, off_frames=3): self.on_frames, self.off_frames, self.state, self.cnt = on_frames, off_frames, False, 0
    def update(self, raw_active: bool) -> bool:
        if raw_active == self.state: self.cnt = 0
        else:
            self.cnt += 1
            if self.cnt >= (self.on_frames if raw_active else self.off_frames): self.state, self.cnt = raw_active, 0
        return self.state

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
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)], [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)], [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]], dtype=np.float64)

def quat_mul_wxyz(q1, q2):
    w1, x1, y1, z1 = q1; w2, x2, y2, z2 = q2
    return [w1*w2 - x1*x2 - y1*y2 - z1*z2, w1*x2 + x1*w2 + y1*z2 - z1*y2, w1*y2 - x1*z2 + y1*w2 + z1*x2, w1*z2 + x1*y2 - y1*x2 + z1*w2]

def quat_conj_wxyz(q): return [q[0], -q[1], -q[2], -q[3]]

def quat_from_yaw_pitch_roll(yaw_deg: float, pitch_deg: float, roll_deg: float = 0.0):
    yr, pr, rr = math.radians(yaw_deg) * 0.5, math.radians(pitch_deg) * 0.5, math.radians(roll_deg) * 0.5
    return quat_mul_wxyz(quat_mul_wxyz([math.cos(yr), 0.0, math.sin(yr), 0.0], [math.cos(pr), math.sin(pr), 0.0, 0.0]), [math.cos(rr), 0.0, 0.0, math.sin(rr)])

def yaw_quat_wxyz(yaw_rad: float): return [math.cos(yaw_rad * 0.5), 0.0, math.sin(yaw_rad * 0.5), 0.0]

_GAMMA_LUT = np.array([min(255, int(((i / 255.0) ** 0.68) * 255.0 + 0.5)) for i in range(256)], dtype=np.uint8)

def enhance_for_ai(rgb_img: np.ndarray) -> np.ndarray:
    return cv2.LUT(rgb_img, _GAMMA_LUT) if float(rgb_img[::8, ::8].mean()) < 118.0 else rgb_img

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
    v_z = -v_fwd; v_side = np.cross(v_norm, v_z); v_side /= max(np.linalg.norm(v_side), 1e-6)
    return pts, np.column_stack([v_side, v_norm, v_z]), float(v_norm[2])

def norm_to_ray_xy(nx: float, ny: float, w: int, h: int, f_rel: float, use_max_dim: bool = False):
    f_px = f_rel * (max(w, h) if use_max_dim else w)
    return ((nx - 0.5) * w) / f_px, ((ny - 0.5) * h) / f_px

def triangulate_ray_midpoint(uA_xy, uB_xy, R_AB: np.ndarray, t_AB: np.ndarray):
    u = np.array([uA_xy[0], uA_xy[1], 1.0], dtype=np.float64); u /= max(float(np.linalg.norm(u)), 1e-8)
    dB = np.array([uB_xy[0], uB_xy[1], 1.0], dtype=np.float64); dB /= max(float(np.linalg.norm(dB)), 1e-8)
    v, O_B = R_AB.T @ dB, -(R_AB.T @ t_AB); w0 = -O_B
    b = float(np.dot(u, v)); denom = 1.0 - b * b
    if denom < 0.015: return None, 999.0
    d, e = float(np.dot(u, w0)), float(np.dot(v, w0))
    s_best, t_best = (b * e - d) / denom, (e - b * d) / denom
    if not (0.14 <= s_best <= 2.00 and 0.14 <= t_best <= 2.00): return None, 999.0
    pA, pB = s_best * u, O_B + t_best * v
    return 0.5 * (pA + pB), float(np.linalg.norm(pA - pB))

def solve_stereo_calibration(samples: list, w_A: int, h_A: int, w_B: int, h_B: int):
    if len(samples) < 20: return False, None, None, 0.80, "Мало кадров (нужно >= 20)"
    best, best_score = None, 1e9
    for f_cand in (0.62, 0.72, 0.80, 0.90, 1.02):
        ptsA = np.array([norm_to_ray_xy(lm[0], lm[1], w_A, h_A, 0.90, False) for s in samples for lm in s["lmA_5"]], dtype=np.float64)
        ptsB = np.array([norm_to_ray_xy(lm[0], lm[1], w_B, h_B, f_cand, True) for s in samples for lm in s["lmB_5"]], dtype=np.float64)
        E, mask = cv2.findEssentialMat(ptsA, ptsB, cameraMatrix=np.eye(3), method=cv2.RANSAC, prob=0.999, threshold=0.008)
        if E is None or mask is None or E.shape != (3, 3): continue
        inl_cnt, R_AB, t_dir, pose_mask = cv2.recoverPose(E, ptsA, ptsB, cameraMatrix=np.eye(3), mask=mask)
        if inl_cnt < max(40, len(ptsA) // 3): continue
        t_dir = t_dir.reshape(3); scales, misses, angles, pm = [], [], [], pose_mask.ravel()
        for k, s in enumerate(samples):
            if not all(pm[k * 5 + j] > 0 for j in range(5)): continue
            p_tri, ok_5 = [], True
            for j in range(5):
                uA, uB = norm_to_ray_xy(s["lmA_5"][j][0], s["lmA_5"][j][1], w_A, h_A, 0.90, False), norm_to_ray_xy(s["lmB_5"][j][0], s["lmB_5"][j][1], w_B, h_B, f_cand, True)
                p3, ms = triangulate_ray_midpoint(uA, uB, R_AB, t_dir)
                if p3 is None: ok_5 = False; break
                p_tri.append(p3); misses.append(ms)
                vA, vB = np.array([uA[0], uA[1], 1.0]), R_AB.T @ np.array([uB[0], uB[1], 1.0])
                angles.append(math.degrees(math.acos(clamp(float(np.dot(vA, vB)) / (np.linalg.norm(vA) * np.linalg.norm(vB)), -1.0, 1.0))))
            if not ok_5: continue
            d09, d517 = float(np.linalg.norm(p_tri[3] - p_tri[0])), float(np.linalg.norm(p_tri[4] - p_tri[2]))
            if d09 > 1e-4: scales.append(s["d09_m"] / d09)
            if d517 > 1e-4: scales.append(s["d517_m"] / d517)
        if len(scales) < 12: continue
        med_scale, med_ang = float(np.median(scales)), (float(np.median(angles)) if angles else 0.0)
        if not (0.12 <= med_scale <= 2.60) or med_ang < 12.0: continue
        med_miss_cm = float(np.median(misses)) * med_scale * 100.0
        score = (float(np.std(scales)) / max(med_scale, 1e-4)) * 10.0 + med_miss_cm * 0.6
        if score < best_score:
            best_score, best = score, (R_AB, t_dir * med_scale, f_cand, f"База {med_scale:.2f}м • Угол {med_ang:.0f}° • Точн. {med_miss_cm:.1f}см")
    return (True, best[0], best[1], best[2], best[3]) if best else (False, None, None, 0.80, "Поставьте камеры под углом 30–75° и плавно водите рукой")

def analyze_unflipped_hand(norm_lm, world_lm, side: str, w: int, h: int, face_cam, debouncers: dict, st_state: dict, z_stereo=None, wlm_B=None, R_conv=None, conf_B: float = 0.0, use_stereo_rot: bool = True):
    face_cx, face_cy, face_z_m = face_cam
    p0, p9 = norm_lm[0], norm_lm[9]; palm_px = math.hypot((p9.x - p0.x) * w, (p9.y - p0.y) * h); fx = w * 0.90
    edge_min = min(min(norm_lm[i].x for i in (0, 5, 9, 17)), 1.0 - max(norm_lm[i].x for i in (0, 5, 9, 17)), min(norm_lm[i].y for i in (0, 5, 9, 17)), 1.0 - max(norm_lm[i].y for i in (0, 5, 9, 17)))
    edge_conf = clamp((edge_min - 0.01) / 0.04, 0.35, 1.0)

    z_mono = clamp((fx * 0.09) / max(palm_px, 10.0), 0.16, 1.50)
    z_hand = clamp(z_stereo, 0.16, 1.50) if z_stereo is not None else z_mono

    # Стабильные X/Y относительно лица + точный 2-камерный Z
    rel_x = -((p9.x - face_cx) * w) * z_hand / fx
    rel_y = -((p9.y - face_cy) * h) * z_hand / fx
    rel_z = z_hand - face_z_m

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

    return {"rel_head_raw": [rel_x, rel_y, rel_z], "raw_quat": quat, "edge_conf": edge_conf, "trigger": trigger_val, "grip": grip_val, "prim": prim_click, "sec": sec_click, "peace": is_peace, "horns": is_horns, "palm_in": palm_in, "tag": tag}


def extract_unflipped_face(flm, w: int, h: int):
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


def open_best_camera():
    def try_backend(backend):
        cap = cv2.VideoCapture(CAMERA_INDEX, backend)
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG")); cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAM_WIDTH); cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAM_HEIGHT); cap.set(cv2.CAP_PROP_FPS, CAM_FPS); cap.set(cv2.CAP_PROP_AUTOFOCUS, 0); cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        if not cap.isOpened(): return None, 0.0
        for _ in range(3): cap.read()
        t0 = time.perf_counter(); ok_cnt = sum(1 for _ in range(5) if cap.read()[0])
        return cap, ok_cnt / max(time.perf_counter() - t0, 1e-3)
    cap_ds, fps_ds = try_backend(cv2.CAP_DSHOW)
    if cap_ds and fps_ds >= 15.0: return cap_ds
    cap_ms, fps_ms = try_backend(cv2.CAP_MSMF)
    if cap_ms and fps_ms > fps_ds:
        if cap_ds: cap_ds.release()
        return cap_ms
    if cap_ms: cap_ms.release()
    if cap_ds: return cap_ds
    raise RuntimeError("Веб-камера не найдена.")


class PhoneVisionWorker(threading.Thread):
    def __init__(self, cfg: AppConfig, bridge: PhoneBridgeServer, hand_model: str, preview_cb):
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
                        ec_B = clamp((min(min(nlm[k].x for k in (0, 5, 9, 17)), 1.0 - max(nlm[k].x for k in (0, 5, 9, 17)), min(nlm[k].y for k in (0, 5, 9, 17)), 1.0 - max(nlm[k].y for k in (0, 5, 9, 17))) - 0.01) / 0.06, 0.0, 1.0)
                        hands_b.append({"p9": (nlm[9].x, nlm[9].y), "lm5": [(nlm[k].x, nlm[k].y) for k in (0, 1, 5, 9, 17)], "wlm": wlm, "conf": ec_B})
                        pxs = [(int(clamp(lm.x, 0, 1) * pw), int(clamp(lm.y, 0, 1) * ph)) for lm in nlm]
                        for a, b in HAND_CONNECTIONS: cv2.line(rgb, pxs[a], pxs[b], (56, 189, 248), 2)
                with self.lock: self.latest_obs = {"ts_ms": cap_ms, "rx_time": time.perf_counter(), "w": pw, "h": ph, "hands": hands_b}
                if idx % 2 == 0:
                    disp = cv2.resize(rgb, (384, 132), interpolation=cv2.INTER_NEAREST)
                    self.preview_cb(QImage(disp.data, 384, 132, 384 * 3, QImage.Format.Format_RGB888).copy(), {"connected": True, "fps": rx_fps, "hands": len(hands_b), "w": pw, "h": ph})
        if usb_cap is not None: usb_cap.release()


class TrackerWorker(QThread):
    frame_ready = Signal(QImage, dict)
    phone_preview_ready = Signal(QImage, dict)
    stereo_status_ready = Signal(dict)
    state_synced = Signal(dict)
    error_signal = Signal(str)

    def __init__(self, cfg: AppConfig, bridge: PhoneBridgeServer):
        super().__init__(); self.cfg, self.bridge, self.running = cfg, bridge, True
    def stop(self): self.running = False; self.wait(3000)

    def run(self):
        try:
            lower_process_priority()
            hand_model, face_model = ensure_model(HAND_MODEL_URL, "hand_landmarker.task"), ensure_model(FACE_MODEL_URL, "face_landmarker.task")
            hand_opts = vision.HandLandmarkerOptions(base_options=mp_python.BaseOptions(model_asset_path=hand_model), running_mode=vision.RunningMode.VIDEO, num_hands=2, min_hand_detection_confidence=0.25, min_hand_presence_confidence=0.22, min_tracking_confidence=0.20)
            face_opts = vision.FaceLandmarkerOptions(base_options=mp_python.BaseOptions(model_asset_path=face_model), running_mode=vision.RunningMode.VIDEO, num_faces=1, min_face_detection_confidence=0.25, min_face_presence_confidence=0.22, min_tracking_confidence=0.22)
            cap = open_best_camera()
            phone_vw = PhoneVisionWorker(self.cfg, self.bridge, hand_model, self.phone_preview_ready.emit); phone_vw.start()
            state_lock, stop_event = threading.Lock(), threading.Event()
            target = {"head_pos": [0.0, PLAYER_EYE_HEIGHT, 0.0], "head_quat": [0.0, 0.0, 0.0, 1.0], "Left": {"active": 0, "pos": [-0.24, 1.37, -0.44], "quat": [1, 0, 0, 0], "in": (0.0, 0.0, 0.0, 0.0, 0, 0, 0, 0)}, "Right": {"active": 1, "pos": [0.24, 1.37, -0.44], "quat": [1, 0, 0, 0], "in": (0.0, 0.0, 0.0, 0.0, 0, 0, 0, 0)}}

            def vr_sender_90hz():
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                cur_hp, cur_hq = [0.0, PLAYER_EYE_HEIGHT, 0.0], [0.0, 0.0, 0.0, 1.0]
                cur_h = {"Left": {"pos": [-0.24, 1.37, -0.44], "quat": [1.0, 0.0, 0.0, 0.0]}, "Right": {"pos": [0.24, 1.37, -0.44], "quat": [1.0, 0.0, 0.0, 0.0]}}
                while not stop_event.is_set():
                    with state_lock:
                        thp, thq = target["head_pos"][:], target["head_quat"][:]
                        l_a, l_p, l_q, l_i = target["Left"]["active"], target["Left"]["pos"][:], target["Left"]["quat"][:], target["Left"]["in"]
                        r_a, r_p, r_q, r_i = target["Right"]["active"], target["Right"]["pos"][:], target["Right"]["quat"][:], target["Right"]["in"]
                    cur_hp, cur_hq = lerp_vec(cur_hp, thp, 0.45), nlerp_wxyz(cur_hq, thq, 0.45)
                    cur_h["Left"]["pos"], cur_h["Left"]["quat"] = lerp_vec(cur_h["Left"]["pos"], l_p, 0.55), nlerp_wxyz(cur_h["Left"]["quat"], l_q, 0.55)
                    cur_h["Right"]["pos"], cur_h["Right"]["quat"] = lerp_vec(cur_h["Right"]["pos"], r_p, 0.55), nlerp_wxyz(cur_h["Right"]["quat"], r_q, 0.55)
                    tk = time.perf_counter()
                    ka_hp = [cur_hp[0] + 0.0004 * math.sin(tk * 1.7), cur_hp[1] + 0.0004 * math.cos(tk * 2.3), cur_hp[2]]
                    ka_hq = quat_mul_wxyz(cur_hq, [1.0, 0.0003 * math.sin(tk * 1.9), 0.0003 * math.cos(tk * 1.3), 0.0])
                    kn = math.sqrt(sum(v * v for v in ka_hq)); ka_hq = [v / kn for v in ka_hq] if kn >= 1e-6 else cur_hq
                    sock.sendto(struct.pack(PACKET_FMT, PACKET_MAGIC, *ka_hp, *ka_hq, l_a, *cur_h["Left"]["pos"], *cur_h["Left"]["quat"], *l_i, r_a, *cur_h["Right"]["pos"], *cur_h["Right"]["quat"], *r_i), (DRIVER_HOST, DRIVER_PORT))
                    time.sleep(0.011)

            sender_th = threading.Thread(target=vr_sender_90hz, daemon=True); sender_th.start()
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
                    "stereo_scale_k": None, "was_lost": True, "reentry_alpha": 1.0,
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
                                uA = norm_to_ray_xy(ha["p9"][0], ha["p9"][1], w, h, 0.90, False)
                                for ib, hb in enumerate(p_obs["hands"]):
                                    p3, miss = triangulate_ray_midpoint(uA, norm_to_ray_xy(hb["p9"][0], hb["p9"][1], pw_b, ph_b, phone_f, True), R_AB, t_AB)
                                    if p3 is not None and miss < 0.09: pairs.append((miss, ia, ib, float(p3[2])))
                            pairs.sort(key=lambda x: x[0]); used_a, used_b = set(), set()
                            for _, ia, ib, z_s in pairs:
                                if ia in used_a or ib in used_b: continue
                                used_a.add(ia); used_b.add(ib)
                                hb = p_obs["hands"][ib]
                                matched_stereo[ia] = (clamp(z_s, 0.16, 1.50), hb["wlm"], hb["conf"])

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
                            z_st, wlm_B, conf_B = matched_stereo.get(ia, (None, None, 0.0))
                            palm_px_now = max(math.hypot((nlm[9].x - nlm[0].x) * w, (nlm[9].y - nlm[0].y) * h), 10.0)
                            if z_st is not None:
                                stereo_used_cnt += 1
                                z_filt = st["z_st_f"](z_st, now)
                                st["stereo_scale_k"] = z_filt * palm_px_now
                                z_final = z_filt
                            elif st["stereo_scale_k"] is not None:
                                z_final = clamp(st["stereo_scale_k"] / palm_px_now, 0.16, 1.50)
                            else:
                                z_final = None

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


class GlassToggleSwitch(QWidget):
    toggled = Signal(bool)
    def __init__(self, checked=False, accent="#38BDF8", parent=None):
        super().__init__(parent); self.setFixedSize(42, 22); self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._checked, self._accent, self._thumb_x = checked, QColor(accent), (22.0 if checked else 3.0)
        self._anim = QPropertyAnimation(self, b"thumb_x", self); self._anim.setDuration(140); self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    def get_thumb_x(self): return self._thumb_x
    def set_thumb_x(self, val): self._thumb_x = val; self.update()
    thumb_x = Property(float, get_thumb_x, set_thumb_x)
    def setChecked(self, val: bool):
        if self._checked == val: return
        self._checked = val; self._anim.stop(); self._anim.setStartValue(self._thumb_x); self._anim.setEndValue(22.0 if val else 3.0); self._anim.start()
    def mousePressEvent(self, e): self.setChecked(not self._checked); self.toggled.emit(self._checked)
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        bg = QColor(self._accent.red(), self._accent.green(), self._accent.blue(), 175) if self._checked else QColor(255, 255, 255, 24)
        bd = QColor(self._accent.red(), self._accent.green(), self._accent.blue(), 230) if self._checked else QColor(255, 255, 255, 55)
        p.setPen(QPen(bd, 1.0)); p.setBrush(bg); p.drawRoundedRect(QRectF(0.8, 0.8, self.width() - 1.6, self.height() - 1.6), 10, 10)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(255, 255, 255, 240)); p.drawEllipse(QRectF(self._thumb_x, 3.0, 16.0, 16.0))


class GlassToggleCard(QWidget):
    toggled = Signal(bool)
    def __init__(self, title: str, hotkey: str = "", checked=False, accent="#38BDF8", height=34, parent=None):
        super().__init__(parent); self._hover = False; self.setFixedHeight(height); self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = QHBoxLayout(self); lay.setContentsMargins(14, 0, 12, 0)
        lbl = QLabel(title); lbl.setStyleSheet("color: rgba(245,248,255,235); font-size: 11px; font-weight: 500; background: transparent;")
        lay.addWidget(lbl); lay.addStretch()
        if hotkey:
            hk = QLabel(hotkey); hk.setStyleSheet("color: rgba(200,215,240,145); font-size: 9.8px; padding: 2px 7px; border-radius: 6px; background: rgba(255,255,255,14);")
            lay.addWidget(hk); lay.addSpacing(8)
        self.sw = GlassToggleSwitch(checked, accent); self.sw.toggled.connect(self.toggled.emit); lay.addWidget(self.sw)
    def setChecked(self, v: bool): self.sw.setChecked(v)
    def enterEvent(self, e): self._hover = True; self.update()
    def leaveEvent(self, e): self._hover = False; self.update()
    def mousePressEvent(self, e): self.sw.setChecked(not self.sw._checked); self.toggled.emit(self.sw._checked)
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(255, 255, 255, 24 if self._hover else 13)); p.setPen(QPen(QColor(255, 255, 255, 50 if self._hover else 26), 1.0)); p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 10, 10)


class GlassSegmentedControl(QWidget):
    changed = Signal(int)
    def __init__(self, items: list[str], index=0, height=36, font_pt=8.5, parent=None):
        super().__init__(parent); self.items, self._idx, self._hover_idx, self._pill_x, self._font_pt = items, index, -1, float(index), font_pt
        self.setFixedHeight(height); self.setMouseTracking(True); self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._anim = QPropertyAnimation(self, b"pill_x", self); self._anim.setDuration(180); self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    def get_pill_x(self): return self._pill_x
    def set_pill_x(self, v): self._pill_x = v; self.update()
    pill_x = Property(float, get_pill_x, set_pill_x)
    def setIndex(self, idx: int):
        if self._idx == idx: return
        self._idx = idx; self._anim.stop(); self._anim.setStartValue(self._pill_x); self._anim.setEndValue(float(idx)); self._anim.start()
    def mouseMoveEvent(self, e): self._hover_idx = int(clamp(e.position().x() // (self.width() / len(self.items)), 0, len(self.items) - 1)); self.update()
    def leaveEvent(self, e): self._hover_idx = -1; self.update()
    def mousePressEvent(self, e): idx = int(clamp(e.position().x() // (self.width() / len(self.items)), 0, len(self.items) - 1)); self.setIndex(idx); self.changed.emit(idx)
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(255, 255, 255, 14)); p.setPen(QPen(QColor(255, 255, 255, 34), 1.0)); p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 12, 12)
        n = len(self.items); seg_w = (self.width() - 6) / n; pr = QRectF(3 + self._pill_x * seg_w, 3, seg_w, self.height() - 6)
        gr = QLinearGradient(pr.topLeft(), pr.bottomRight()); gr.setColorAt(0.0, QColor(56, 189, 248, 175)); gr.setColorAt(1.0, QColor(99, 102, 241, 165))
        p.setBrush(QBrush(gr)); p.setPen(QPen(QColor(255, 255, 255, 95), 1.0)); p.drawRoundedRect(pr, 9, 9); p.setFont(make_font(self._font_pt, QFont.Weight.DemiBold))
        for i, text in enumerate(self.items):
            p.setPen(QColor(255, 255, 255, 250) if i == self._idx else QColor(220, 230, 245, 200 if i == self._hover_idx else 145))
            p.drawText(QRectF(3 + i * seg_w, 0, seg_w, self.height()), Qt.AlignmentFlag.AlignCenter, text)


class GlassActionPill(QWidget):
    clicked = Signal()
    def __init__(self, text: str, primary=False, height=38, parent=None):
        super().__init__(parent); self.text, self.primary, self._hover, self._pressed = text, primary, False, False
        self.setFixedHeight(height); self.setCursor(Qt.CursorShape.PointingHandCursor)
    def setText(self, text: str): self.text = text; self.update()
    def setPrimary(self, primary: bool): self.primary = primary; self.update()
    def setEnabled(self, en: bool):
        super().setEnabled(en)
        if not en: self._hover = self._pressed = False
        self.setCursor(Qt.CursorShape.PointingHandCursor if en else Qt.CursorShape.ArrowCursor); self.update()
    def enterEvent(self, e):
        if self.isEnabled(): self._hover = True; self.update()
    def leaveEvent(self, e): self._hover = self._pressed = False; self.update()
    def mousePressEvent(self, e):
        if self.isEnabled() and e.button() == Qt.MouseButton.LeftButton: self._pressed = True; self.update()
    def mouseReleaseEvent(self, e):
        if not self.isEnabled(): return
        was = self._pressed; self._pressed = False; self.update()
        if was and self.rect().contains(e.position().toPoint()): self.clicked.emit()
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing); r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        if not self.isEnabled(): p.setBrush(QColor(255, 255, 255, 7)); p.setPen(QPen(QColor(255, 255, 255, 16), 1.0)); p.drawRoundedRect(r, 11, 11); p.setPen(QColor(200, 210, 225, 70))
        elif self.primary: p.setBrush(QColor(56, 189, 248, 135 if self._pressed else (195 if self._hover else 160))); p.setPen(QPen(QColor(186, 230, 253, 180), 1.0)); p.drawRoundedRect(r, 11, 11); p.setPen(QColor(255, 255, 255, 248))
        else: p.setBrush(QColor(255, 255, 255, 18 if self._pressed else (38 if self._hover else 20))); p.setPen(QPen(QColor(255, 255, 255, 65 if self._hover else 34), 1.0)); p.drawRoundedRect(r, 11, 11); p.setPen(QColor(255, 255, 255, 242))
        p.setFont(make_font(8.3, QFont.Weight.DemiBold)); p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text)


class CameraGlassViewport(QWidget):
    def __init__(self, cfg: AppConfig, parent=None):
        super().__init__(parent); self.cfg, self.qimg, self.err_text = cfg, None, ""; self.setFixedSize(384, 210); self.setMouseTracking(True)
        self.telem = {"cam_fps": 0, "ai_ms": 0, "face_ok": False, "yaw": 0, "turn": 0, "mouse_mode": 0, "tx": 0, "ty": 0, "stereo_active": False, "stereo_used": 0, "l_trig": 0, "l_grip": 0, "r_trig": 0, "r_grip": 0}
    def update_frame(self, img: QImage, telem: dict): self.err_text = ""; self.qimg = img; self.telem = telem; self.update()
    def show_error(self, msg: str): self.err_text = msg; self.update()
    def mouseMoveEvent(self, e):
        with self.cfg.lock: self.cfg.touch_x, self.cfg.touch_y = clamp((e.position().x() / self.width()) * 2.0 - 1.0, -1.0, 1.0), clamp(1.0 - (e.position().y() / self.height()) * 2.0, -1.0, 1.0)
    def mousePressEvent(self, e):
        self.mouseMoveEvent(e)
        with self.cfg.lock:
            if e.button() == Qt.MouseButton.LeftButton: self.cfg.touch_lmb = True; self.cfg.touch_click_until = time.perf_counter() + 0.12
            elif e.button() == Qt.MouseButton.RightButton: self.cfg.touch_rmb = True
    def mouseReleaseEvent(self, e):
        with self.cfg.lock:
            if e.button() == Qt.MouseButton.LeftButton: self.cfg.touch_lmb = False
            elif e.button() == Qt.MouseButton.RightButton: self.cfg.touch_rmb = False
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height()); clip = QPainterPath(); clip.addRoundedRect(r, 14, 14); p.setClipPath(clip)
        if self.err_text: p.fillRect(r, QColor(35, 14, 20, 190)); p.setPen(QColor(252, 165, 165, 240)); p.setFont(make_font(9.5, QFont.Weight.DemiBold)); p.drawText(r.adjusted(16, 16, -16, -16), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.err_text)
        elif self.qimg is not None: p.drawImage(r, self.qimg)
        else: p.fillRect(r, QColor(15, 20, 32, 160)); p.setPen(QColor(200, 215, 240, 180)); p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Инициализация веб-камеры...")
        if self.telem.get("mouse_mode") == 1:
            p.fillRect(r, QColor(10, 18, 35, 95)); p.setPen(QPen(QColor(56, 189, 248, 55), 1.0)); p.drawLine(self.width() // 2, 0, self.width() // 2, self.height()); p.drawLine(0, self.height() // 2, self.width(), self.height() // 2)
            cx, cy = (self.telem["tx"] + 1.0) * 0.5 * self.width(), (1.0 - self.telem["ty"]) * 0.5 * self.height()
            p.setPen(QPen(QColor(56, 189, 248, 240), 1.8)); p.setBrush(QColor(56, 189, 248, 100)); p.drawEllipse(QRectF(cx - 10, cy - 10, 20, 20)); p.drawLine(int(cx - 15), int(cy), int(cx + 15), int(cy)); p.drawLine(int(cx), int(cy - 15), int(cx), int(cy + 15))
            p.setPen(QColor(220, 240, 255, 220)); p.setFont(make_font(8.5, QFont.Weight.Bold)); p.drawText(QRectF(0, 32, self.width(), 20), Qt.AlignmentFlag.AlignCenter, "ТАЧПАД: ВОДИТЕ МЫШЬЮ ЗДЕСЬ + ЛКМ = КЛИК")
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(10, 14, 24, 155)); p.drawRoundedRect(QRectF(8, 8, 128, 22), 8, 8)
        p.setPen(QColor(56, 189, 248, 245)); p.setFont(make_font(8.0, QFont.Weight.DemiBold)); p.drawText(QRectF(8, 8, 128, 22), Qt.AlignmentFlag.AlignCenter, f"CAM {self.telem['cam_fps']:.0f} FPS • {self.telem['ai_ms']:.0f}ms")
        st_on = self.telem.get("stereo_active", False)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(16, 185, 129, 175) if st_on else QColor(15, 23, 42, 155)); p.drawRoundedRect(QRectF(142, 8, 72, 22), 8, 8)
        p.setPen(QColor(255, 255, 255, 235 if st_on else 160)); p.drawText(QRectF(142, 8, 72, 22), Qt.AlignmentFlag.AlignCenter, f"2-CAM {self.telem.get('stereo_used', 0)}/2" if st_on else "1-CAM")
        face_ok, yaw_v, turn_v = self.telem["face_ok"], self.telem.get("yaw", 0.0), self.telem.get("turn", 0.0)
        head_txt = "<< TURN" if turn_v < -0.1 else ("TURN >>" if turn_v > 0.1 else (f"HEAD {yaw_v:+.0f}°" if face_ok else "NO FACE"))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(245, 158, 11, 195) if abs(turn_v) > 0.1 else (QColor(16, 185, 129, 165) if face_ok else QColor(239, 68, 68, 165)))
        p.drawRoundedRect(QRectF(self.width() - 96, 8, 88, 22), 8, 8); p.setPen(QColor(255, 255, 255, 245)); p.drawText(QRectF(self.width() - 96, 8, 88, 22), Qt.AlignmentFlag.AlignCenter, head_txt)
        for x, lbl, tr, gr, col in ((8, "L", self.telem["l_trig"], self.telem["l_grip"], QColor(251, 191, 36)), (self.width() - 126, "R", self.telem["r_trig"], self.telem["r_grip"], QColor(52, 211, 153))):
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(10, 14, 24, 155)); p.drawRoundedRect(QRectF(x, self.height() - 30, 118, 22), 7, 7)
            p.setPen(QColor(255, 255, 255, 230)); p.setFont(make_font(8.0, QFont.Weight.Bold)); p.drawText(QRectF(x + 6, self.height() - 30, 20, 22), Qt.AlignmentFlag.AlignVCenter, lbl)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(255, 255, 255, 35)); p.drawRoundedRect(QRectF(x + 26, self.height() - 24, 82, 4), 2, 2); p.drawRoundedRect(QRectF(x + 26, self.height() - 16, 82, 4), 2, 2)
            p.setBrush(col); p.drawRoundedRect(QRectF(x + 26, self.height() - 24, 82 * tr, 4), 2, 2); p.setBrush(QColor(167, 139, 250)); p.drawRoundedRect(QRectF(x + 26, self.height() - 16, 82 * gr, 4), 2, 2)
        p.setClipping(False); p.setPen(QPen(QColor(255, 255, 255, 65), 1.2)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawRoundedRect(QRectF(0.6, 0.6, self.width() - 1.2, self.height() - 1.2), 14, 14)


class PhoneGlassPreview(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent); self.setFixedSize(384, 132); self.qimg = None; self.info = {"connected": False, "fps": 0.0, "hands": 0, "w": 0, "h": 0}
    def update_preview(self, img: QImage, info: dict): self.qimg = img; self.info = info; self.update()
    def set_disconnected(self): self.info["connected"] = False; self.qimg = None; self.update()
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing); r = QRectF(0, 0, self.width(), self.height()); clip = QPainterPath(); clip.addRoundedRect(r, 12, 12); p.setClipPath(clip)
        if self.qimg is not None:
            p.drawImage(r, self.qimg); p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(10, 14, 24, 165)); p.drawRoundedRect(QRectF(8, 8, 178, 22), 8, 8)
            p.setPen(QColor(52, 211, 153, 245)); p.setFont(make_font(8.0, QFont.Weight.DemiBold)); p.drawText(QRectF(8, 8, 178, 22), Qt.AlignmentFlag.AlignCenter, f"CAM2 {self.info['fps']:.0f} FPS • {self.info['w']}x{self.info['h']} • Рук: {self.info['hands']}")
        else: p.fillRect(r, QColor(15, 20, 32, 150)); p.setPen(QColor(200, 215, 240, 160)); p.setFont(make_font(9.0, QFont.Weight.DemiBold)); p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Ожидание видеопотока 2-й камеры...")
        p.setClipping(False); p.setPen(QPen(QColor(255, 255, 255, 50), 1.0)); p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 12, 12)


def make_slider_card(title: str, mn: int, mx: int, val: int, fmt_fn, on_change):
    card = QWidget(); card.setFixedHeight(48); card.setStyleSheet("QWidget { background: rgba(255,255,255,13); border: 1px solid rgba(255,255,255,26); border-radius: 12px; }")
    lay = QVBoxLayout(card); lay.setContentsMargins(12, 4, 12, 4); lay.setSpacing(2); top = QHBoxLayout()
    lbl = QLabel(title); lbl.setStyleSheet("color: rgba(245,248,255,235); font-size: 11.5px; font-weight: 500; border: none; background: transparent;")
    val_lbl = QLabel(fmt_fn(val)); val_lbl.setStyleSheet("color: #38BDF8; font-size: 11.5px; font-weight: 700; border: none; background: transparent;")
    top.addWidget(lbl); top.addStretch(); top.addWidget(val_lbl)
    sl = QSlider(Qt.Orientation.Horizontal); sl.setRange(mn, mx); sl.setValue(val)
    sl.setStyleSheet("QSlider{border:none;background:transparent} QSlider::groove:horizontal{height:5px;border-radius:2px;background:rgba(255,255,255,35)} QSlider::sub-page:horizontal{border-radius:2px;background:rgba(56,189,248,210)} QSlider::handle:horizontal{width:14px;height:14px;margin:-5px 0;border-radius:7px;background:white}")
    sl.valueChanged.connect(lambda v: (val_lbl.setText(fmt_fn(v)), on_change(v))); lay.addLayout(top); lay.addWidget(sl)
    return card, sl, val_lbl


def describe_mat3(M, is_rot=False) -> str:
    labels = {(1, 0, 0): "Вверх↑", (-1, 0, 0): "Вниз↓", (0, 1, 0): "Влево←", (0, -1, 0): "Вправо→", (0, 0, 1): "Крен↺", (0, 0, -1): "Крен↻"} if is_rot else {(1, 0, 0): "Вправо", (-1, 0, 0): "Влево", (0, 1, 0): "Вверх", (0, -1, 0): "Вниз", (0, 0, -1): "Вперёд", (0, 0, 1): "Назад"}
    return "  |  ".join(f"{ax}→{labels.get(tuple(int(round(v)) for v in M[i]), '?')}" for i, ax in enumerate(["+X", "+Y", "+Z"]))


class JJSGlassWindow(QWidget):
    POS_OPTIONS = [("⬅ Влево", 0, [-1.0, 0.0, 0.0]), ("➡ Вправо", 0, [1.0, 0.0, 0.0]), ("⬆ Вверх", 1, [0.0, 1.0, 0.0]), ("⬇ Вниз", 1, [0.0, -1.0, 0.0]), ("⏬ Вперёд (от себя)", 2, [0.0, 0.0, -1.0]), ("⏫ Назад (к себе)", 2, [0.0, 0.0, 1.0])]
    ROT_OPTIONS = [("⬆ Нос/Луч Вверх ↑", 0, [1.0, 0.0, 0.0]), ("⬇ Нос/Луч Вниз ↓", 0, [-1.0, 0.0, 0.0]), ("⬅ Поворот Влево ←", 1, [0.0, 1.0, 0.0]), ("➡ Поворот Вправо →", 1, [0.0, -1.0, 0.0]), ("↺ Крен (верх влево)", 2, [0.0, 0.0, 1.0]), ("↻ Крен (верх вправо)", 2, [0.0, 0.0, -1.0])]
    HEAD_OPTIONS = [("⬅ Взгляд Влево ←", 1, [0.0, 1.0, 0.0]), ("➡ Взгляд Вправо →", 1, [0.0, -1.0, 0.0]), ("⬆ Взгляд Вверх ↑", 0, [1.0, 0.0, 0.0]), ("⬇ Взгляд Вниз ↓", 0, [-1.0, 0.0, 0.0]), ("↺ Крен влево", 2, [0.0, 0.0, 1.0]), ("↻ Крен вправо", 2, [0.0, 0.0, -1.0])]
    adb_msg_signal = Signal(str, str)

    def __init__(self, cfg: AppConfig):
        super().__init__()
        self.cfg, self._drag_pos, self._hand_edit_mode, self._adb_busy = cfg, None, 0, False
        self._calib_pos_rows, self._calib_rot_rows, self._calib_head_rows = [None, None, None], [None, None, None], [None, None]
        self.all_ips = get_all_local_ips()
        self.bridge = PhoneBridgeServer(self.all_ips, PHONE_HTTPS_PORT, PHONE_HTTP_PORT); self.bridge.start()

        self.setFixedWidth(416); self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | (Qt.WindowType.WindowStaysOnTopHint if cfg.pinned else Qt.WindowType.Widget))
        self.setWindowTitle("JJS VR • Glass Control v21")
        if cfg.win_x >= 0 and cfg.win_y >= 0: self.move(cfg.win_x, cfg.win_y)

        root = QVBoxLayout(self); root.setContentsMargins(16, 12, 16, 14); root.setSpacing(8)
        top = QHBoxLayout()
        self.dot = QLabel("●"); self.dot.setStyleSheet("color: #34D399; font-size: 11px; background: transparent;")
        title = QLabel("JJS VR  •  GLASS HUD v21"); title.setStyleSheet("color: rgba(248,250,255,245); font-size: 11.5px; font-weight: 700; letter-spacing: 0.5px; background: transparent;")
        self.pin_pill = GlassActionPill("📌 Поверх" if cfg.pinned else "📌 Обычн.", height=28); self.pin_pill.setFixedWidth(74); self.pin_pill.clicked.connect(self.toggle_pin)
        min_pill = GlassActionPill("—", height=28); min_pill.setFixedWidth(28); min_pill.clicked.connect(self.showMinimized)
        cls_pill = GlassActionPill("✕", height=28); cls_pill.setFixedWidth(28); cls_pill.clicked.connect(self.close)
        top.addWidget(self.dot); top.addSpacing(4); top.addWidget(title); top.addStretch(); top.addWidget(self.pin_pill); top.addSpacing(4); top.addWidget(min_pill); top.addSpacing(4); top.addWidget(cls_pill)
        root.addLayout(top)

        self.tabs = GlassSegmentedControl(["🎮 Глав.", "🎯 Оси", "🧭 Руки", "⚙ Настр.", "📱 2-Кам"], index=0, height=34, font_pt=7.9)
        self.stack = QStackedWidget(); self.tabs.changed.connect(self.stack.setCurrentIndex); root.addWidget(self.tabs); root.addWidget(self.stack)

        # === ВКЛАДКА 1: ГЛАВНАЯ ===
        p1 = QWidget(); l1 = QVBoxLayout(p1); l1.setContentsMargins(0, 2, 0, 0); l1.setSpacing(7)
        self.viewport = CameraGlassViewport(cfg); l1.addWidget(self.viewport, alignment=Qt.AlignmentFlag.AlignCenter)
        self.seg_mode = GlassSegmentedControl(["🎥 Вебка", "🎯 Луч-Тачпад", "🖱 Луч-Экран"], index=cfg.mouse_mode)
        self.seg_mode.changed.connect(lambda idx: self._set_and_save("mouse_mode", idx)); l1.addWidget(self.seg_mode)
        c_lpitch, self.sl_lpitch, _ = make_slider_card("Наклон луча мыши (Pitch — для меню)", -90, 90, int(cfg.laser_pitch_deg), lambda v: f"{v:+d}°", lambda v: self._set_and_save("laser_pitch_deg", float(v)))
        c_sticky, self.sl_sticky, _ = make_slider_card("Высота стика луча (Y)", -65, 35, int(round(cfg.stick_y_offset * 100)), lambda v: f"{v/100:+.2f}м", lambda v: self._set_and_save("stick_y_offset", v / 100.0))
        l1.addWidget(c_lpitch); l1.addWidget(c_sticky)
        dock1 = QHBoxLayout(); b_cal = GlassActionPill("🎯 Калибр. Игры", primary=True); b_2c = GlassActionPill("📱 2-я Камера"); b_q = GlassActionPill("⚡ Центр (F8)")
        b_cal.clicked.connect(lambda: self._switch_tab(1)); b_2c.clicked.connect(lambda: self._switch_tab(4)); b_q.clicked.connect(lambda: self._set_cfg("req_quick_center", True))
        dock1.addWidget(b_cal, 3); dock1.addWidget(b_2c, 3); dock1.addWidget(b_q, 2); l1.addLayout(dock1)
        dock2 = QHBoxLayout(); b_cam = GlassActionPill("⚙ Камера (F4)"); self.btn_pause = GlassActionPill("⏸ Пауза (F10)")
        b_cam.clicked.connect(lambda: self._set_cfg("req_cam_dialog", True)); self.btn_pause.clicked.connect(self.on_pause_clicked)
        dock2.addWidget(b_cam); dock2.addWidget(self.btn_pause); l1.addLayout(dock2); l1.addStretch(); self.stack.addWidget(p1)

        # === ВКЛАДКА 2: КАЛИБРОВКА (1..8) ===
        p_cal = QWidget(); l_cal = QVBoxLayout(p_cal); l_cal.setContentsMargins(0, 2, 0, 0); l_cal.setSpacing(7)
        cal_info = QWidget(); cal_info.setStyleSheet("QWidget { background: rgba(56,189,248,22); border: 1px solid rgba(56,189,248,70); border-radius: 12px; }")
        ci_lay = QVBoxLayout(cal_info); ci_lay.setContentsMargins(12, 8, 12, 8); ci_lay.setSpacing(3)
        self.lbl_cal_title = QLabel(); self.lbl_cal_title.setStyleSheet("color: #7DD3FC; font-size: 12px; font-weight: 700; border: none; background: transparent;")
        self.lbl_cal_desc = QLabel(); self.lbl_cal_desc.setWordWrap(True); self.lbl_cal_desc.setStyleSheet("color: rgba(240,246,255,225); font-size: 10.8px; border: none; background: transparent;")
        ci_lay.addWidget(self.lbl_cal_title); ci_lay.addWidget(self.lbl_cal_desc); l_cal.addWidget(cal_info)
        cal_ctrl = QHBoxLayout(); self.btn_cal_start = GlassActionPill("▶ Полная калибр. (1–8)", primary=True, height=36); self.btn_cal_head = GlassActionPill("👤 Голова (7–8)", height=36)
        self.btn_cal_start.clicked.connect(self._on_calib_start_cancel); self.btn_cal_head.clicked.connect(self._on_calib_head_only)
        cal_ctrl.addWidget(self.btn_cal_start, 3); cal_ctrl.addWidget(self.btn_cal_head, 2); l_cal.addLayout(cal_ctrl)
        grid = QGridLayout(); grid.setSpacing(6); self.cal_dir_btns = []
        for idx in range(6):
            btn = GlassActionPill("", height=38); btn.clicked.connect(lambda i=idx: self._on_calib_answer(i)); grid.addWidget(btn, idx // 2, idx % 2); self.cal_dir_btns.append(btn)
        l_cal.addLayout(grid)
        mat_card = QWidget(); mat_card.setStyleSheet("QWidget { background: rgba(255,255,255,11); border: 1px solid rgba(255,255,255,24); border-radius: 12px; }")
        ml = QVBoxLayout(mat_card); ml.setContentsMargins(11, 7, 11, 7); ml.setSpacing(2)
        mh = QLabel("Активные оси (SteamVR → Roblox):"); mh.setStyleSheet("color: rgba(200,215,240,165); font-size: 10px; font-weight: 600; border: none; background: transparent;")
        self.lbl_cal_mat_pos = QLabel(); self.lbl_cal_mat_pos.setStyleSheet("color: #34D399; font-size: 10px; font-weight: 600; border: none; background: transparent;")
        self.lbl_cal_mat_rot = QLabel(); self.lbl_cal_mat_rot.setStyleSheet("color: #FBBF24; font-size: 10px; font-weight: 600; border: none; background: transparent;")
        self.lbl_cal_mat_head = QLabel(); self.lbl_cal_mat_head.setStyleSheet("color: #7DD3FC; font-size: 10px; font-weight: 600; border: none; background: transparent;")
        ml.addWidget(mh); ml.addWidget(self.lbl_cal_mat_pos); ml.addWidget(self.lbl_cal_mat_rot); ml.addWidget(self.lbl_cal_mat_head); l_cal.addWidget(mat_card)
        cal_bot = QHBoxLayout(); self.btn_cal_rot = GlassActionPill("↻ Руки (4–6)", height=36); self.btn_cal_back = GlassActionPill("← Назад", height=36); b_cr = GlassActionPill("↺ Сброс (I)", height=36)
        self.btn_cal_rot.clicked.connect(self._on_calib_rot_only); self.btn_cal_back.clicked.connect(self._on_calib_back); b_cr.clicked.connect(self._on_calib_reset_matrices)
        cal_bot.addWidget(self.btn_cal_rot); cal_bot.addWidget(self.btn_cal_back); cal_bot.addWidget(b_cr); l_cal.addLayout(cal_bot); l_cal.addStretch(); self.stack.addWidget(p_cal)
        self._refresh_calib_ui()

        # === ВКЛАДКА 3: ОСИ И РУКИ ===
        p2 = QWidget(); l2 = QVBoxLayout(p2); l2.setContentsMargins(0, 2, 0, 0); l2.setSpacing(5)
        self.seg_hand_edit = GlassSegmentedControl(["Обе (зерк.)", "Только Левая", "Только Правая"], index=0, height=32, font_pt=8.2)
        self.seg_hand_edit.changed.connect(self._on_hand_edit_mode_changed); l2.addWidget(self.seg_hand_edit)
        c_hp, self.sl_hpitch, self.lbl_hpitch_val = make_slider_card("Базовый наклон кулака (Pitch)", -180, 180, int(cfg.left_base_pitch), lambda v: f"{v:+d}°", self._on_hand_pitch_changed)
        c_hr, self.sl_hroll, self.lbl_hroll_val = make_slider_card("Базовый крен кулака (Roll)", -180, 180, int(cfg.left_base_roll), lambda v: f"{v:+d}°", self._on_hand_roll_changed)
        l2.addWidget(c_hp); l2.addWidget(c_hr)
        self.sw_irp = GlassToggleCard("Инверсия Pitch правой (динамика)", "", cfg.inv_right_pitch, "#34D399", 33)
        self.sw_irr = GlassToggleCard("Инверсия Roll правой (динамика)", "", cfg.inv_right_roll, "#34D399", 33)
        self.sw_flip = GlassToggleCard("Переворот камеры (180° Roll)", "F6", cfg.flip_180, "#38BDF8", 33)
        self.sw_lock = GlassToggleCard("Зафиксировать голову (для меню)", "F7", cfg.head_locked, "#FBBF24", 33)
        self.sw_swap = GlassToggleCard("Поменять Левую ↔ Правую руку", "", cfg.swap_hands, "#38BDF8", 33)
        self.sw_mir = GlassToggleCard("Отзеркалить картинку превью", "", cfg.mirror_preview, "#38BDF8", 33)
        self.sw_iyaw = GlassToggleCard("Инверсия взгляда Влево ↔ Вправо", "F2", cfg.inv_yaw, "#A78BFA", 33)
        self.sw_ipitch = GlassToggleCard("Инверсия взгляда Вверх ↕ Вниз", "F3", cfg.inv_pitch, "#A78BFA", 33)
        for sw, attr in ((self.sw_irp, "inv_right_pitch"), (self.sw_irr, "inv_right_roll"), (self.sw_flip, "flip_180"), (self.sw_lock, "head_locked"), (self.sw_swap, "swap_hands"), (self.sw_mir, "mirror_preview"), (self.sw_iyaw, "inv_yaw"), (self.sw_ipitch, "inv_pitch")):
            sw.toggled.connect(lambda v, a=attr: self._set_and_save(a, v)); l2.addWidget(sw)
        l2.addStretch(); self.stack.addWidget(p2)

        # === ВКЛАДКА 4: НАСТРОЙКИ + ЖЕСТЫ ===
        p3 = QWidget(); l3 = QVBoxLayout(p3); l3.setContentsMargins(0, 2, 0, 0); l3.setSpacing(6)
        self.sw_auto = GlassToggleCard("Непрерывный поворот 360° за краем", "F9", cfg.head_autoturn, "#34D399", 34)
        self.sw_auto.toggled.connect(lambda v: self._set_and_save("head_autoturn", v)); l3.addWidget(self.sw_auto)
        self.seg_tmethod = GlassSegmentedControl(["Поворот: Плавный 90Hz", "Поворот: Стик игры"], index=cfg.turn_method, height=34)
        self.seg_tmethod.changed.connect(lambda idx: self._set_and_save("turn_method", idx)); l3.addWidget(self.seg_tmethod)
        c_deg, self.sl_deg, _ = make_slider_card("Порог угла автоповорота", 8, 35, int(cfg.autoturn_deg), lambda v: f"{v}°", lambda v: self._set_and_save("autoturn_deg", float(v)))
        c_spd, self.sl_spd, _ = make_slider_card("Скорость поворота 360°", 30, 180, int(cfg.autoturn_speed_deg), lambda v: f"{v}°/с", lambda v: self._set_and_save("autoturn_speed_deg", float(v)))
        c_scl, self.sl_scl, _ = make_slider_card("Размах движения рук", 100, 350, int(cfg.hand_scale * 100), lambda v: f"{v/100:.2f}x", lambda v: self._set_and_save("hand_scale", v / 100.0))
        c_smt, self.sl_smt, _ = make_slider_card("Отклик / Резкость", 6, 32, int(cfg.smooth_cutoff * 10), lambda v: f"{v/10:.1f}", lambda v: self._set_and_save("smooth_cutoff", v / 10.0))
        for c in (c_deg, c_spd, c_scl, c_smt): l3.addWidget(c)
        self.sw_exp = GlassToggleCard("Турбо-выдержка камеры (FPS)", "F5", cfg.fast_exp, "#FB7185", 34)
        self.sw_exp.toggled.connect(self.on_exp_toggled); l3.addWidget(self.sw_exp)
        g_card = QLabel("Мульти-жесты (✌️ 2 пальца / 🤘 рожки):\n• Лев ✌️ внутрь: Вперёд (+стрейф)  |  внешне: Вверх/Прыжок\n• Прав ✌️ внутрь: Назад (+поворот) |  внешне: Вниз/B\n• Лев 🤘: Спринт (+прыжок внешне) | Прав 🤘: Поворот / B")
        g_card.setStyleSheet("color: rgba(215,230,250,190); font-size: 9.8px; padding: 6px 10px; background: rgba(255,255,255,10); border: 1px solid rgba(255,255,255,22); border-radius: 10px;")
        l3.addWidget(g_card)
        b_rst = GlassActionPill("↺ Сбросить все настройки", height=34); b_rst.clicked.connect(self.on_reset_defaults); l3.addWidget(b_rst); l3.addStretch(); self.stack.addWidget(p3)

        # === ВКЛАДКА 5: 2-Я КАМЕРА ===
        p_c2 = QWidget(); l_c2 = QVBoxLayout(p_c2); l_c2.setContentsMargins(0, 2, 0, 0); l_c2.setSpacing(6)
        uc = QWidget(); uc.setStyleSheet("QWidget { background: rgba(56,189,248,18); border: 1px solid rgba(56,189,248,60); border-radius: 12px; }")
        ul = QVBoxLayout(uc); ul.setContentsMargins(10, 7, 10, 7); ul.setSpacing(3)
        ut = QHBoxLayout()
        self.lbl_phone_url = QLabel(); self.lbl_phone_url.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_phone_url.setStyleSheet("color: #7DD3FC; font-size: 10.8px; font-weight: 700; border: none; background: transparent;")
        self.btn_next_ip = GlassActionPill(f"IP 1/{len(self.all_ips)}", height=25); self.btn_next_ip.setFixedWidth(56); self.btn_next_ip.clicked.connect(self._on_next_ip)
        b_rescan = GlassActionPill("⟳", height=25); b_rescan.setFixedWidth(28); b_rescan.clicked.connect(self._on_rescan_ips)
        b_cp = GlassActionPill("📋", height=25); b_cp.setFixedWidth(28); b_cp.clicked.connect(self._on_copy_url)
        ut.addWidget(self.lbl_phone_url); ut.addStretch(); ut.addWidget(self.btn_next_ip); ut.addSpacing(3); ut.addWidget(b_rescan); ut.addSpacing(3); ut.addWidget(b_cp)
        self.lbl_phone_net = QLabel(); self.lbl_phone_net.setStyleSheet("color: rgba(220,235,255,185); font-size: 9.6px; border: none; background: transparent;")
        self.lbl_phone_stat = QLabel("⚪ Ожидание телефона..."); self.lbl_phone_stat.setWordWrap(True)
        self.lbl_phone_stat.setStyleSheet("color: #FBBF24; font-size: 10.3px; font-weight: 600; border: none; background: transparent;")
        ul.addLayout(ut); ul.addWidget(self.lbl_phone_net); ul.addWidget(self.lbl_phone_stat); l_c2.addWidget(uc); self._refresh_url_labels(0, "")

        net_btns = QHBoxLayout()
        b_fw = GlassActionPill("🛡 Firewall", height=32); b_adb = GlassActionPill("🔌 USB ADB", height=32)
        self.btn_usb_cam = GlassActionPill("📷 USB-Кам", height=32)
        b_fw.clicked.connect(self._on_open_firewall); b_adb.clicked.connect(self._on_try_adb); self.btn_usb_cam.clicked.connect(self._on_cycle_usb_cam)
        net_btns.addWidget(b_fw); net_btns.addWidget(b_adb); net_btns.addWidget(self.btn_usb_cam); l_c2.addLayout(net_btns)

        self.phone_preview = PhoneGlassPreview(); l_c2.addWidget(self.phone_preview, alignment=Qt.AlignmentFlag.AlignCenter)
        self.sw_use_stereo = GlassToggleCard("Использовать 2-ю камеру (3D глубина Z)", "", cfg.use_stereo, "#34D399", 33)
        self.sw_use_stereo.toggled.connect(lambda v: self._set_and_save("use_stereo", v)); l_c2.addWidget(self.sw_use_stereo)
        self.sw_use_srot = GlassToggleCard("Сливать повороты с 2-й камеры (при боке)", "", cfg.use_stereo_rot, "#38BDF8", 33)
        self.sw_use_srot.toggled.connect(lambda v: self._set_and_save("use_stereo_rot", v)); l_c2.addWidget(self.sw_use_srot)

        c2b = QHBoxLayout()
        self.btn_stereo_cal = GlassActionPill("🔗 Калибр. 2 камеры", primary=True, height=36)
        self.btn_stereo_fin = GlassActionPill("✓ Готово", height=36); self.btn_stereo_fin.setEnabled(False)
        b_sr = GlassActionPill("↺ Сброс", height=36)
        self.btn_stereo_cal.clicked.connect(self._on_stereo_cal_toggle); self.btn_stereo_fin.clicked.connect(self._on_stereo_cal_finish); b_sr.clicked.connect(self._on_stereo_reset)
        c2b.addWidget(self.btn_stereo_cal, 3); c2b.addWidget(self.btn_stereo_fin, 2); c2b.addWidget(b_sr, 2); l_c2.addLayout(c2b)
        l_c2.addStretch(); self.stack.addWidget(p_c2)

        self.adb_msg_signal.connect(self._on_adb_msg)
        self.worker = TrackerWorker(self.cfg, self.bridge)
        self.worker.frame_ready.connect(self.viewport.update_frame)
        self.worker.phone_preview_ready.connect(self.phone_preview.update_preview)
        self.worker.stereo_status_ready.connect(self._on_stereo_status)
        self.worker.state_synced.connect(self.sync_from_hotkeys)
        self.worker.error_signal.connect(self.viewport.show_error)
        self.worker.start()

    def _switch_tab(self, idx: int): self.tabs.setIndex(idx); self.stack.setCurrentIndex(idx)

    def _refresh_url_labels(self, hits: int, err: str):
        self.lbl_phone_url.setText(self.bridge.url if not self.bridge.error else f"ERR: {self.bridge.error}")
        self.btn_next_ip.setText(f"IP {self.bridge.ip_idx + 1}/{len(self.all_ips)}")
        self.lbl_phone_net.setText(f"Тест: {self.bridge.http_url}  •  Запросов: {hits}" + (f" | {err}" if err else ""))

    def _on_next_ip(self):
        self.bridge.next_ip()
        with self.bridge.lock: hits, err = self.bridge.http_hits, self.bridge.last_err
        self._refresh_url_labels(hits, err)

    def _on_rescan_ips(self):
        self.all_ips = get_all_local_ips(); self.bridge.refresh_ips(self.all_ips)
        with self.bridge.lock: hits, err = self.bridge.http_hits, self.bridge.last_err
        self._refresh_url_labels(hits, err); self._on_adb_msg("#7DD3FC", f"⟳ Найдены IP: {', '.join(self.all_ips)}")

    def _on_copy_url(self):
        if QApplication.clipboard(): QApplication.clipboard().setText(self.bridge.url)
        self._on_adb_msg("#7DD3FC", f"📋 Скопировано: {self.bridge.url}")

    def _on_open_firewall(self):
        ok = open_windows_firewall((self.bridge.tls_port, self.bridge.http_port))
        if ok: self._on_adb_msg("#34D399", "🛡 Порты 8443/8080 и Python открыты — обновите сайт на телефоне!")
        else: self._on_adb_msg("#FB7185", "⚠ Запрос Firewall отменён (нужно подтвердить окно администратора)")

    def _on_cycle_usb_cam(self):
        with self.cfg.lock:
            cur = self.cfg.usb_cam_idx
            nxt = 1 if cur == -1 else (2 if cur == 1 else -1)
            self.cfg.usb_cam_idx = nxt
        self.btn_usb_cam.setText("📷 Сайт/WiFi" if nxt >= 1 else "📷 USB-Кам")
        self.btn_usb_cam.setPrimary(nxt >= 1)
        if nxt >= 1: self._on_adb_msg("#7DD3FC", f"📷 Поиск USB-камеры #{nxt} (DroidCam / Iriun / 2-я вебка)...")
        else: self.phone_preview.set_disconnected(); self._on_adb_msg("#94A3B8", "🌐 Возврат на сайт с телефона")

    def _on_adb_msg(self, color: str, msg: str):
        self.lbl_phone_stat.setStyleSheet(f"color: {color}; font-size: 10.3px; font-weight: 600; border: none; background: transparent;")
        self.lbl_phone_stat.setText(msg)

    def _on_try_adb(self):
        if self._adb_busy: return
        self._adb_busy = True
        self._on_adb_msg("#7DD3FC", "🔌 Проверка ADB (если нет — скачаю Google platform-tools ~6МБ)...")

        def worker_adb():
            try:
                adb = find_or_install_adb(); cwd = str(adb.parent)
                out = subprocess.check_output([str(adb), "devices"], cwd=cwd, creationflags=0x08000000, timeout=8).decode("utf-8", errors="ignore")
                lines = [ln.strip() for ln in out.splitlines()[1:] if ln.strip()]
                if not lines:
                    self.adb_msg_signal.emit("#FB7185", "⚠ Телефон не виден по ADB! Включите «Отладка по USB» на Android (или «USB-модем» + ⟳).")
                    return
                if any("unauthorized" in ln for ln in lines):
                    self.adb_msg_signal.emit("#FBBF24", "📱 Посмотрите на экран телефона, нажмите «Разрешить отладку по USB» и жмите 🔌 снова!")
                    return
                subprocess.check_call([str(adb), "reverse", f"tcp:{self.bridge.http_port}", f"tcp:{self.bridge.http_port}"], cwd=cwd, creationflags=0x08000000, timeout=5)
                subprocess.check_call([str(adb), "reverse", f"tcp:{self.bridge.tls_port}", f"tcp:{self.bridge.tls_port}"], cwd=cwd, creationflags=0x08000000, timeout=5)
                url_usb = f"http://127.0.0.1:{self.bridge.http_port}"
                subprocess.call([str(adb), "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url_usb], cwd=cwd, creationflags=0x08000000, timeout=5)
                self.adb_msg_signal.emit("#34D399", f"🔌 USB ADB OK! Открыл на телефоне: {url_usb} → жмите «Запустить камеру»!")
            except Exception as e:
                self.adb_msg_signal.emit("#FB7185", f"⚠ Ошибка ADB: {str(e)[:70]}")
            finally:
                self._adb_busy = False

        threading.Thread(target=worker_adb, daemon=True).start()

    def _on_stereo_cal_toggle(self):
        with self.cfg.lock: self.cfg.stereo_calib_active = not self.cfg.stereo_calib_active; act = self.cfg.stereo_calib_active
        self.btn_stereo_fin.setEnabled(False)
        if not act: self.btn_stereo_cal.setText("🔗 Калибр. 2 камеры")

    def _on_stereo_cal_finish(self):
        with self.cfg.lock: self.cfg.stereo_calib_finish_now = True

    def _on_stereo_reset(self):
        with self.cfg.lock:
            self.cfg.stereo_calib_active = self.cfg.stereo_calibrated = False
            self.cfg.stereo_R_AB, self.cfg.stereo_t_AB, self.cfg.stereo_phone_f, self.cfg.stereo_info = json.loads(json.dumps(I3)), [0.45, 0.0, 0.0], 0.80, ""
        self.cfg.save(); self._on_adb_msg("#94A3B8", "↺ Стерео-калибровка сброшена")

    def _on_stereo_status(self, st: dict):
        if st.get("calib_done"):
            self.btn_stereo_cal.setText("🔗 Калибр. 2 камеры"); self.btn_stereo_fin.setEnabled(False)
            self._on_adb_msg("#34D399" if st.get("ok") else "#FB7185", ("✅ " if st.get("ok") else "⚠ ") + st.get("info", ""))
            return
        self._refresh_url_labels(st.get("http_hits", 0), st.get("err", ""))
        if self._adb_busy: return
        alive, fps, cal_act, samp = st.get("phone_alive", False), st.get("phone_fps", 0.0), st.get("calib_active", False), st.get("samples", 0)
        if not alive: self.phone_preview.set_disconnected()
        self.btn_stereo_fin.setEnabled(cal_act and samp >= 20)
        if cal_act:
            self.btn_stereo_cal.setText(f"⏹ Стоп ({samp}/65)")
            self._on_adb_msg("#7DD3FC", f"🔄 Плавно водите 1 открытой рукой перед 2 камерами: {samp}/65")
        else:
            self.btn_stereo_cal.setText("🔗 Калибр. 2 камеры")
            with self.cfg.lock: cal_ok, info_txt = self.cfg.stereo_calibrated, self.cfg.stereo_info
            if alive and cal_ok: self._on_adb_msg("#34D399", f"🟢 Стерео активно ({fps:.0f} FPS) • {info_txt}")
            elif alive: self._on_adb_msg("#FBBF24", f"🟡 Камера 2 подключена ({fps:.0f} FPS) — нажмите «Калибр. 2 камеры»")

    def _on_hand_edit_mode_changed(self, idx: int):
        self._hand_edit_mode = idx
        with self.cfg.lock: pv, rv = (int(self.cfg.right_base_pitch), int(self.cfg.right_base_roll)) if idx == 2 else (int(self.cfg.left_base_pitch), int(self.cfg.left_base_roll))
        self.sl_hpitch.blockSignals(True); self.sl_hroll.blockSignals(True); self.sl_hpitch.setValue(pv); self.sl_hroll.setValue(rv); self.lbl_hpitch_val.setText(f"{pv:+d}°"); self.lbl_hroll_val.setText(f"{rv:+d}°"); self.sl_hpitch.blockSignals(False); self.sl_hroll.blockSignals(False)

    def _on_hand_pitch_changed(self, v: int):
        with self.cfg.lock:
            if self._hand_edit_mode in (0, 1): self.cfg.left_base_pitch = float(v)
            if self._hand_edit_mode in (0, 2): self.cfg.right_base_pitch = float(v)
        self.cfg.save()

    def _on_hand_roll_changed(self, v: int):
        with self.cfg.lock:
            if self._hand_edit_mode == 0: self.cfg.left_base_roll, self.cfg.right_base_roll = float(v), float(-v)
            elif self._hand_edit_mode == 1: self.cfg.left_base_roll = float(v)
            else: self.cfg.right_base_roll = float(v)
        self.cfg.save()

    def _on_calib_start_cancel(self):
        with self.cfg.lock:
            if self.cfg.game_calib_step == 0: self._calib_pos_rows, self._calib_rot_rows, self._calib_head_rows = [None, None, None], [None, None, None], [None, None]; self.cfg.game_calib_step = 1
            else: self.cfg.game_calib_step = 0
        self._refresh_calib_ui()

    def _on_calib_rot_only(self):
        with self.cfg.lock: self._calib_rot_rows = [None, None, None]; self.cfg.game_calib_step = 4
        self._refresh_calib_ui()
    def _on_calib_head_only(self):
        with self.cfg.lock: self._calib_head_rows = [None, None]; self.cfg.game_calib_step = 7
        self._refresh_calib_ui()

    def _on_calib_back(self):
        with self.cfg.lock:
            st = self.cfg.game_calib_step
            if st > 1:
                ns = st - 1
                if ns <= 3: self._calib_pos_rows[ns - 1] = None
                elif ns <= 6: self._calib_rot_rows[ns - 4] = None
                else: self._calib_head_rows[ns - 7] = None
                self.cfg.game_calib_step = ns
        self._refresh_calib_ui()

    def _on_calib_reset_matrices(self):
        with self.cfg.lock:
            self.cfg.M_game_pos, self.cfg.M_game_rot, self.cfg.M_head_rot = json.loads(json.dumps(I3)), json.loads(json.dumps(I3)), json.loads(json.dumps(I3))
            self.cfg.game_calib_step = 0; self._calib_pos_rows, self._calib_rot_rows, self._calib_head_rows = [None, None, None], [None, None, None], [None, None]
        self.cfg.save(); self._refresh_calib_ui()

    def _on_calib_answer(self, btn_idx: int):
        saved_now = reset_head_inv = False
        with self.cfg.lock:
            step = self.cfg.game_calib_step
            if step == 0: return
            if step in (1, 2, 3):
                self._calib_pos_rows[step - 1] = self.POS_OPTIONS[btn_idx][2][:]
                if step < 3: self.cfg.game_calib_step = step + 1
                else: self.cfg.M_game_pos = [r[:] for r in self._calib_pos_rows]; self.cfg.game_calib_step = 4; saved_now = True
            elif step in (4, 5, 6):
                self._calib_rot_rows[step - 4] = self.ROT_OPTIONS[btn_idx][2][:]
                if step < 6: self.cfg.game_calib_step = step + 1
                else: self.cfg.M_game_rot = [r[:] for r in self._calib_rot_rows]; self.cfg.game_calib_step = 7; saved_now = True
            elif step in (7, 8):
                self._calib_head_rows[step - 7] = self.HEAD_OPTIONS[btn_idx][2][:]
                if step == 7: self.cfg.game_calib_step = 8
                else:
                    ry, rx = self._calib_head_rows[0], self._calib_head_rows[1]
                    self.cfg.M_head_rot = [rx[:], ry[:], np.cross(np.array(rx, dtype=np.float64), np.array(ry, dtype=np.float64)).tolist()]
                    self.cfg.inv_yaw = self.cfg.inv_pitch = False; self.cfg.game_calib_step = 0; saved_now = reset_head_inv = True
        if reset_head_inv: self.sw_iyaw.setChecked(False); self.sw_ipitch.setChecked(False)
        if saved_now: self.cfg.save(); threading.Thread(target=winsound.Beep, args=(1200, 180), daemon=True).start()
        else: threading.Thread(target=winsound.Beep, args=(820, 90), daemon=True).start()
        self._refresh_calib_ui()

    def _refresh_calib_ui(self):
        with self.cfg.lock: step, mp_m, mr_m, mh_m = self.cfg.game_calib_step, self.cfg.M_game_pos, self.cfg.M_game_rot, self.cfg.M_head_rot
        self.lbl_cal_mat_pos.setText("Позиция: " + describe_mat3(mp_m, False))
        self.lbl_cal_mat_rot.setText("Кисти:    " + describe_mat3(mr_m, True))
        self.lbl_cal_mat_head.setText("Голова:  " + describe_mat3(mh_m, True))
        if step == 0:
            self.lbl_cal_title.setText("Калибровка осей и камеры по Roblox"); self.lbl_cal_desc.setText("1–3: позиция рук, 4–6: поворот кистей/луча, 7–8: камера головы.")
            self.btn_cal_start.setText("▶ Полная калибр. (1–8)"); self.btn_cal_start.setPrimary(True); self.btn_cal_head.setEnabled(True); self.btn_cal_rot.setEnabled(True); self.btn_cal_back.setEnabled(False)
            for i, b in enumerate(self.cal_dir_btns): b.setText(self.POS_OPTIONS[i][0]); b.setEnabled(False)
            return
        self.btn_cal_start.setText("⏹ Отмена"); self.btn_cal_start.setPrimary(False); self.btn_cal_head.setEnabled(False); self.btn_cal_rot.setEnabled(False); self.btn_cal_back.setEnabled(step > 1)
        if step in (1, 2, 3):
            self.lbl_cal_title.setText(f"ШАГ {step}/8 • ПОЗИЦИЯ РУК ({('+X','+Y','+Z')[step-1]})"); self.lbl_cal_desc.setText("Смотрите в Roblox: куда плавно уезжают руки от центра?")
            used = {max(range(3), key=lambda k: abs(r[k])) for r in self._calib_pos_rows[:step - 1] if r is not None}
            for i, (lbl, ax, _) in enumerate(self.POS_OPTIONS): self.cal_dir_btns[i].setText(lbl); self.cal_dir_btns[i].setEnabled(ax not in used)
        elif step in (4, 5, 6):
            self.lbl_cal_title.setText(f"ШАГ {step}/8 • ПОВОРОТ КИСТИ/ЛУЧА ({('+X','+Y','+Z')[step-4]})"); self.lbl_cal_desc.setText("Смотрите на кончик пальцев/луч: вверх-вниз, влево-вправо или креном?")
            used = {max(range(3), key=lambda k: abs(r[k])) for r in self._calib_rot_rows[:step - 4] if r is not None}
            for i, (lbl, ax, _) in enumerate(self.ROT_OPTIONS): self.cal_dir_btns[i].setText(lbl); self.cal_dir_btns[i].setEnabled(ax not in used)
        else:
            self.lbl_cal_title.setText(f"ШАГ {step}/8 • КАМЕРА ГОЛОВЫ ({'+Y' if step == 7 else '+X'})"); self.lbl_cal_desc.setText("Смотрите в Roblox: куда поворачивается ВЗГЛЯД КАМЕРЫ?")
            used = {max(range(3), key=lambda k: abs(self._calib_head_rows[0][k]))} if (step == 8 and self._calib_head_rows[0] is not None) else set()
            for i, (lbl, ax, _) in enumerate(self.HEAD_OPTIONS): self.cal_dir_btns[i].setText(lbl); self.cal_dir_btns[i].setEnabled(ax not in used)

    def showEvent(self, e): super().showEvent(e); enable_native_acrylic_glass(int(self.winId()))

    def toggle_pin(self):
        with self.cfg.lock: self.cfg.pinned = not self.cfg.pinned; pin = self.cfg.pinned
        self.pin_pill.setText("📌 Поверх" if pin else "📌 Обычн.")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | (Qt.WindowType.WindowStaysOnTopHint if pin else Qt.WindowType.Widget))
        self.show(); enable_native_acrylic_glass(int(self.winId())); self.cfg.save()

    def _set_cfg(self, attr: str, val):
        with self.cfg.lock: setattr(self.cfg, attr, val)

    def _set_and_save(self, attr: str, val): self._set_cfg(attr, val); self.cfg.save()

    def _update_pause_visual(self, paused: bool):
        self.btn_pause.setText("▶ Продолжить (F10)" if paused else "⏸ Пауза (F10)"); self.btn_pause.setPrimary(paused)
        self.dot.setStyleSheet(f"color: {'#F59E0B' if paused else '#34D399'}; font-size: 11px; background: transparent;")

    def on_exp_toggled(self, val: bool):
        with self.cfg.lock: self.cfg.fast_exp, self.cfg.req_apply_exp = val, True
        self.cfg.save()

    def on_pause_clicked(self):
        with self.cfg.lock: self.cfg.paused = not self.cfg.paused; p = self.cfg.paused
        self._update_pause_visual(p)

    def on_reset_defaults(self):
        self.cfg.reset_defaults(); self.seg_mode.setIndex(self.cfg.mouse_mode); self.seg_tmethod.setIndex(self.cfg.turn_method)
        for sw, v in ((self.sw_irp, self.cfg.inv_right_pitch), (self.sw_irr, self.cfg.inv_right_roll), (self.sw_flip, self.cfg.flip_180), (self.sw_lock, self.cfg.head_locked), (self.sw_swap, self.cfg.swap_hands), (self.sw_mir, self.cfg.mirror_preview), (self.sw_iyaw, self.cfg.inv_yaw), (self.sw_ipitch, self.cfg.inv_pitch), (self.sw_auto, self.cfg.head_autoturn), (self.sw_exp, self.cfg.fast_exp), (self.sw_use_stereo, self.cfg.use_stereo), (self.sw_use_srot, self.cfg.use_stereo_rot)):
            sw.setChecked(v)
        self.sl_lpitch.setValue(int(self.cfg.laser_pitch_deg)); self.sl_sticky.setValue(int(round(self.cfg.stick_y_offset * 100)))
        self._on_hand_edit_mode_changed(self._hand_edit_mode); self.sl_deg.setValue(int(self.cfg.autoturn_deg)); self.sl_spd.setValue(int(self.cfg.autoturn_speed_deg))
        self.sl_scl.setValue(int(self.cfg.hand_scale * 100)); self.sl_smt.setValue(int(self.cfg.smooth_cutoff * 10))
        self._calib_pos_rows, self._calib_rot_rows, self._calib_head_rows = [None, None, None], [None, None, None], [None, None]
        self._refresh_calib_ui(); self._update_pause_visual(False)

    def sync_from_hotkeys(self, snap: dict):
        self.seg_mode.setIndex(snap["mouse_mode"]); self.seg_tmethod.setIndex(snap["turn_method"])
        self.sw_flip.setChecked(snap["flip_180"]); self.sw_lock.setChecked(snap["head_locked"]); self.sw_iyaw.setChecked(snap["inv_yaw"]); self.sw_ipitch.setChecked(snap["inv_pitch"])
        self.sw_auto.setChecked(snap["head_autoturn"]); self.sw_exp.setChecked(snap["fast_exp"]); self._update_pause_visual(snap["paused"])

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and e.position().y() < 42: self._drag_pos = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag_pos is not None: self.move(e.globalPosition().toPoint() - self._drag_pos)

    def mouseReleaseEvent(self, e):
        if self._drag_pos is not None:
            self._drag_pos = None
            with self.cfg.lock: self.cfg.win_x, self.cfg.win_y = self.x(), self.y()
            self.cfg.save()

    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        gr = QLinearGradient(0, 0, 0, self.height()); gr.setColorAt(0.0, QColor(255, 255, 255, 18)); gr.setColorAt(0.3, QColor(18, 24, 38, 25)); gr.setColorAt(1.0, QColor(10, 14, 24, 45))
        p.setBrush(QBrush(gr)); p.setPen(QPen(QColor(255, 255, 255, 65), 1.0)); p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 16, 16)

    def closeEvent(self, e):
        with self.cfg.lock: self.cfg.game_calib_step = 0; self.cfg.stereo_calib_active = False; self.cfg.win_x, self.cfg.win_y = self.x(), self.y()
        self.cfg.save(); self.worker.stop(); self.bridge.stop(); super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    win = JJSGlassWindow(AppConfig()); win.show(); sys.exit(app.exec())


if __name__ == "__main__":
    main()