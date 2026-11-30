"""Which lane each match is thrown on. When a group is on one or more arenas,
its matches not yet started are dealt round its lanes in the order they will
be played, so each lane has a fixed queue and "next on this lane" is exact."""
from app.db.mongo import MongoClient
from app.models.event import Event
from app.models.match import Match
from app.repositories.match_repository import MatchRepository
from app.services.floors import get_floor


def queue_order(event: Event):
    """Sort key for the order matches are played: group stage first, then the
    bracket round by round; within that, late throwers' matches last."""
    late = set(event.late_players)

    def key(m: Match):
        delayed = m.player_1_id in late or m.player_2_id in late
        return (m.match_type == "bracket", m.bracket_round or 0, delayed, m.sequence)
    return key


async def event_lane_ids(mongo_client: MongoClient, event: Event) -> list[str]:
    """The lanes of the arenas the event is on, in order."""
    if not event.owner or not event.arena_ids:
        return []
    return (await get_floor(mongo_client, event.owner)).lanes_for(event.arena_ids)


async def deal_onto_lanes(mongo_client: MongoClient, event: Event) -> None:
    """Deal the event's matches not yet started round its lanes (none: no lane).
    A match open on a device or finished keeps its lane."""
    lanes = await event_lane_ids(mongo_client, event)
    repo = MatchRepository(mongo_client)
    matches = await repo.get_matches_by_event(event.event_id)
    pending = sorted((m for m in matches if not m.is_finished and not m.is_locked), key=queue_order(event))
    for i, match in enumerate(pending):
        lane = lanes[i % len(lanes)] if lanes else None
        if match.arena_id != lane:
            await repo.set_lane(match.match_id, lane)
