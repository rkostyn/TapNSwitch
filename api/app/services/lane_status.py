"""What is happening on one lane: the match being thrown there (as published by
the scoring iPad) and the match up next, for lane TVs, the scoreboard and the
tournament board."""
from app.db.mongo import MongoClient
from app.db.redis import RedisClient
from app.models.event import Event
from app.models.match import Match
from app.repositories.event_repository import EventRepository
from app.repositories.match_repository import MatchRepository
from app.services.floors import venue_name
from app.venue import ARENA_BY_ID, lane_label, lanes_for_arena_ids

# A scoring iPad's live snapshot outlives a long match, then lapses so an
# abandoned lane goes back to "next up".
SNAPSHOT_TTL_SECONDS = 3 * 60 * 60


def snapshot_key(owner: str, lane_id: str) -> str:
    return f"tv:lane:{owner}:{lane_id}"


def arena_of(lane_id: str) -> str:
    return lane_id.rsplit("-", 1)[0]


def _name(event: Event, player_id: str | None) -> str:
    if not player_id:
        return "TBD"
    if player_id == "__ghost__":
        return "Ghost"
    return next((p.name for p in event.roster if p.player_id == player_id), player_id)


def describe(event: Event, match: Match | None) -> dict | None:
    if match is None:
        return None
    return {
        "match_id": match.match_id,
        "player1": _name(event, match.player_1_id),
        "player2": _name(event, match.player_2_id),
        "stage": match.match_type,
        "lane_id": match.arena_id,
        "lane_label": lane_label(match.arena_id),
    }


def _queue_order(event: Event):
    late = set(event.late_players)

    def key(m: Match):
        delayed = m.player_1_id in late or m.player_2_id in late
        return (m.match_type == "bracket", m.bracket_round or 0, delayed, m.sequence)
    return key


def next_on_lane(event: Event, matches: list[Match], lane_id: str, exclude: set[str] = frozenset()) -> Match | None:
    """The match that throws next on ``lane_id``. Matches dealt onto this lane
    come first. Matches not dealt onto any lane (everyday groups) are shared
    out across the group's lanes in order: the first lane gets the first one,
    the second lane the second, and so on."""
    pending = sorted(
        (
            m for m in matches
            if not m.is_finished and not m.is_locked and m.player_1_id and m.player_2_id
            and m.match_id not in exclude
        ),
        key=_queue_order(event),
    )
    dealt = [m for m in pending if m.arena_id == lane_id]
    if dealt:
        return dealt[0]
    lanes = lanes_for_arena_ids(event.arena_ids)
    shared = [m for m in pending if not m.arena_id]
    if lane_id not in lanes:
        return None
    index = lanes.index(lane_id)
    return shared[index] if index < len(shared) else None


def now_on_lane(matches: list[Match], lane_id: str, live: dict | None) -> Match | None:
    """The match being thrown: the one the lane's iPad publishes, else a match
    dealt onto this lane that a device has open."""
    by_id = {m.match_id: m for m in matches}
    if live and live.get("match_id") in by_id:
        return by_id[live["match_id"]]
    return next((m for m in matches if m.arena_id == lane_id and m.is_locked and not m.is_finished), None)


async def lane_state(mongo_client: MongoClient, redis_client: RedisClient, owner: str, lane_id: str) -> dict:
    live = await redis_client.get(snapshot_key(owner, lane_id))
    arena = ARENA_BY_ID.get(arena_of(lane_id))
    events = [e for e in await EventRepository(mongo_client).get_open_events(owner) if arena_of(lane_id) in e.arena_ids]
    match_repo = MatchRepository(mongo_client)
    upcoming = None
    group = None
    for event in events:
        matches = await match_repo.get_matches_by_event(event.event_id)
        now = now_on_lane(matches, lane_id, live)
        exclude = {now.match_id} if now else set()
        found = next_on_lane(event, matches, lane_id, exclude)
        if found or group is None:
            group = event
            upcoming = describe(event, found)
        if found:
            break
    return {
        "lane_id": lane_id,
        "lane_label": lane_label(lane_id),
        "arena_name": arena.name if arena else lane_id,
        "arena_color": arena.color if arena else "#333333",
        "arena_text_color": arena.text_color if arena else "#ffffff",
        "venue": await venue_name(mongo_client, owner),
        "group": group.event_name if group else None,
        "live": live,
        "next": upcoming,
    }
