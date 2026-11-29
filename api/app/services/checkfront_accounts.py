"""Per-user (per-venue) Checkfront credentials.

A user's ``checkfront`` field holds its API URL and key in the clear and its
API secret and webhook key encrypted (see ``app.secrets_box``). The legacy
CHECKFRONT_* environment variables act as the stored credentials of the
CHECKFRONT_OWNER user when that user has none of its own.
"""
import secrets
from dataclasses import dataclass, field

from app.db.mongo import MongoClient
from app.repositories.user_repository import UserRepository
from app.secrets_box import decrypt, encrypt
from app.services.errors import ConflictError, NotFoundError
from app.settings import get_settings


@dataclass
class CheckfrontAccount:
    owner: str
    api_url: str = ""
    api_key: str = ""
    api_secret: str = ""
    webhook_key: str = ""
    player_field_keys: list[str] = field(default_factory=list)
    from_env: bool = False

    @property
    def api_configured(self) -> bool:
        return bool(self.api_url and self.api_key and self.api_secret)


def _env_account(owner: str) -> CheckfrontAccount | None:
    settings = get_settings()
    if not owner or owner != settings.checkfront_owner:
        return None
    account = CheckfrontAccount(
        owner=owner,
        api_url=settings.checkfront_api_url.rstrip("/"),
        api_key=settings.checkfront_api_key,
        api_secret=settings.checkfront_api_secret,
        webhook_key=settings.checkfront_webhook_secret,
        player_field_keys=settings.player_field_key_list,
        from_env=True,
    )
    return account if account.api_configured or account.webhook_key else None


def _from_doc(doc: dict) -> CheckfrontAccount | None:
    stored = doc.get("checkfront")
    if not stored:
        return _env_account(doc["user_name"])
    return CheckfrontAccount(
        owner=doc["user_name"],
        api_url=stored.get("api_url", ""),
        api_key=stored.get("api_key", ""),
        api_secret=decrypt(stored["api_secret"]) or "" if stored.get("api_secret") else "",
        webhook_key=decrypt(stored["webhook_key"]) or "" if stored.get("webhook_key") else "",
        player_field_keys=list(stored.get("player_field_keys") or []),
    )


async def account_for(mongo_client: MongoClient, user_name: str) -> CheckfrontAccount | None:
    doc = await UserRepository(mongo_client).get_user_doc_by_name(user_name)
    if doc is None or doc.get("disabled"):
        return None
    return _from_doc(doc)


async def account_for_user_id(mongo_client: MongoClient, user_id: str) -> CheckfrontAccount | None:
    doc = await UserRepository(mongo_client).get_user_doc(user_id)
    if doc is None or doc.get("disabled"):
        return None
    return _from_doc(doc)


async def pollable_accounts(mongo_client: MongoClient) -> list[CheckfrontAccount]:
    """Every enabled account with API credentials, for the background sync."""
    repo = UserRepository(mongo_client)
    accounts = [_from_doc(doc) for doc in await repo.users_with_checkfront() if not doc.get("disabled")]
    owner = get_settings().checkfront_owner
    if owner and all(a.owner != owner for a in accounts):
        accounts.append(await account_for(mongo_client, owner))
    return [a for a in accounts if a and a.api_configured]


def summary(doc: dict) -> dict:
    """What the admin panel shows: never the secrets themselves."""
    account = _from_doc(doc)
    if account is None:
        return {"configured": False}
    return {
        "configured": account.api_configured,
        "from_env": account.from_env,
        "api_url": account.api_url,
        "api_key": account.api_key,
        "has_secret": bool(account.api_secret),
        "has_webhook_key": bool(account.webhook_key),
        "player_field_keys": ", ".join(account.player_field_keys),
        "unreadable": bool(doc.get("checkfront")) and (
            bool(doc["checkfront"].get("api_secret")) and not account.api_secret
        ),
    }


async def save(mongo_client: MongoClient, user_id: str, fields: dict) -> dict:
    """Store credentials. A blank secret keeps the stored one; ``new_webhook_key``
    generates a fresh webhook key. Returns the new webhook key when one was made."""
    repo = UserRepository(mongo_client)
    doc = await repo.get_user_doc(user_id)
    if doc is None:
        raise NotFoundError("User not found")
    stored = dict(doc.get("checkfront") or {})
    api_url = (fields.get("api_url") or "").strip().rstrip("/")
    if api_url and not api_url.startswith("https://"):
        raise ConflictError("The Checkfront API URL must start with https://")
    stored["api_url"] = api_url
    stored["api_key"] = (fields.get("api_key") or "").strip()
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
