"""Which booking system a venue uses, and the API details for it.

Checkfront credentials stay in the user's ``checkfront`` field (including the
legacy CHECKFRONT_* environment variables for CHECKFRONT_OWNER). TripWorks and
any other named system are stored on ``booking``. The name is what staff type. Checkfront and TripWorks use their own
APIs when the name matches; every other name is called at the saved URL.
"""
from dataclasses import dataclass, field

from app.db.mongo import MongoClient
from app.repositories.user_repository import UserRepository
from app.secrets_box import decrypt, encrypt
from app.services import checkfront_accounts
from app.services.checkfront_accounts import CheckfrontAccount
from app.services.errors import ConflictError, NotFoundError

_KNOWN = {
    "checkfront": "checkfront",
    "tripworks": "tripworks",
    "trip works": "tripworks",
}
_LABELS = {"checkfront": "Checkfront", "tripworks": "TripWorks"}


def resolve_system(name: str) -> tuple[str, str]:
    """``(slug, label)``. Slug is ``checkfront``, ``tripworks``, ``other``, or ``""``."""
    typed = " ".join((name or "").split())
    key = typed.casefold()
    if not key:
        return "", ""
    slug = _KNOWN.get(key, "other")
    return slug, _LABELS.get(slug, typed)


@dataclass
class BookingAccount:
    owner: str
    system: str = ""
    system_name: str = ""
    api_url: str = ""
    api_key: str = ""
    api_secret: str = ""
    webhook_key: str = ""
    player_field_keys: list[str] = field(default_factory=list)
    from_env: bool = False
    unreadable: bool = False

    @property
    def supported(self) -> bool:
        return bool(self.system)

    @property
    def api_configured(self) -> bool:
        if self.system == "checkfront":
            return bool(self.api_url and self.api_key and self.api_secret)
        if self.system == "tripworks":
            return bool(self.api_url and self.api_secret)
        if self.system == "other":
            return bool(self.api_url and (self.api_key or self.api_secret))
        return False


def as_checkfront(account: BookingAccount) -> CheckfrontAccount:
    return CheckfrontAccount(
        owner=account.owner,
        api_url=account.api_url,
        api_key=account.api_key,
        api_secret=account.api_secret,
        webhook_key=account.webhook_key,
        player_field_keys=list(account.player_field_keys),
        from_env=account.from_env,
    )


def _from_checkfront(doc: dict, system_name: str = "") -> BookingAccount | None:
    account = checkfront_accounts._from_doc(doc)
    if account is None:
        return None
    return BookingAccount(
        owner=account.owner,
        system="checkfront",
        system_name=system_name or "Checkfront",
        api_url=account.api_url,
        api_key=account.api_key,
        api_secret=account.api_secret,
        webhook_key=account.webhook_key,
        player_field_keys=list(account.player_field_keys),
        from_env=account.from_env,
        unreadable=bool(doc.get("checkfront")) and (
            bool(doc["checkfront"].get("api_secret")) and not account.api_secret
        ),
    )


def _from_stored(doc: dict, stored: dict) -> BookingAccount | None:
    slug, label = resolve_system(stored.get("system_name") or "")
    slug = stored.get("system") or slug
    if slug == "checkfront":
        return _from_checkfront(doc, stored.get("system_name") or label or "Checkfront")
    secret = decrypt(stored["api_secret"]) or "" if stored.get("api_secret") else ""
    unreadable = bool(stored.get("api_secret")) and not secret
    account = BookingAccount(
        owner=doc["user_id"],
        system=slug,
        system_name=stored.get("system_name") or label,
        api_url=stored.get("api_url") or "",
        api_key=stored.get("api_key") or "",
        api_secret=secret,
        player_field_keys=list(stored.get("player_field_keys") or []),
        unreadable=unreadable,
    )
    return account if account.system else None


def account_from_doc(doc: dict) -> BookingAccount | None:
    stored = doc.get("booking")
    if isinstance(stored, dict) and (stored.get("system") or stored.get("system_name")):
        account = _from_stored(doc, stored)
        if account is not None:
            return account
    return _from_checkfront(doc)


def summary(doc: dict) -> dict:
    """What Settings and the admin panel show. Secrets stay on the server."""
    account = account_from_doc(doc)
    if account is None:
        return {"system": "", "system_name": "", "supported": False, "configured": False}
    return {
        "system": account.system,
        "system_name": account.system_name,
        "supported": account.supported,
        "configured": account.api_configured,
        "from_env": account.from_env,
        "api_url": account.api_url,
        # TripWorks keeps its bearer token with the secret, never in the clear.
        "api_key": "" if account.system == "tripworks" else account.api_key,
        "has_secret": bool(account.api_secret),
        "has_webhook_key": bool(account.webhook_key) if account.system == "checkfront" else False,
        "player_field_keys": ", ".join(account.player_field_keys),
        "unreadable": account.unreadable,
    }


def _field_keys(raw: str) -> list[str]:
    return [key.strip() for key in (raw or "").split(",") if key.strip()]


def _https_url(raw: str, *, strip_rest: bool = False) -> str:
    api_url = (raw or "").strip().rstrip("/")
    # TripWorks serves its API under /rest on the Venue host. Other systems
    # may use a path that ends in /rest, so only TripWorks loses that suffix.
    if strip_rest and api_url.endswith("/rest"):
        api_url = api_url[: -len("/rest")]
    if api_url and not api_url.startswith("https://"):
        raise ConflictError("The booking API URL must start with https://")
    return api_url


async def account_for(mongo_client: MongoClient, user_id: str) -> BookingAccount | None:
    doc = await UserRepository(mongo_client).get_user_doc(user_id)
    if doc is None or doc.get("disabled"):
        return None
    return account_from_doc(doc)


async def pollable_accounts(mongo_client: MongoClient) -> list[BookingAccount]:
    """Every enabled User whose booking system can be imported."""
    repo = UserRepository(mongo_client)
    accounts = [
        account_from_doc(doc)
        for doc in await repo.users_with_booking()
        if not doc.get("disabled")
    ]
    owner = await checkfront_accounts.checkfront_owner_id(mongo_client)
    if owner and all(account is None or account.owner != owner for account in accounts):
        owner_doc = await repo.get_user_doc(owner)
        if owner_doc and not owner_doc.get("disabled"):
            accounts.append(account_from_doc(owner_doc))
    return [account for account in accounts if account and account.supported and account.api_configured]


async def save(mongo_client: MongoClient, user_id: str, fields: dict) -> dict:
    """Store the system name and its API details. A blank secret keeps the stored one."""
    slug, label = resolve_system(fields.get("system_name") or "")
    if not slug:
        raise ConflictError("Enter the booking system this Venue uses")
    repo = UserRepository(mongo_client)
    doc = await repo.get_user_doc(user_id)
    if doc is None:
        raise NotFoundError("User not found")

    if slug == "checkfront":
        created = await checkfront_accounts.save(mongo_client, user_id, fields)
        await repo.update_fields(user_id, {"booking": {"system": "checkfront", "system_name": label}})
        return created

    stored = dict(doc.get("booking") or {})
    api_url = _https_url(fields.get("api_url") or "", strip_rest=slug == "tripworks")
    # A new system or host must not keep the previous secret. A blank secret
    # only means "keep it" when the Venue is editing the same connection.
    changed = stored.get("system") != slug or (stored.get("api_url") or "") != api_url
    if changed:
        stored.pop("api_key", None)
        stored.pop("api_secret", None)
    stored["system"] = slug
    stored["system_name"] = label
    stored["api_url"] = api_url
    stored["player_field_keys"] = _field_keys(fields.get("player_field_keys") or "")
    token = (fields.get("api_secret") or "").strip()
    if slug == "tripworks":
        token = token or (fields.get("api_key") or "").strip()
        if token:
            stored["api_secret"] = encrypt(token)
        stored["api_key"] = ""
        stored.pop("webhook_key", None)
    else:
        new_key = (fields.get("api_key") or "").strip()
        if changed or new_key:
            stored["api_key"] = new_key
        if token:
            stored["api_secret"] = encrypt(token)
    await repo.update_fields(user_id, {"booking": stored}, unset=("checkfront",))
    return {"webhook_key": None}


async def clear(mongo_client: MongoClient, user_id: str) -> None:
    if not await UserRepository(mongo_client).update_fields(
        user_id, {}, unset=("booking", "checkfront")
    ):
        raise NotFoundError("User not found")


async def test_connection(mongo_client: MongoClient, user_id: str) -> int:
    """How many of today's Bookings the stored credentials can see."""
    account = await account_for(mongo_client, user_id)
    if account is None or account.system == "":
        raise ConflictError("No booking system is set for this Venue")
    if not account.api_configured:
        raise ConflictError(f"No {account.system_name} API credentials stored")  # glossary-ok
    if account.system == "checkfront":
        return await checkfront_accounts.test_connection(mongo_client, user_id)
    if account.system == "tripworks":
        from app.integrations.tripworks.client import TripworksApiClient
        from app.services.tripworks_pull import venue_today

        client = TripworksApiClient.from_account(account)
        if client is None:
            raise ConflictError(f"No {account.system_name} API credentials stored")  # glossary-ok
        return len(await client.list_manifest(on_date=venue_today()))

    from datetime import date

    from app.integrations.booking_feed import BookingFeedClient, row_to_booking
    from app.services.booking_pull import on_venue_day
    from app.services.tripworks_pull import venue_today

    feed = BookingFeedClient.from_account(account)
    if feed is None:
        raise ConflictError(f"No {account.system_name} API credentials stored")  # glossary-ok
    day = date.fromisoformat(venue_today())
    count = 0
    for row in await feed.list_bookings():
        booking = row_to_booking(row, account.player_field_keys)
        if booking is not None and on_venue_day(booking, day):
            count += 1
    return count
