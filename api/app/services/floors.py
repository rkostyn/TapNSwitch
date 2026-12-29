"""Each venue account owns a floor (``app.models.floor``), stored as one
document in ``floors``. A new account starts from the default layout. Every
lane has a UUID, mirrored into ``lane_links`` so a TV link resolves with one
lookup; regenerating it retires the old link."""
import re
import uuid

from pymongo.errors import DuplicateKeyError

from app.db.mongo import DB_NAME, MongoClient
from app.models.floor import Floor, FloorArena, FloorLane
from app.repositories.event_repository import EventRepository
from app.repositories.user_repository import UserRepository
from app.services.errors import ConflictError, NotFoundError
from app.venue import default_floor


async def _floors(mongo_client: MongoClient):
    return await mongo_client.get_collection(DB_NAME, "floors")


async def _links(mongo_client: MongoClient):
    return await mongo_client.get_collection(DB_NAME, "lane_links")


async def _sync_links(mongo_client: MongoClient, floor: Floor) -> None:
    """Make ``lane_links`` match the floor without touching kept lanes' links:
    add new ones, then drop those of removed (or regenerated) lanes. A TV
    looking its link up mid-edit always finds it."""
    links = await _links(mongo_client)
    lanes = [lane for arena in floor.arenas for lane in arena.lanes]
    for lane in lanes:
        await links.update_one(
            {"lane_uuid": lane.lane_uuid},
            {"$set": {"owner": floor.owner, "lane_id": lane.lane_id}},
            upsert=True,
        )
    await links.delete_many({"owner": floor.owner, "lane_uuid": {"$nin": [lane.lane_uuid for lane in lanes]}})


async def get_floor(mongo_client: MongoClient, owner: str) -> Floor:
    """``owner``'s floor, created from the default layout the first time.
    Lane UUIDs already issued to the owner (``lane_links``) are kept."""
    collection = await _floors(mongo_client)
    doc = await collection.find_one({"owner": owner}, {"_id": 0})
    if doc:
        floor = Floor(**doc)
    else:
        links = await _links(mongo_client)
        issued = {d["lane_id"]: d["lane_uuid"] async for d in links.find({"owner": owner}, {"_id": 0})}
        floor = default_floor(owner)
        for arena in floor.arenas:
            for lane in arena.lanes:
                lane.lane_uuid = issued.get(lane.lane_id) or str(uuid.uuid4())
        try:
            await collection.insert_one(floor.model_dump(exclude={"venue_name"}))
        except DuplicateKeyError:
            # Read for the first time twice at once: the unique owner index let one in, which adds the links
            floor = Floor(**await collection.find_one({"owner": owner}, {"_id": 0}))
        else:
            await _sync_links(mongo_client, floor)
    floor.venue_name = await venue_name(mongo_client, owner)
    return floor


async def save_floor(mongo_client: MongoClient, floor: Floor) -> Floor:
    """Store an edited floor; 409 if it changed since it was read."""
    collection = await _floors(mongo_client)
    result = await collection.update_one(
        {"owner": floor.owner, "version": floor.version},
        {"$set": {"arenas": [a.model_dump() for a in floor.arenas], "version": floor.version + 1}},
    )
    if result.matched_count != 1:
        raise ConflictError("The floor was changed on another device; reload and try again")
    floor.version += 1
    await _sync_links(mongo_client, floor)
    return floor


async def resolve_lane(mongo_client: MongoClient, lane_uuid: str) -> dict | None:
    """``{owner, lane_id, lane_uuid}`` for a TV link, or None if it is unknown."""
    return await (await _links(mongo_client)).find_one({"lane_uuid": lane_uuid}, {"_id": 0})


async def delete_floor(mongo_client: MongoClient, owner: str) -> None:
    await (await _floors(mongo_client)).delete_many({"owner": owner})
    await (await _links(mongo_client)).delete_many({"owner": owner})


async def venue_name(mongo_client: MongoClient, owner: str) -> str | None:
    """The Venue name ``owner`` set, or None: safe on a public screen."""
    doc = await UserRepository(mongo_client).get_user_doc(owner) or {}
    return doc.get("venue_name") or None


async def venue_label(mongo_client: MongoClient, owner: str) -> str:
    """What to call the Venue on a signed-in screen: its name, or the name it
    signs in with. Never for a public screen."""
    doc = await UserRepository(mongo_client).get_user_doc(owner) or {}
    return doc.get("venue_name") or doc.get("user_name") or owner


# ---------------------------------------------------------------------------
# Editing
# ---------------------------------------------------------------------------

def text_color_for(color: str) -> str:
    """Dark text on light colors, white on dark ones."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return "#111827" if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else "#ffffff"


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-") or "arena"


def _new_lane(floor: Floor, arena: FloorArena) -> FloorLane:
    taken = set(floor.lane_ids())
    n = 1
    while f"{arena.arena_id}-{n}" in taken:
        n += 1
    return FloorLane(lane_id=f"{arena.arena_id}-{n}", label=f"Lane {len(arena.lanes) + 1}", lane_uuid=str(uuid.uuid4()))


async def _arena_in_use(mongo_client: MongoClient, owner: str, arena_id: str) -> str | None:
    """The name of an open group on ``arena_id``, if any."""
    for event in await EventRepository(mongo_client).get_open_events(owner):
        if arena_id in event.arena_ids:
            return event.event_name or "a group"
    return None


async def _check_free(mongo_client: MongoClient, floor: Floor, arena: FloorArena) -> None:
    group = await _arena_in_use(mongo_client, floor.owner, arena.arena_id)
    if group:
        raise ConflictError(f"{arena.name} is in use by {group}; move or close that group first")


def _arena_or_404(floor: Floor, arena_id: str) -> FloorArena:
    arena = floor.arena(arena_id)
    if not arena:
        raise NotFoundError("Arena not found")
    return arena


async def add_arena(mongo_client: MongoClient, owner: str, name: str, color: str, lanes: int) -> Floor:
    floor = await get_floor(mongo_client, owner)
    base = _slug(name)
    arena_id, n = base, 2
    while floor.arena(arena_id):
        arena_id, n = f"{base}-{n}", n + 1
    arena = FloorArena(arena_id=arena_id, name=name.strip(), color=color, text_color=text_color_for(color))
    floor.arenas.append(arena)
    for _ in range(lanes):
        arena.lanes.append(_new_lane(floor, arena))
    return await save_floor(mongo_client, floor)


async def update_arena(mongo_client: MongoClient, owner: str, arena_id: str, name: str | None, color: str | None) -> Floor:
    floor = await get_floor(mongo_client, owner)
    arena = _arena_or_404(floor, arena_id)
    if name:
        arena.name = name.strip()
    if color:
        arena.color, arena.text_color = color, text_color_for(color)
    return await save_floor(mongo_client, floor)


async def remove_arena(mongo_client: MongoClient, owner: str, arena_id: str) -> Floor:
    floor = await get_floor(mongo_client, owner)
    arena = _arena_or_404(floor, arena_id)
    await _check_free(mongo_client, floor, arena)
    floor.arenas.remove(arena)
    return await save_floor(mongo_client, floor)


async def add_lane(mongo_client: MongoClient, owner: str, arena_id: str) -> Floor:
    floor = await get_floor(mongo_client, owner)
    arena = _arena_or_404(floor, arena_id)
    await _check_free(mongo_client, floor, arena)
    arena.lanes.append(_new_lane(floor, arena))
    return await save_floor(mongo_client, floor)


async def remove_lane(mongo_client: MongoClient, owner: str, lane_id: str) -> Floor:
    floor = await get_floor(mongo_client, owner)
    found = floor.lane(lane_id)
    if not found:
        raise NotFoundError("Lane not found")
    arena, lane = found
    if len(arena.lanes) == 1:
        raise ConflictError(f"{arena.name} needs at least one lane; remove the arena instead")
    await _check_free(mongo_client, floor, arena)
    arena.lanes.remove(lane)
    for i, other in enumerate(arena.lanes, start=1):
        other.label = f"Lane {i}"
    return await save_floor(mongo_client, floor)


async def regenerate_lane(mongo_client: MongoClient, owner: str, lane_id: str) -> str:
    floor = await get_floor(mongo_client, owner)
    found = floor.lane(lane_id)
    if not found:
        raise NotFoundError("Lane not found")
    found[1].lane_uuid = str(uuid.uuid4())
    await save_floor(mongo_client, floor)
    return found[1].lane_uuid
