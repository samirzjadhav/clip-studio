"""Offline licence check.

ZunimiLabs Pay signs every /me answer with an Ed25519 key. This module verifies that signature with only the public key,
so a copied or patched app cannot fake Premium: forging a token needs the private key, which never leaves the server.

Two protections live here:
  * verify the signature  -> editing the stored plan to "premium" no longer works (the signature stops matching);
  * bind to this computer -> copying the whole folder to another PC fails, because the token's device id is this PC's
    hardware id and the other PC computes a different one, forcing a fresh sign-in (where the server's 2-PC limit applies).

Pure Python, standard library only (no cryptography/PyNaCl), so there is nothing extra for PyInstaller to miss and nothing
to obfuscate. The public key below can only verify, never sign, so it is safe to ship inside the app.
"""
import base64
import hashlib
import json
import os
import sys
import time

# The app embeds only the PUBLIC key. Its private half is the Cloudflare secret LICENSE_SIGNING_KEY.
PUBLIC_KEY_B64 = "KPS/ZZWRNYdI/m9PaUiUxxF8ybbpLVUOETIqMXS2AB4="

GRACE = 3 * 86400          # Premium keeps working this long when the server cannot be reached (PREMIUM-PLAN.md)


# ----------------------------------------------------------------------------- Ed25519 verify (RFC 8032)
_q = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493


def _inv(x):
    return pow(x, _q - 2, _q)


_d = (-121665 * _inv(121666)) % _q
_I = pow(2, (_q - 1) // 4, _q)


def _xrecover(y):
    xx = (y * y - 1) * _inv(_d * y * y + 1)
    x = pow(xx, (_q + 3) // 8, _q)
    if (x * x - xx) % _q != 0:
        x = (x * _I) % _q
    if x % 2 != 0:
        x = _q - x
    return x


_By = (4 * _inv(5)) % _q
_Bx = _xrecover(_By)
_B = (_Bx % _q, _By % _q, 1, (_Bx * _By) % _q)      # base point in extended coordinates (x, y, z, t)


def _add(P, Q):
    x1, y1, z1, t1 = P
    x2, y2, z2, t2 = Q
    a = ((y1 - x1) * (y2 - x2)) % _q
    b = ((y1 + x1) * (y2 + x2)) % _q
    c = (t1 * 2 * _d * t2) % _q
    dd = (z1 * 2 * z2) % _q
    e, f, g, h = b - a, dd - c, dd + c, b + a
    return ((e * f) % _q, (g * h) % _q, (f * g) % _q, (e * h) % _q)


def _mul(P, e):
    Q = (0, 1, 1, 0)        # neutral element
    while e > 0:
        if e & 1:
            Q = _add(Q, P)
        P = _add(P, P)
        e >>= 1
    return Q


def _equal(P, Q):
    x1, y1, z1, _t1 = P
    x2, y2, z2, _t2 = Q
    return (x1 * z2 - x2 * z1) % _q == 0 and (y1 * z2 - y2 * z1) % _q == 0


def _decodepoint(s):
    y = int.from_bytes(s, "little") & ((1 << 255) - 1)
    x = _xrecover(y)
    if x & 1 != (s[31] >> 7) & 1:
        x = _q - x
    P = (x, y, 1, (x * y) % _q)
    if (-x * x + y * y - 1 - _d * x * x * y * y) % _q != 0:      # must be on the curve
        raise ValueError("point off curve")
    return P


def ed25519_verify(public_key, message, signature):
    """True only if `signature` is a genuine Ed25519 signature of `message` under `public_key` (32 + 64 raw bytes)."""
    if len(signature) != 64 or len(public_key) != 32:
        return False
    try:
        r = _decodepoint(signature[:32])
        a = _decodepoint(public_key)
        s = int.from_bytes(signature[32:], "little")
        if s >= _L:
            return False
        h = int.from_bytes(hashlib.sha512(signature[:32] + public_key + message).digest(), "little") % _L
        return _equal(_mul(_B, s), _add(r, _mul(a, h)))
    except Exception:
        return False


# ----------------------------------------------------------------------------- tokens
def _b64url(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def read_token(token):
    """Return the token's claims dict if the signature is valid, else None."""
    try:
        payload_b64, sig_b64 = str(token).split(".", 1)
        payload = _b64url(payload_b64)
        if not ed25519_verify(base64.b64decode(PUBLIC_KEY_B64), payload, _b64url(sig_b64)):
            return None
        return json.loads(payload)
    except Exception:
        return None


# ----------------------------------------------------------------------------- this computer
def machine_id():
    """A stable id for this PC. On Windows it comes from the MachineGuid the OS created at install time, hashed so the
    raw value never leaves the machine. A licence token is bound to this id, so a copied install lands on a different id."""
    raw = ""
    if sys.platform == "win32":
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                                 winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
            raw, _ = winreg.QueryValueEx(key, "MachineGuid")
            winreg.CloseKey(key)
        except Exception:
            raw = ""
    if not raw:
        import uuid
        raw = (os.environ.get("COMPUTERNAME", "") or os.environ.get("HOSTNAME", "")) + "|" + format(uuid.getnode(), "x")
    return hashlib.sha256(b"zunimilabs-device|" + raw.encode("utf-8", "replace")).hexdigest()[:32]


# ----------------------------------------------------------------------------- the decision
def check(token, product, now=None, grace=GRACE):
    """Decide what this computer is entitled to from a stored token.

    Returns (plan, reason) where plan is "premium" / "trial" / "free". The plan is trusted only when the signature is
    valid, the token is for this product, it is bound to this PC (or to no PC), it was issued within the grace window,
    and it has not expired. Anything else -> ("free", <reason>), so tampering or copying silently drops to free.
    """
    now = now or time.time()
    claims = read_token(token)
    if not claims:
        return "free", "no-valid-token"
    if claims.get("product") != product:
        return "free", "wrong-product"
    device = claims.get("device") or ""
    if device and device != machine_id():
        return "free", "other-device"          # token was issued for a different computer
    if now - float(claims.get("iat", 0)) > grace:
        return "free", "stale"                  # must reach the server again to refresh
    plan = claims.get("plan", "free")
    until = float(claims.get("until", 0))
    if plan in ("premium", "trial") and until and until < now:
        return "free", "expired"
    return plan, "ok"
