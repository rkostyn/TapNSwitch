"""Encrypting small secrets (booking system credentials) before they are stored."""
import base64
import binascii

from cryptography.fernet import Fernet, InvalidToken

from app.services.errors import ConflictError
from app.settings import get_settings


def _fernet() -> Fernet:
    key = get_settings().secrets_key
    if not key:
        raise ConflictError("Set SECRETS_KEY on the API server before storing credentials")
    try:
        return Fernet(key.encode())
    except ValueError as e:
        raise ConflictError("SECRETS_KEY is not a valid Fernet key") from e


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str | None:
    """The plain value, or None if it cannot be decrypted (wrong or rotated key)."""
    try:
        return _fernet().decrypt(value.encode()).decode()
    except (InvalidToken, ConflictError):
        return None


def is_encrypted(value: str) -> bool:
    """Whether ``value`` has the shape of what ``encrypt`` returns, whatever its key.

    A Fernet token is base64 of a 0x80 version byte, a timestamp (8), an IV (16),
    whole 16-byte blocks of ciphertext and an HMAC (32).
    """
    try:
        raw = base64.b64decode(value.encode(), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        return False
    return len(raw) >= 73 and raw[0] == 0x80 and (len(raw) - 57) % 16 == 0


def decrypt_or_plain(value: str) -> str | None:
    """Like ``decrypt``, for a field that was stored as plain text before it was encrypted."""
    return decrypt(value) if is_encrypted(value) else value


def encrypt_if_plain(value: str) -> str:
    return value if is_encrypted(value) else encrypt(value)
