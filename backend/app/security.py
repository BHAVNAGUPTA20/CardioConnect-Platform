"""Password hashing, tokens, TOTP and application-level encryption."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import get_settings

# OWASP-recommended minimum Argon2id profile (19 MiB, t=2, p=1).
_ph = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1, hash_len=32, salt_len=16)

# A pre-computed hash used to equalise timing for unknown accounts.
_DUMMY_HASH = _ph.hash("dummy-password-for-timing")


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(stored: str | None, pw: str) -> bool:
    try:
        return _ph.verify(stored or _DUMMY_HASH, pw) and stored is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


_SEQ = "0123456789012345678909876543210"


def pin_problems(pin: str) -> list[str]:
    """Patients use a 6-digit PIN (usability for elderly users), protected by
    server-side lockout and rate limits."""
    if not re.fullmatch(r"\d{6}", pin):
        return ["PIN must be exactly 6 digits."]
    if len(set(pin)) == 1 or pin in _SEQ:
        return ["PIN is too easy to guess."]
    return []


def staff_password_problems(pw: str) -> list[str]:
    p = []
    if len(pw) < 12:
        p.append("Password must be at least 12 characters.")
    classes = sum(bool(re.search(r, pw)) for r in (r"[a-z]", r"[A-Z]", r"\d", r"[^A-Za-z0-9]"))
    if classes < 3:
        p.append("Use at least three of: lower case, upper case, digits, symbols.")
    return p


# ---------------------------------------------------------------------------
# Opaque tokens and codes
# ---------------------------------------------------------------------------


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


_CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"  # no 0/O/1/I/L


def new_activation_code() -> str:
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(10))
    return f"{raw[:5]}-{raw[5:]}"


def normalise_code(code: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", code.upper())


def new_patient_code() -> str:
    """CC-XXXX-XXXY where Y is a check character (catches transcription errors)."""
    body = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(7))
    check = _CODE_ALPHABET[sum((i + 1) * _CODE_ALPHABET.index(c) for i, c in enumerate(body)) % len(_CODE_ALPHABET)]
    s = body + check
    return f"CC-{s[:4]}-{s[4:]}"


def patient_code_valid(code: str) -> bool:
    m = re.fullmatch(r"CC-([0-9A-Z]{4})-([0-9A-Z]{4})", code.upper())
    if not m:
        return False
    s = m.group(1) + m.group(2)
    body, check = s[:7], s[7]
    if any(c not in _CODE_ALPHABET for c in s):
        return False
    expected = _CODE_ALPHABET[sum((i + 1) * _CODE_ALPHABET.index(c) for i, c in enumerate(body)) % len(_CODE_ALPHABET)]
    return check == expected


# ---------------------------------------------------------------------------
# JWT access tokens
# ---------------------------------------------------------------------------


@dataclass
class AccessClaims:
    user_id: int
    role: str
    family: str


def issue_access_token(user_id: int, role: str, family: str) -> tuple[str, int]:
    s = get_settings()
    now = datetime.now(UTC)
    exp = now + timedelta(minutes=s.access_token_minutes)
    payload = {
        "sub": str(user_id),
        "role": role,
        "fam": family,
        "iss": s.jwt_issuer,
        "aud": s.jwt_audience,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256"), s.access_token_minutes * 60


def decode_access_token(token: str) -> AccessClaims:
    s = get_settings()
    data = jwt.decode(
        token,
        s.jwt_secret,
        algorithms=["HS256"],
        audience=s.jwt_audience,
        issuer=s.jwt_issuer,
        options={"require": ["exp", "iat", "sub", "aud", "iss"]},
    )
    return AccessClaims(int(data["sub"]), str(data["role"]), str(data.get("fam", "")))


# ---------------------------------------------------------------------------
# TOTP (staff second factor)
# ---------------------------------------------------------------------------


def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, login_id: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=login_id, issuer_name="CardioConnect")


def verify_totp(secret: str, code: str) -> bool:
    return bool(re.fullmatch(r"\d{6}", code or "")) and pyotp.TOTP(secret).verify(code, valid_window=1)


# ---------------------------------------------------------------------------
# Envelope encryption (AES-256-GCM). Each object gets its own data key, which is
# wrapped with the active master key. Rotating master keys only re-wraps data keys.
# ---------------------------------------------------------------------------


def _master(kid: str) -> bytes:
    ring = get_settings().keyring()
    if kid not in ring:
        raise KeyError(f"unknown master key id {kid}")
    return ring[kid]


def wrap_key(dek: bytes) -> tuple[str, bytes]:
    kid = get_settings().active_key_id
    nonce = os.urandom(12)
    return kid, nonce + AESGCM(_master(kid)).encrypt(nonce, dek, b"cc-dek")


def unwrap_key(kid: str, wrapped: bytes) -> bytes:
    return AESGCM(_master(kid)).decrypt(wrapped[:12], wrapped[12:], b"cc-dek")


def encrypt_blob(plaintext: bytes, aad: bytes) -> tuple[str, bytes, bytes]:
    """Returns (key_id, wrapped_dek, nonce+ciphertext)."""
    dek = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    ct = AESGCM(dek).encrypt(nonce, plaintext, aad)
    kid, wrapped = wrap_key(dek)
    return kid, wrapped, nonce + ct


def decrypt_blob(kid: str, wrapped: bytes, blob: bytes, aad: bytes) -> bytes:
    dek = unwrap_key(kid, wrapped)
    return AESGCM(dek).decrypt(blob[:12], blob[12:], aad)


def encrypt_small(value: str) -> bytes:
    kid, wrapped, blob = encrypt_blob(value.encode(), b"cc-field")
    head = kid.encode()
    return bytes([len(head)]) + head + len(wrapped).to_bytes(2, "big") + wrapped + blob


def decrypt_small(data: bytes) -> str:
    klen = data[0]
    kid = data[1 : 1 + klen].decode()
    off = 1 + klen
    wlen = int.from_bytes(data[off : off + 2], "big")
    wrapped = data[off + 2 : off + 2 + wlen]
    blob = data[off + 2 + wlen :]
    return decrypt_blob(kid, wrapped, blob, b"cc-field").decode()


def pseudonym(value: str) -> str:
    """Keyed hash for logs (never log raw identifiers)."""
    key = get_settings().jwt_secret.encode()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()[:12]


def b64(b: bytes) -> str:
    return base64.b64encode(b).decode()
