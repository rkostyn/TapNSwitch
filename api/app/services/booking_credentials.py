"""What every booking system's stored API details have in common."""
from app.integrations.public_http import PublicUrlError, assert_public_https
from app.secrets_box import encrypt, encrypt_if_plain
from app.services.errors import ConflictError


def unreadable_credentials(stored: dict, decrypted: dict[str, str]) -> list[str]:
    """The fields in ``decrypted`` that are stored but came out blank, because
    SECRETS_KEY changed."""
    return [name for name, value in decrypted.items() if stored.get(name) and not value]


async def _checked_api_url(raw: str) -> str:
    """The API URL as it is stored. ConflictError unless it is public https; a
    blank one is allowed, for a Venue with no API details yet."""
    api_url = (raw or "").strip().rstrip("/")
    if api_url:
        try:
            await assert_public_https(api_url)
        except PublicUrlError as exc:
            raise ConflictError(str(exc)) from exc
    return api_url


async def store_api_url(stored: dict, typed: str | None) -> None:
    """Put the API URL in ``stored``; None keeps what is there. A changed one,
    blank included, removes the API key and secret: they are only ever sent to
    the URL they were entered for."""
    if typed is None:
        return
    api_url = await _checked_api_url(typed)
    if (stored.get("api_url") or "") != api_url:
        stored.pop("api_key", None)
        stored.pop("api_secret", None)
    stored["api_url"] = api_url


def store_player_field_keys(stored: dict, typed: str | None) -> None:
    """Put the comma-separated keys in ``stored``. None keeps what is there; blank clears them."""
    if typed is not None:
        stored["player_field_keys"] = [key.strip() for key in typed.split(",") if key.strip()]


def store_api_key(stored: dict, new_key: str) -> None:
    """Put the API key in ``stored`` encrypted. A blank one keeps what is there."""
    if new_key:
        stored["api_key"] = encrypt(new_key)
    elif stored.get("api_key"):
        stored["api_key"] = encrypt_if_plain(stored["api_key"])
