"""Which lane each match is thrown on. When a group is on one or more arenas,
its matches not yet started are dealt onto its lanes in the order they will
be played, so each lane has a fixed queue and "next on this lane" is exact."""
from collections import Counter

from app.db.mongo import MongoClient
from app.logger import get_logger
from app.models.event import Event
from app.models.match import Match
from app.repositories.event_repository import EventRepository
from app.repositories.match_repository import MatchRepository
from app.services.floors import get_floor

logger = get_logger(__name__)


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


# Passes over an Event whose Arenas or Matches change while they are dealt
_DEAL_PASSES = 5


def _deal(matches: list[Match], lanes: list[str], event: Event, *, again: bool) -> list[tuple[Match, str | None]]:
    """The Lane of each waiting Match that needs one: those on none of ``lanes``,
    or with ``again`` all of them. In the order they are played, each goes to the
    shortest Lane Queue, counting a Match being thrown (the first such Lane when level)."""
    unfinished = [m for m in matches if not m.is_finished]
    new = [m for m in unfinished if not m.is_locked and (again or m.arena_id not in lanes)]
    dealt = {m.match_id for m in new}
    queued = Counter(m.arena_id for m in unfinished if m.match_id not in dealt)
    moves = []
    for match in sorted(new, key=queue_order(event)):
        lane = min(lanes, key=lambda lane: queued[lane]) if lanes else None
        queued[lane] += 1
        moves.append((match, lane))
    return moves


async def deal_onto_lanes(mongo_client: MongoClient, event_id: str, *, again: bool = False) -> None:
    """Deal the Event's Matches not yet started onto its Lanes (none: no Lane).
    Those already on one of its Lanes keep it, unless ``again``. A Match open on
    a Client or finished always keeps its Lane.

    Call it under ``lanes.arena_assignment_lock``. Should that expire part way,
    a Match opened or dealt meanwhile is left alone, and if the Event was moved
    meanwhile its Matches are dealt onto the Arenas it is on now."""
    events, repo = EventRepository(mongo_client), MatchRepository(mongo_client)
    for _ in range(_DEAL_PASSES):
        event = await events.get_event(event_id)
        if event is None or event.is_finished:
            return
        lanes = await event_lane_ids(mongo_client, event)
        settled = True
        for match, lane in _deal(await repo.get_matches_by_event(event_id), lanes, event, again=again):
            if match.arena_id != lane and not await repo.set_lane(match, lane):
                settled = False
        now = await events.get_event(event_id)
        if settled and now and now.arena_ids == event.arena_ids:
            return
        again = False
    logger.warning("Event %s kept changing while its matches were dealt", event_id)
