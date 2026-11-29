"""Events and lane links used to name their owner by user name (or not at all).
On startup, rewrite them to the user's id, so users can be renamed.

Idempotent: an owner that already is a user id is left alone. Events stored
before owners existed belong to their creator, or for Checkfront imports, to
the CHECKFRONT_OWNER user. An owner that matches no user is left unchanged
(the event is then visible to no account) and logged.
"""
from app.db.mongo import DB_NAME, MongoClient
from app.logger import get_logger
from app.settings import get_settings

logger = get_logger(__name__)


async def migrate_owners(mongo_client: MongoClient) -> None:
    users = await mongo_client.get_collection(DB_NAME, "users")
    by_name: dict[str, str] = {}
    ids: set[str] = set()
    async for doc in users.find({}, {"_id": 0, "user_id": 1, "user_name": 1}):
        ids.add(doc["user_id"])
        by_name[doc["user_name"]] = doc["user_id"]
    checkfront_owner = get_settings().checkfront_owner

    def to_id(name: str | None) -> str | None:
        if not name:
            return None
        return name if name in ids else by_name.get(name)

    events = await mongo_client.get_collection(DB_NAME, "events")
    moved = orphaned = 0
    async for doc in events.find({}, {"_id": 0}):
        owner = doc.get("owner")
        if owner in ids:
            continue
        if owner:
            new = to_id(owner)
        elif doc.get("source") == "checkfront":
            new = to_id(checkfront_owner)
        else:
            new = to_id(doc.get("created_by"))
        if new:
            await events.update_one({"event_id": doc["event_id"]}, {"$set": {"owner": new}})
            moved += 1
        else:
            orphaned += 1

    links = await mongo_client.get_collection(DB_NAME, "lane_links")
    async for doc in links.find({}, {"_id": 0}):
        if doc.get("owner") not in ids and to_id(doc.get("owner")):
            await links.update_one({"lane_uuid": doc["lane_uuid"]}, {"$set": {"owner": to_id(doc["owner"])}})

    if moved:
        logger.info("Set the owner of %d event(s) to user ids", moved)
    if orphaned:
        logger.warning("%d event(s) have no owner that matches a user; set CHECKFRONT_OWNER for old Checkfront imports", orphaned)
