import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from app.db.mongo import DB_NAME, MongoClient
from app.logger import get_logger

logger = get_logger(__name__)

INVITE_LIFETIME = timedelta(days=7)


def _now() -> datetime:
    return datetime.now(UTC)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class InviteRepository:
    """Invites, stored by hash: the link itself is only known when it is created."""

    def __init__(self, mongo_client: MongoClient):
        self.mongo_client = mongo_client

    async def _collection(self):
        return await self.mongo_client.get_collection(DB_NAME, "invites")

    async def create(self, created_by: str) -> str:
        """Store a new Invite from the Admin ``created_by`` and return its token."""
        token = secrets.token_urlsafe(32)
        now = _now()
        collection = await self._collection()
        await collection.insert_one({
            "token_hash": _hash(token),
            "created_by": created_by,
            "created_at": now,
            "expires_at": now + INVITE_LIFETIME,
        })
        logger.info("Admin %s created an Invite", created_by)
        return token

    async def claim(self, token: str) -> dict | None:
        """Take the Invite out of the store, so nobody else can use it. None if
        it is unknown, used or expired. Give it back with ``restore`` if no
        User came of it."""
        collection = await self._collection()
        # The TTL index removes expired Invites too, but only about once a minute
        return await collection.find_one_and_delete({"token_hash": _hash(token), "expires_at": {"$gt": _now()}})

    async def restore(self, invite: dict) -> None:
        collection = await self._collection()
        await collection.insert_one(invite)
