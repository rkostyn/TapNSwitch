import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.db.redis import RedisClient
from app.models.event import Event
from app.models.floor import Floor
from app.models.lane import ArenaCard, LaneBoard, LaneGroup, LaneInfo, Venue, VenueArena
from app.repositories.event_repository import EventRepository
from app.services.errors import ConflictError
from app.services.floors import get_floor
from app.services.lane_dealing import deal_onto_lanes
from app.venue import VENUE_NAME, default_floor

# Assignments are check-then-write across several event documents, which a
# single Mongo update cannot make atomic (and the standalone deployment has no
# multi-document transactions). Every assignment therefore runs under one
# short Redis lock. Nothing else claims arenas: finishing an event only frees
# them, and the admin PATCH allowlist excludes arena_ids.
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
    return LaneBoard(venue=floor.venue_name or VENUE_NAME, arenas=arenas, waiting=waiting)


@asynccontextmanager
async def arena_assignment_lock(redis_client: RedisClient, owner: str | None = None) -> AsyncIterator[None]:
    """One assignment at a time per floor."""
    key = f"{ARENA_LOCK_KEY}:{owner}" if owner else ARENA_LOCK_KEY
    deadline = time.monotonic() + ARENA_LOCK_WAIT_SECONDS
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
        updated = await _assign_unlocked(repo, event, wanted)
    # The group's matches follow it onto its new lanes
    if wanted != event.arena_ids:
        await deal_onto_lanes(repo.mongo_client, updated)
    return updated


async def _assign_unlocked(repo: EventRepository, event: Event, wanted: list[str]) -> Event:
    # Only events on the same floor can clash
    open_events = await repo.get_open_events(event.owner)
    for other in open_events:
        if other.event_id == event.event_id:
            continue
        taken = set(other.arena_ids)
        clash = next((arena_id for arena_id in wanted if arena_id in taken), None)
        if clash:
            raise ArenaOccupiedError(clash, other)
    updated = await repo.update_event_fields(event.event_id, {"arena_ids": wanted})
    if not updated:
        raise ValueError("Event not found")
    return updated
