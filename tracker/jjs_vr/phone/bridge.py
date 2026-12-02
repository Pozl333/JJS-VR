"""Нода моста телефона: HTTPS/HTTP + WebSocket сервер приёма JPEG-кадров.

Поднимает TLS-сокет (и обычный HTTP для редиректа/ADB), принимает бинарные
WebSocket-кадры с телефона и складывает последний кадр в latest_frame.
"""

import base64
import hashlib
import json
import socket
import ssl
import struct
import threading
import time

import numpy as np

from ..config import PHONE_HTTP_PORT, PHONE_HTTPS_PORT
from ..tls import ensure_self_signed_tls
from .page import HTTP_REDIRECT_HTML, PHONE_HTML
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

