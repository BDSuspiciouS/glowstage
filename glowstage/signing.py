"""Signed updates: every release zip comes with a small signature file, made with a key only the
maker has, and Glowstage installs an update only when that signature checks out against the public
key written into the app below. A GitHub account that falls into the wrong hands can then still
put up a release, but not one that Glowstage takes.

The signature is Ed25519 (RFC 8032), written out here in plain Python so nothing has to be added
to the app for it; checking one takes a few hundredths of a second. What is signed is a short
statement about the zip (its version, name, size and SHA-256), not the zip itself, so the statement
can travel as its own little file:

    Glowstage update
    version: 0.9.11
    file: Glowstage-0.9.11-windows.zip
    size: 56667324
    sha256: <64 hex digits>
    signature: <the Ed25519 signature of everything above this line, in base64>

tools/sign_update.py makes the key (once) and the signature (for each release, from tools/build.ps1).
"""

from __future__ import annotations

import base64
import hashlib
import re

# The public half of the update key; the private half stays with the maker (see tools/sign_update.py).
# More than one may be listed, so a new key can take over in a version that the old one signed.
UPDATE_KEYS = (bytes.fromhex("1c11b3fef9ee8020285e1cb984f53401966baa4f118a5168b6387838c33d0cd6"),)

HEADER = "Glowstage update"
MAX_SIG_FILE = 4096       # the file is a few hundred bytes: anything bigger is not one

# ---- Ed25519 (RFC 8032, section 5.1) --------------------------------------------------------------

_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493       # the order of the base point
_D = -121665 * pow(121666, _P - 2, _P) % _P
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)


def _add(a, b):
    """Two points added, in extended coordinates (X, Y, Z, T) with x = X/Z, y = Y/Z, xy = T/Z."""
    x1, y1, z1, t1 = a
    x2, y2, z2, t2 = b
    pa = (y1 - x1) * (y2 - x2) % _P
    pb = (y1 + x1) * (y2 + x2) % _P
    pc = 2 * t1 * t2 * _D % _P
    pd = 2 * z1 * z2 % _P
    e, f, g, h = pb - pa, pd - pc, pd + pc, pb + pa
    return e * f % _P, g * h % _P, f * g % _P, e * h % _P


def _mul(s: int, p):
    q = (0, 1, 1, 0)        # the neutral point
    while s > 0:
        if s & 1:
            q = _add(q, p)
        p = _add(p, p)
        s >>= 1
    return q


def _same(a, b) -> bool:
    x1, y1, z1, _ = a
    x2, y2, z2, _ = b
    return (x1 * z2 - x2 * z1) % _P == 0 and (y1 * z2 - y2 * z1) % _P == 0


def _recover_x(y: int, sign: int) -> int | None:
    if y >= _P:
        return None
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * _SQRT_M1 % _P
    if (x * x - x2) % _P:
        return None
    return _P - x if (x & 1) != sign else x


_GY = 4 * pow(5, _P - 2, _P) % _P
_GX = _recover_x(_GY, 0)
_BASE = (_GX, _GY, 1, _GX * _GY % _P)


def _encode(p) -> bytes:
    x, y, z, _ = p
    zi = pow(z, _P - 2, _P)
    x, y = x * zi % _P, y * zi % _P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def _decode(b: bytes):
    if len(b) != 32:
        return None
    y = int.from_bytes(b, "little")
    sign, y = y >> 255, y & ((1 << 255) - 1)
    x = _recover_x(y, sign)
    return None if x is None else (x, y, 1, x * y % _P)


def _hash_int(*parts: bytes) -> int:
    return int.from_bytes(hashlib.sha512(b"".join(parts)).digest(), "little")


def _expand(seed: bytes) -> tuple[int, bytes]:
    if len(seed) != 32:
        raise ValueError("an Ed25519 private key is 32 bytes")
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def public_key(seed: bytes) -> bytes:
    return _encode(_mul(_expand(seed)[0], _BASE))


def sign(seed: bytes, message: bytes) -> bytes:
    a, prefix = _expand(seed)
    pub = _encode(_mul(a, _BASE))
    r = _hash_int(prefix, message) % _L
    big_r = _encode(_mul(r, _BASE))
    k = _hash_int(big_r, pub, message) % _L
    return big_r + ((r + k * a) % _L).to_bytes(32, "little")


def verify(public: bytes, message: bytes, signature: bytes) -> bool:
    if len(public) != 32 or len(signature) != 64:
        return False
    a, r = _decode(public), _decode(signature[:32])
    if a is None or r is None:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= _L:         # (a second, different signature for the same message: refused)
        return False
    k = _hash_int(signature[:32], public, message) % _L
    return _same(_mul(s, _BASE), _add(r, _mul(k, a)))


# ---- the statement about a release zip -----------------------------------------------------------

def statement(version: str, file: str, size: int, sha256: str) -> str:
    return f"{HEADER}\nversion: {version}\nfile: {file}\nsize: {int(size)}\nsha256: {sha256.lower()}\n"


def signature_file(seed: bytes, version: str, file: str, size: int, sha256: str) -> str:
    text = statement(version, file, size, sha256)
    return text + "signature: " + base64.b64encode(sign(seed, text.encode("utf-8"))).decode("ascii") + "\n"


_FILE = re.compile(r"(Glowstage update\nversion: (?P<version>[^\n]{1,40})\nfile: (?P<file>[^\n]{1,120})\n"
                   r"size: (?P<size>\d{1,12})\nsha256: (?P<sha256>[0-9a-f]{64})\n)"
                   r"signature: (?P<signature>[A-Za-z0-9+/=]{86,90})\n?")


def check(text: bytes | str, keys=None) -> dict:
    """The signed statement in a signature file, when its signature is good: {"version", "file",
    "size", "sha256"}. ValueError otherwise (a wrong key, a changed line, not a signature file)."""
    if isinstance(text, bytes):
        if len(text) > MAX_SIG_FILE:
            raise ValueError("the signature file is far too big")
        try:
            text = text.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("the signature file can't be read") from None
    m = _FILE.fullmatch(text.replace("\r\n", "\n"))
    if not m:
        raise ValueError("the signature file can't be read")
    try:
        sig = base64.b64decode(m["signature"], validate=True)
    except ValueError:
        raise ValueError("the signature file can't be read") from None
    signed = m.group(1).encode("utf-8")
    if not any(verify(key, signed, sig) for key in (UPDATE_KEYS if keys is None else keys)):
        raise ValueError("the download isn't signed by Glowstage's maker")
    return {"version": m["version"], "file": m["file"], "size": int(m["size"]), "sha256": m["sha256"]}
