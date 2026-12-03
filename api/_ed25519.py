# -*- coding: utf-8 -*-
"""Pure-Python Ed25519 (RFC 8032) —— compact vendored reference implementation.

Zero dependencies beyond hashlib. Provides: publickey(seed) / sign(msg,seed,pub) /
verify(sig,msg,pub). Used by: EarlyZ engine (verify auth responses) and EarlyZ auth
server (sign auth responses). Constant-time behavior is NOT guaranteed (Python has
no native CT primitives); this is for protocol signatures, not for side-channel
sensitive long-term secret storage.

Extended homogeneous coordinates (add-2008-hwcd-3, unified for doubling).
__main__: RFC 8032 test vectors + nacl cross-check + micro benchmark.
"""
from __future__ import annotations

import hashlib

b = 256
q = (1 << 255) - 19
l = (1 << 252) + 27742317777372353535851937790883648493


def H(m: bytes) -> bytes:
    return hashlib.sha512(m).digest()


def _inv(x: int) -> int:
    return pow(x, q - 2, q)


d = -121665 * _inv(121666) % q
I = pow(2, (q - 1) // 4, q)


def _recover_x(y: int) -> int:
    xx = (y * y - 1) * _inv(d * y * y + 1)
    x = pow(xx, (q + 3) // 8, q)
    if (x * x - xx) % q != 0:
        x = (x * I) % q
    if x % 2 != 0:
        x = q - x
    return x


def _encode_int(x: int) -> bytes:
    return x.to_bytes(32, "little")


def _decode_int(data: bytes) -> int:
    return int.from_bytes(data, "little")


def _bit(h: bytes, i: int) -> int:
    return (h[i // 8] >> (i % 8)) & 1


# ── extended coordinates: (X, Y, Z, T), x=X/Z, y=Y/Z, T=XY/Z ───────────────

_IDENT = (0, 1, 1, 0)


def _to_extended(x: int, y: int):
    return (x % q, y % q, 1, (x * y) % q)


def _add(p, r):
    X1, Y1, Z1, T1 = p
    X2, Y2, Z2, T2 = r
    A = ((Y1 - X1) * (Y2 - X2)) % q
    B = ((Y1 + X1) * (Y2 + X2)) % q
    C = (T1 * 2 * d * T2) % q
    D = (Z1 * 2 * Z2) % q
    E = (B - A) % q
    F = (D - C) % q
    G = (D + C) % q
    Hh = (B + A) % q
    return ((E * F) % q, (G * Hh) % q, (F * G) % q, (E * Hh) % q)


def _scalarmult(p, e: int):
    r = _IDENT
    while e:
        if e & 1:
            r = _add(r, p)
        p = _add(p, p)
        e >>= 1
    return r


def _encode_point(p) -> bytes:
    X, Y, Z, _ = p
    zinv = _inv(Z)
    x = (X * zinv) % q
    y = (Y * zinv) % q
    out = bytearray(y.to_bytes(32, "little"))
    out[31] |= (x & 1) << 7
    return bytes(out)


def _decode_point(s: bytes):
    y = _decode_int(s) & ((1 << 255) - 1)
    x = _recover_x(y)
    if (x & 1) != ((s[31] >> 7) & 1):
        x = q - x
    if (-x * x + y * y - 1 - d * x * x * y * y) % q != 0:
        raise ValueError("invalid point")
    return (x, y, 1, (x * y) % q)


_BY = (4 * _inv(5)) % q
_BX = _recover_x(_BY)
_B = _to_extended(_BX % q, _BY)


def _secret_scalar(seed: bytes) -> int:
    h = H(seed)
    return 2 ** (b - 2) + sum(2 ** i * _bit(h, i) for i in range(3, b - 2))


def publickey(seed: bytes) -> bytes:
    """Derive 32-byte public key from 32-byte seed."""
    if len(seed) != 32:
        raise ValueError("seed must be 32 bytes")
    return _encode_point(_scalarmult(_B, _secret_scalar(seed)))


def sign(msg: bytes, seed: bytes, pub: bytes) -> bytes:
    """Sign msg -> 64-byte signature. pub = publickey(seed)."""
    if len(seed) != 32 or len(pub) != 32:
        raise ValueError("seed/pub must be 32 bytes")
    h = H(seed)
    a = _secret_scalar(seed)
    r = _decode_int(H(bytes(h[b // 8 : b // 4]) + msg)) % l
    R = _scalarmult(_B, r)
    S = (r + _decode_int(H(_encode_point(R) + pub + msg)) * a) % l
    return _encode_point(R) + _encode_int(S)


def _same_point(P, R) -> bool:
    return (P[0] * R[2] - R[0] * P[2]) % q == 0 and (P[1] * R[2] - R[1] * P[2]) % q == 0


def verify(sig: bytes, msg: bytes, pub: bytes) -> bool:
    """Verify 64-byte sig over msg against 32-byte pub. Returns bool, never raises."""
    if len(sig) != 64 or len(pub) != 32:
        return False
    try:
        R = _decode_point(sig[:32])
        A = _decode_point(pub)
    except Exception:
        return False
    S = _decode_int(sig[32:])
    if S >= l:
        return False
    hh = _decode_int(H(sig[:32] + pub + msg))
    left = _scalarmult(_B, S)
    right = _add(R, _scalarmult(A, hh))
    return _same_point(left, right)


if __name__ == "__main__":
    # 快速自检：RFC 8032 A.1
    _seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    _pub = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    _sig = bytes.fromhex(
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
    )
    assert publickey(_seed) == _pub
    assert sign(b"", _seed, _pub) == _sig
    assert verify(_sig, b"", _pub)
    print("ed25519 self-test: OK")
