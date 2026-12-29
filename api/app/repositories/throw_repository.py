import uuid
from datetime import UTC, datetime

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.db.mongo import DB_NAME, MongoClient
from app.logger import get_logger
from app.models.throw import Throw, ThrowEdit, ThrowGet, ThrowsGet, ThrowSubmit
from app.services.errors import ConflictError

logger = get_logger(__name__)

# A submit looks again when its Throw changed between the read and the write
_SUBMIT_RETRIES = 5

# A Throw being deleted no longer counts (``start_delete``)
_KEPT = {"is_being_removed": {"$ne": True}}


class ThrowRepository:
    def __init__(self, mongo_client: MongoClient):
        self.mongo_client = mongo_client

    async def _collection(self):
        return await self.mongo_client.get_collection(DB_NAME, "throws")

    async def submit_throw(self, throw_submit: ThrowSubmit, write_id: str | None = None) -> dict:
        """Store a Throw under its client-minted ``throw_id`` (one is minted if
        absent). The ``throw_id`` is an idempotency key: submitting it again
        stores nothing and returns the Throw already stored, with ``created``
        False. A ``throw_id`` stored for another Match is refused (409).
        ``write_id`` stamps the write, so only this one can be undone."""
        collection = await self._collection()
        write_id = write_id or str(uuid.uuid4())
        # A Round's Throw; Tie Breaker Throws are stored on their Match
        data = throw_submit.model_dump(exclude={"tie_breaker_attempt"})
        data["throw_id"] = data["throw_id"] or str(uuid.uuid4())
        data["write_id"] = write_id
        if data["timestamp"] is None:
            data["timestamp"] = datetime.now(UTC)
        for _ in range(_SUBMIT_RETRIES):
            existing = await collection.find_one({"throw_id": data["throw_id"]}, {"_id": 0})
            if existing is None:
                try:
                    await collection.insert_one(dict(data))
                except DuplicateKeyError:
                    # The same submit arrived twice at once: the unique throw_id index let one in
                    continue
                logger.info("Throw submitted: %s (player=%s)", data["throw_id"], throw_submit.player_id)
                return {"throw_id": data["throw_id"], "created": True}
            if existing["match_id"] != throw_submit.match_id:
                raise ConflictError("Throw id is already used by another Match")
            # Stamped anew, so the submit that stored it can no longer undo it.
            # No match: it was changed or undone since it was read, so look again
            kept = await collection.update_one(
                {"throw_id": existing["throw_id"], "write_id": existing.get("write_id")}, {"$set": {"write_id": write_id}},
            )
            if kept.matched_count:
                logger.info("Throw already stored: %s", existing["throw_id"])
                return {"throw_id": existing["throw_id"], "created": False}
        raise ConflictError("The Throw kept changing while it was sent; try again")

    async def get_throw_by_id(self, throw_get: ThrowGet) -> Throw | None:
        collection = await self._collection()
        doc = await collection.find_one({"throw_id": throw_get.throw_id}, {"_id": 0})
        if not doc:
            logger.warning("Throw not found: %s", throw_get.throw_id)
            return None
        logger.info("Throw found: %s", throw_get.throw_id)
        return Throw(**doc)

    async def edit_throw(self, throw_id: str, edit: ThrowEdit, write_id: str) -> dict | None:
        """Replace a Throw's score in one write, keeping its id and timestamp.
        Returns the stored Throw as it was, for ``put_back``; None if it is gone."""
        before = await self._write(throw_id, {**edit.model_dump(), "is_being_removed": False}, write_id)
        if before:
            logger.info("Throw edited: %s", throw_id)
        return before

    async def start_delete(self, throw_id: str, write_id: str) -> dict | None:
        """Take a Throw out of every score, before ``delete_written`` removes it.
        Returns the stored Throw as it was, for ``put_back``; None if it is gone."""
        return await self._write(throw_id, {"is_being_removed": True}, write_id)

    async def _write(self, throw_id: str, fields: dict, write_id: str) -> dict | None:
        collection = await self._collection()
        return await collection.find_one_and_update(
            {"throw_id": throw_id},
            {"$set": {**fields, "write_id": write_id}},
            projection={"_id": 0},
            return_document=ReturnDocument.BEFORE,
        )

    async def put_back(self, before: dict, write_id: str) -> None:
        """Undo the write ``write_id``: the Throw is ``before`` again, unless it
        was changed or deleted since."""
        collection = await self._collection()
        await collection.update_one(
            {"throw_id": before["throw_id"], "write_id": write_id},
            {"$set": {"write_id": None, "is_being_removed": False, **before}},
        )

    async def delete_written(self, throw_id: str, write_id: str) -> None:
        """Delete a Throw, unless it was changed since the write ``write_id``."""
        collection = await self._collection()
        result = await collection.delete_one({"throw_id": throw_id, "write_id": write_id})
        if result.deleted_count:
            logger.info("Throw deleted: %s", throw_id)

    async def delete_throw(self, throw_id: str) -> bool:
        collection = await self._collection()
        result = await collection.delete_one({"throw_id": throw_id})
        if result.deleted_count == 1:
            logger.info("Throw deleted: %s", throw_id)
            return True
        logger.warning("Delete matched no documents for throw_id: %s", throw_id)
        return False

    async def delete_throws_by_match_ids(self, match_ids: list[str]) -> int:
        if not match_ids:
            return 0
        collection = await self._collection()
        result = await collection.delete_many({"match_id": {"$in": match_ids}})
        logger.info("Deleted %d throws for %d match(es)", result.deleted_count, len(match_ids))
        return result.deleted_count

    async def delete_throws_by_event(self, event_id: str) -> int:
        collection = await self._collection()
        result = await collection.delete_many({"event_id": event_id})
        logger.info("Deleted %d throws for event %s", result.deleted_count, event_id)
        return result.deleted_count

    async def event_has_throws(self, event_id: str) -> bool:
        collection = await self._collection()
        return await collection.find_one({"event_id": event_id, **_KEPT}, {"_id": 0, "throw_id": 1}) is not None

    async def get_throws_by_criteria(self, throws_get: ThrowsGet) -> list[Throw]:
        collection = await self._collection()
        query = throws_get.model_dump(exclude_none=True)
        logger.info("Searching throws with %d filter(s)", len(query))
        results = [Throw(**doc) async for doc in collection.find({**query, **_KEPT}, {"_id": 0})]
        logger.info("Throw search returned %d result(s)", len(results))
        return results
