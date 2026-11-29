"""Each user (venue account) owns a floor: the colored arenas of ``app.venue``
and their lanes. Every lane on every floor has a UUID, which is the TV deep
link for that lane; regenerating it retires the old link."""
import uuid

from app.db.mongo import DB_NAME, MongoClient
from app.repositories.user_repository import UserRepository
from app.venue import ARENAS, lane_label

ALL_LANE_IDS = [lane.lane_id for arena in ARENAS for lane in arena.lanes]


async def _collection(mongo_client: MongoClient):
    return await mongo_client.get_collection(DB_NAME, "lane_links")


async def lane_links(mongo_client: MongoClient, owner: str) -> list[dict]:
    """Every lane of ``owner``'s floor with its UUID, creating missing ones."""
    collection = await _collection(mongo_client)
    known = {doc["lane_id"]: doc async for doc in collection.find({"owner": owner}, {"_id": 0})}
    links = []
    for lane_id in ALL_LANE_IDS:
        doc = known.get(lane_id)
        if doc is None:
            doc = {"lane_uuid": str(uuid.uuid4()), "owner": owner, "lane_id": lane_id}
            await collection.insert_one(dict(doc))
        links.append({**doc, "label": lane_label(lane_id)})
    return links


async def resolve_lane(mongo_client: MongoClient, lane_uuid: str) -> dict | None:
    """``{owner, lane_id, lane_uuid}`` for a TV link, or None if it is unknown."""
    collection = await _collection(mongo_client)
    return await collection.find_one({"lane_uuid": lane_uuid}, {"_id": 0})


async def regenerate_lane(mongo_client: MongoClient, owner: str, lane_id: str) -> str:
    collection = await _collection(mongo_client)
    new_uuid = str(uuid.uuid4())
    await lane_links(mongo_client, owner)
    await collection.update_one({"owner": owner, "lane_id": lane_id}, {"$set": {"lane_uuid": new_uuid}})
    return new_uuid


async def delete_floor(mongo_client: MongoClient, owner: str) -> None:
    await (await _collection(mongo_client)).delete_many({"owner": owner})


async def venue_name(mongo_client: MongoClient, owner: str) -> str:
    doc = await UserRepository(mongo_client).get_user_doc_by_name(owner)
    return (doc or {}).get("venue_name") or owner
