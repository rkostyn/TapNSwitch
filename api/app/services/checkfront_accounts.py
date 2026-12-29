"""Per-user (per-venue) Checkfront credentials.

A user's ``checkfront`` field holds its API URL in the clear and its API key,
API secret and webhook key encrypted (see ``app.secrets_box``). An API key stored
before keys were encrypted is plain text until the next save.
"""
import secrets
from dataclasses import dataclass, field

from app.db.mongo import MongoClient
from app.repositories.user_repository import UserRepository
from app.secrets_box import decrypt, decrypt_or_plain, encrypt
from app.services.booking_credentials import (
    store_api_key,
    store_api_url,
    store_player_field_keys,
    unreadable_credentials,
)
from app.services.errors import ConflictError, NotFoundError


@dataclass
class CheckfrontAccount:
    owner: str  # user id
    api_url: str = ""
    api_key: str = ""
    api_secret: str = ""
    webhook_key: str = ""
    player_field_keys: list[str] = field(default_factory=list)
    unreadable_credentials: list[str] = field(default_factory=list)  # stored but can't be decrypted

    @property
    def api_configured(self) -> bool:
        return bool(self.api_url and self.api_key and self.api_secret)


def _from_doc(doc: dict) -> CheckfrontAccount | None:
    stored = doc.get("checkfront")
    if not stored:
        return None
    credentials = {
        "api_key": decrypt_or_plain(stored.get("api_key") or "") or "",
        "api_secret": decrypt(stored["api_secret"]) or "" if stored.get("api_secret") else "",
        "webhook_key": decrypt(stored["webhook_key"]) or "" if stored.get("webhook_key") else "",
    }
    return CheckfrontAccount(
        owner=doc["user_id"],
        api_url=stored.get("api_url", ""),
        **credentials,
        player_field_keys=list(stored.get("player_field_keys") or []),
        unreadable_credentials=unreadable_credentials(stored, credentials),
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
        "unreadable": bool(account.unreadable_credentials),
        "unreadable_credentials": account.unreadable_credentials,
    }


async def save(mongo_client: MongoClient, user_id: str, fields: dict) -> dict:
    """Store credentials. A field missing from ``fields`` keeps its stored value,
    and so does a blank key or secret, unless the API URL changed: credentials
    are only ever sent to the URL they were entered for. ``new_webhook_key`` generates a fresh webhook key. Returns the new
    webhook key when one was made."""
    repo = UserRepository(mongo_client)
    doc = await repo.get_user_doc(user_id)
    if doc is None:
        raise NotFoundError("User not found")
    stored = dict(doc.get("checkfront") or {})
    await store_api_url(stored, fields.get("api_url"))
    store_api_key(stored, (fields.get("api_key") or "").strip())
    if (fields.get("api_secret") or "").strip():
        stored["api_secret"] = encrypt(fields["api_secret"].strip())
    store_player_field_keys(stored, fields.get("player_field_keys"))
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
