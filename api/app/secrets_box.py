"""Encrypting small secrets (Checkfront credentials) before they are stored."""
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
