"""Нода TLS: генерация самоподписанного сертификата для HTTPS-камеры телефона.

Чистый DER/ASN.1 без внешних зависимостей (не требует openssl/cryptography).
"""

import base64
import hashlib
import random
import socket

from .config import SSL_DIR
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

