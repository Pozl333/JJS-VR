"""Сетевые утилиты: поиск LAN IP и установка/поиск ADB для USB-режима телефона."""

import re
import shutil
import socket
import subprocess
import urllib.request
import zipfile
from pathlib import Path

from .config import ADB_DIR, ADB_ZIP_URL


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
                if member.startswith("platform-tools/") and name in (
                    "adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll", "libwinpthread-1.dll"
                ):
                    (ADB_DIR / name).write_bytes(zf.read(member))
    finally:
        if z_path.exists():
            z_path.unlink()
    return ADB_DIR / "adb.exe"