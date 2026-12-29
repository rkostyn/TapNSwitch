import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from pymongo.errors import DuplicateKeyError

from app.db.mongo import MongoClient
from app.db.redis import RedisClient
from app.models.event import Event
from app.models.floor import Floor
from app.models.lane import ArenaCard, LaneBoard, LaneGroup, LaneInfo, Venue, VenueArena
from app.repositories.event_repository import EventRepository
from app.services.errors import ConflictError
from app.services.floors import get_floor, venue_label
from app.services.lane_dealing import deal_onto_lanes
from app.venue import VENUE_NAME, default_floor

# Assignments are check-then-write across several event documents, which a
# single Mongo update cannot make atomic (and the standalone deployment has no
# multi-document transactions). Every assignment therefore runs under one
# short Redis lock, and so does every deal of matches onto lanes. Nothing else
# claims arenas: finishing an event only frees them, and the admin PATCH
# allowlist excludes arena_ids. The lock can expire on a slow assignment, so the
# write itself is refused if the event moved meanwhile, or if another open event
# has the arena (the unique index on events' owner and arena_ids).
ARENA_LOCK_KEY = "lock:arena_assignment"
ARENA_LOCK_TTL_SECONDS = 10
ARENA_LOCK_WAIT_SECONDS = 3.0


class ArenaOccupiedError(Exception):
    def __init__(self, arena_id: str, event: Event):
        self.arena_id = arena_id
        self.event = event
        label = event.event_name or "another group"
        super().__init__(f"{arena_id.title()} is already used by {label}")


def as_lane_group(event: Event) -> LaneGroup:
    return LaneGroup(
        event_id=event.event_id,
        event_name=event.event_name,
        event_type=event.event_type,
        players=event.players,
        roster=event.roster,
        source=event.source,
        checkfront_booking_code=event.checkfront_booking_code,
        booking_cancelled_at=event.booking_cancelled_at,
        start_timestamp=event.start_timestamp,
        checkfront_qty=event.checkfront_qty,
        suggested_arena_count=event.suggested_arena_count,
        suggested_arena_ids=event.suggested_arena_ids,
        arena_ids=event.arena_ids,
    )


def venue_arenas(floor: Floor | None = None) -> list[VenueArena]:
    floor = floor or default_floor()
    return [
        VenueArena(
            arena_id=arena.arena_id,
            name=arena.name,
            color=arena.color,
            text_color=arena.text_color,
            lanes=[LaneInfo(lane_id=lane.lane_id, label=lane.label) for lane in arena.lanes],
        )
        for arena in floor.arenas
    ]


def venue_layout() -> Venue:
    """The default layout, for signed-out screens."""
    return Venue(venue=VENUE_NAME, arenas=venue_arenas())


async def build_lane_board(repo: EventRepository, owner: str) -> LaneBoard:
    """``owner``'s floor with the open group on each arena."""
    floor = await get_floor(repo.mongo_client, owner)
    open_events = await repo.get_open_events(owner)
    by_arena: dict[str, Event] = {}
    waiting: list[LaneGroup] = []
    for event in open_events:
        if event.arena_ids:
            for arena_id in event.arena_ids:
                by_arena.setdefault(arena_id, event)
        else:
            waiting.append(as_lane_group(event))

    arenas = [
        ArenaCard(
            **arena.model_dump(),
            group=as_lane_group(by_arena[arena.arena_id]) if arena.arena_id in by_arena else None,
        )
        for arena in venue_arenas(floor)
    ]
    return LaneBoard(venue=await venue_label(repo.mongo_client, owner), arenas=arenas, waiting=waiting)


@asynccontextmanager
async def arena_assignment_lock(
    redis_client: RedisClient, owner: str | None = None, wait_seconds: float | None = None,
) -> AsyncIterator[None]:
    """One assignment or deal at a time per floor."""
    key = f"{ARENA_LOCK_KEY}:{owner}" if owner else ARENA_LOCK_KEY
    deadline = time.monotonic() + (ARENA_LOCK_WAIT_SECONDS if wait_seconds is None else wait_seconds)
    while (token := await redis_client.acquire_lock(key, ARENA_LOCK_TTL_SECONDS)) is None:
        if time.monotonic() >= deadline:
            raise ConflictError("Another arena assignment is in progress; try again")
        await asyncio.sleep(0.05)
    try:
        yield
    finally:
        await redis_client.release_lock(key, token)


async def assign_event_arenas(
    repo: EventRepository,
    redis_client: RedisClient,
    event: Event,
    arena_ids: list[str],
) -> Event:
    floor = await get_floor(repo.mongo_client, event.owner) if event.owner else default_floor()
    wanted = floor.normalize(arena_ids)
    async with arena_assignment_lock(redis_client, event.owner):
        updated, moved = await _assign_unlocked(repo, event, wanted)
        # The Event's matches follow it onto its new lanes
        await deal_onto_lanes(repo.mongo_client, event.event_id, again=moved)
    return updated


async def deal_new_matches(mongo_client: MongoClient, redis_client: RedisClient, event: Event) -> None:
    """Deal matches just added to ``event`` onto the lanes of the arenas it is on
    by now. They are already stored, so this waits out a lock left behind."""
    wait = ARENA_LOCK_TTL_SECONDS + ARENA_LOCK_WAIT_SECONDS
    async with arena_assignment_lock(redis_client, event.owner, wait):
        await deal_onto_lanes(mongo_client, event.event_id)


async def _check_arenas_free(repo: EventRepository, event: Event, wanted: list[str]) -> None:
    # Only events on the same floor can clash
    for other in await repo.get_open_events(event.owner):
        if other.event_id == event.event_id:
            continue
        taken = set(other.arena_ids)
        clash = next((arena_id for arena_id in wanted if arena_id in taken), None)
        if clash:
            raise ArenaOccupiedError(clash, other)


async def _assign_unlocked(repo: EventRepository, event: Event, wanted: list[str]) -> tuple[Event, bool]:
    """The event on its ``wanted`` arenas, and whether that moved it."""
    current = await repo.get_event(event.event_id)
    if not current:
        raise ValueError("Event not found")
    await _check_arenas_free(repo, event, wanted)
    try:
        updated = await repo.move_to_arenas(event.event_id, current.arena_ids, wanted)
    except DuplicateKeyError:
        # Another event took one of them since the check: the lock had expired
        await _check_arenas_free(repo, event, wanted)
        updated = None
    if not updated:
        raise ConflictError("The event or its arenas changed on another Client; try again")
    return updated, wanted != current.arena_ids
