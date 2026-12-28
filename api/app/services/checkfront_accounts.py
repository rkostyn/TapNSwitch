"""Per-user (per-venue) Checkfront credentials.

A user's ``checkfront`` field holds its API URL in the clear and its API key,
API secret and webhook key encrypted (see ``app.secrets_box``). An API key stored
before keys were encrypted is plain text until the next save.
"""
import secrets
from dataclasses import dataclass, field

from app.db.mongo import MongoClient
from app.integrations.public_http import PublicUrlError, assert_public_https
from app.repositories.user_repository import UserRepository
from app.secrets_box import decrypt, decrypt_or_plain, encrypt, encrypt_if_plain
from app.services.errors import ConflictError, NotFoundError


@dataclass
class CheckfrontAccount:
    owner: str  # user id
    api_url: str = ""
    api_key: str = ""
    api_secret: str = ""
    webhook_key: str = ""
    player_field_keys: list[str] = field(default_factory=list)

    @property
    def api_configured(self) -> bool:
        return bool(self.api_url and self.api_key and self.api_secret)


def _from_doc(doc: dict) -> CheckfrontAccount | None:
    stored = doc.get("checkfront")
    if not stored:
        return None
    return CheckfrontAccount(
        owner=doc["user_id"],
        api_url=stored.get("api_url", ""),
        api_key=decrypt_or_plain(stored.get("api_key") or "") or "",
        api_secret=decrypt(stored["api_secret"]) or "" if stored.get("api_secret") else "",
        webhook_key=decrypt(stored["webhook_key"]) or "" if stored.get("webhook_key") else "",
        player_field_keys=list(stored.get("player_field_keys") or []),
    )


async def account_for(mongo_client: MongoClient, user_id: str) -> CheckfrontAccount | None:
    doc = await UserRepository(mongo_client).get_user_doc(user_id)
    if doc is None or doc.get("disabled"):
        return None
    return _from_doc(doc)


async def pollable_accounts(mongo_client: MongoClient) -> list[CheckfrontAccount]:
    """Every enabled account with API credentials, for the background sync."""
    repo = UserRepository(mongo_client)
    accounts = [_from_doc(doc) for doc in await repo.users_with_checkfront() if not doc.get("disabled")]
    return [a for a in accounts if a and a.api_configured]


def credentials_unreadable(stored: dict, api_key: str, api_secret: str) -> bool:
    """Whether a stored credential didn't decrypt, because SECRETS_KEY changed."""
    return bool((stored.get("api_key") and not api_key) or (stored.get("api_secret") and not api_secret))


async def checked_api_url(raw: str, *, strip_rest: bool = False) -> str:
    """The API URL as it is stored. ConflictError unless it is public https; a
    blank one is allowed, for a Venue with no API details yet."""
    api_url = (raw or "").strip().rstrip("/")
    # TripWorks serves its API under /rest on the Venue host. Other systems
    # may use a path that ends in /rest, so only TripWorks loses that suffix.
    if strip_rest and api_url.endswith("/rest"):
        api_url = api_url[: -len("/rest")]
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


def summary(doc: dict) -> dict:
    """What the admin panel and Settings show: never the credentials themselves."""
    account = _from_doc(doc)
    if account is None:
        return {"configured": False}
    return {
        "configured": account.api_configured,
        "api_url": account.api_url,
        "has_api_key": bool(account.api_key),
        "has_secret": bool(account.api_secret),
        "has_webhook_key": bool(account.webhook_key),
        "player_field_keys": ", ".join(account.player_field_keys),
        "unreadable": credentials_unreadable(doc["checkfront"], account.api_key, account.api_secret),
    }


async def save(mongo_client: MongoClient, user_id: str, fields: dict) -> dict:
    """Store credentials. A blank key or secret keeps the stored one, unless the
    API URL changed: credentials are only ever sent to the URL they were entered
    for. ``new_webhook_key`` generates a fresh webhook key. Returns the new
    webhook key when one was made."""
    repo = UserRepository(mongo_client)
    doc = await repo.get_user_doc(user_id)
    if doc is None:
        raise NotFoundError("User not found")
    stored = dict(doc.get("checkfront") or {})
    api_url = await checked_api_url(fields.get("api_url") or "")
    if (stored.get("api_url") or "") != api_url:
        stored.pop("api_key", None)
        stored.pop("api_secret", None)
    stored["api_url"] = api_url
    store_api_key(stored, (fields.get("api_key") or "").strip())
    if (fields.get("api_secret") or "").strip():
        stored["api_secret"] = encrypt(fields["api_secret"].strip())
    stored["player_field_keys"] = [
        k.strip() for k in (fields.get("player_field_keys") or "").split(",") if k.strip()
    ]
    created_key = None
    if fields.get("new_webhook_key") or not stored.get("webhook_key"):
        created_key = secrets.token_urlsafe(24)
        stored["webhook_key"] = encrypt(created_key)
    await repo.update_fields(user_id, {"checkfront": stored})
    return {"webhook_key": created_key}


async def clear(mongo_client: MongoClient, user_id: str) -> None:
    if not await UserRepository(mongo_client).update_fields(user_id, {}, unset=("checkfront",)):
        raise NotFoundError("User not found")


async def test_connection(mongo_client: MongoClient, user_id: str) -> int:
    """Try the stored credentials by listing today's bookings; how many there
    are. ConflictError without credentials; CheckfrontApiError if Checkfront
    refuses them."""
    from app.integrations.checkfront.client import CheckfrontApiClient

    client = CheckfrontApiClient.from_account(await account_for(mongo_client, user_id))
    if client is None:
        raise ConflictError("No Checkfront API credentials stored")
    return len(await client.list_bookings(start_date="today"))
