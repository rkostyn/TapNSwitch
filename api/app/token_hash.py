"""How tokens and Invites are stored: by hash, so reading the store gives nobody a working one."""
import hashlib


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
