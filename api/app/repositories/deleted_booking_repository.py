from datetime import UTC, datetime

from app.db.mongo import DB_NAME, MongoClient


class DeletedBookingRepository:
    """The Bookings whose Event was deleted, so Sync and webhooks don't create
    it again. Forgotten after a year (TTL index), as Events are."""

    def __init__(self, mongo_client: MongoClient):
        self.mongo_client = mongo_client

    async def _collection(self):
        return await self.mongo_client.get_collection(DB_NAME, "deleted_bookings")

    async def remember(self, owner: str, source: str, booking_ids: list[str]) -> None:
        """Remember the User ``owner``'s Bookings. ``source`` is the Event's:
        two booking systems may use the same ids."""
        collection = await self._collection()
        for booking_id in booking_ids:
            await collection.update_one(
                {"owner": owner, "source": source, "booking_id": booking_id},
                {"$set": {"timestamp": datetime.now(UTC)}},
                upsert=True,
            )

    async def is_remembered(self, owner: str, source: str, booking_id: str) -> bool:
        collection = await self._collection()
        return await collection.find_one({"owner": owner, "source": source, "booking_id": booking_id}) is not None

    async def forget_all(self, owner: str) -> None:
        collection = await self._collection()
        await collection.delete_many({"owner": owner})
