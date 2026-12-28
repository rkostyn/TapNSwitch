"""What every booking system's stored API details have in common."""
from app.integrations.public_http import PublicUrlError, assert_public_https
from app.secrets_box import encrypt, encrypt_if_plain
from app.services.errors import ConflictError


def credentials_unreadable(stored: dict, api_key: str, api_secret: str) -> bool:
    """Whether a stored credential didn't decrypt, because SECRETS_KEY changed."""
    return bool((stored.get("api_key") and not api_key) or (stored.get("api_secret") and not api_secret))


async def checked_api_url(raw: str) -> str:
    """The API URL as it is stored. ConflictError unless it is public https; a
    blank one is allowed, for a Venue with no API details yet."""
    api_url = (raw or "").strip().rstrip("/")
    if api_url:
        try:
            await assert_public_https(api_url)
        except PublicUrlError as exc:
            raise ConflictError(str(exc)) from exc
    return api_url


def store_api_key(stored: dict, new_key: str) -> None:
    """Put the API key in ``stored`` encrypted. A blank one keeps what is there."""
    if new_key:
        stored["api_key"] = encrypt(new_key)
    elif stored.get("api_key"):
        stored["api_key"] = encrypt_if_plain(stored["api_key"])
