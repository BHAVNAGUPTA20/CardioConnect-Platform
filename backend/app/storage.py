"""Encrypted document storage (local volume). Each file has its own AES-256-GCM data
key, wrapped by the active master key. The storage key is random, so file names
carry no patient information. Swap this module for an S3-compatible backend in
multi-host deployments."""

from __future__ import annotations

import hashlib
import os
import secrets
from pathlib import Path

from .config import get_settings
from .security import decrypt_blob, encrypt_blob

ALLOWED_MIME = {
    "application/pdf": b"%PDF",
    "image/jpeg": b"\xff\xd8\xff",
    "image/png": b"\x89PNG",
    "image/webp": b"RIFF",
}


def sniff_mime(data: bytes) -> str | None:
    """Trust the file's magic bytes, not the client-supplied content type."""
    for mime, magic in ALLOWED_MIME.items():
        if data.startswith(magic):
            if mime == "image/webp" and data[8:12] != b"WEBP":
                continue
            return mime
    return None


def _path(key: str) -> Path:
    base = Path(get_settings().document_dir)
    return base / key[:2] / key


def _aad(key: str, patient_id: int) -> bytes:
    # Binds the ciphertext to its storage key and patient: a file swapped between
    # records fails authentication instead of being shown to the wrong patient.
    return f"cc-doc:{key}:{patient_id}".encode()


def save_document(data: bytes, patient_id: int) -> tuple[str, str, bytes, str]:
    """Returns (storage_key, key_id, wrapped_key, sha256)."""
    key = secrets.token_hex(20)
    kid, wrapped, blob = encrypt_blob(data, _aad(key, patient_id))
    p = _path(key)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        f.write(blob)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)
    return key, kid, wrapped, hashlib.sha256(data).hexdigest()


def load_document(key: str, kid: str, wrapped: bytes, patient_id: int) -> bytes:
    return decrypt_blob(kid, wrapped, _path(key).read_bytes(), _aad(key, patient_id))


def delete_document(key: str) -> None:
    try:
        _path(key).unlink()
    except FileNotFoundError:
        pass
