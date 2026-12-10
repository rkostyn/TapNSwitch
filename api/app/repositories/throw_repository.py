import uuid
from datetime import UTC, datetime

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.db.mongo import DB_NAME, MongoClient
from app.logger import get_logger
from app.models.throw import Throw, ThrowEdit, ThrowGet, ThrowsGet, ThrowSubmit
from app.services.errors import ConflictError

logger = get_logger(__name__)


class ThrowRepository:
    def __init__(self, mongo_client: MongoClient):
        self.mongo_client = mongo_client

    async def _collection(self):
        return await self.mongo_client.get_collection(DB_NAME, "throws")

    async def submit_throw(self, throw_submit: ThrowSubmit) -> dict:
        """Store a Throw under its client-minted ``throw_id`` (one is minted if
        absent). The ``throw_id`` is an idempotency key: submitting it again
        stores nothing and returns the Throw already stored. A ``throw_id``
        stored for another Match is refused (409)."""
        collection = await self._collection()
        # A Round's Throw; Tie Breaker Throws are stored on their Match
        data = throw_submit.model_dump(exclude={"tie_breaker_attempt"})
        data["throw_id"] = data["throw_id"] or str(uuid.uuid4())
        if data["timestamp"] is None:
            data["timestamp"] = datetime.now(UTC)
        existing = await collection.find_one({"throw_id": data["throw_id"]}, {"_id": 0})
        if existing is None:
            try:
                await collection.insert_one(data)
            except DuplicateKeyError:
                # The same submit arrived twice at once: the unique throw_id index let one in
                existing = await collection.find_one({"throw_id": data["throw_id"]}, {"_id": 0})
                if existing is None:
                    raise
        if existing is not None:
            if existing["match_id"] != throw_submit.match_id:
                raise ConflictError("Throw id is already used by another Match")
            logger.info("Throw already stored: %s", data["throw_id"])
            return {"throw_id": existing["throw_id"]}
        logger.info("Throw submitted: %s (player=%s)", data["throw_id"], throw_submit.player_id)
        return {"throw_id": data["throw_id"]}

    async def get_throw_by_id(self, throw_get: ThrowGet) -> Throw | None:
        collection = await self._collection()
        doc = await collection.find_one({"throw_id": throw_get.throw_id}, {"_id": 0})
        if not doc:
            logger.warning("Throw not found: %s", throw_get.throw_id)
            return None
        logger.info("Throw found: %s", throw_get.throw_id)
        return Throw(**doc)

    async def edit_throw(self, throw_id: str, edit: ThrowEdit) -> Throw | None:
        """Replace a Throw's score in one write, keeping its id and timestamp."""
        collection = await self._collection()
        doc = await collection.find_one_and_update(
            {"throw_id": throw_id},
            {"$set": edit.model_dump()},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
        if doc:
            logger.info("Throw edited: %s", throw_id)
        return Throw(**doc) if doc else None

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
        return await collection.find_one({"event_id": event_id}, {"_id": 0, "throw_id": 1}) is not None

    async def get_throws_by_criteria(self, throws_get: ThrowsGet) -> list[Throw]:
        collection = await self._collection()
        query = throws_get.model_dump(exclude_none=True)
        logger.info("Searching throws with %d filter(s)", len(query))
        results = [Throw(**doc) async for doc in collection.find(query, {"_id": 0})]
        logger.info("Throw search returned %d result(s)", len(results))
        return results
