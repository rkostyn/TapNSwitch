"""What is happening on one lane: the match being thrown there (as published by
the scoring iPad) and the match up next, for lane TVs, the scoreboard and the
tournament board."""
import json
import time
from datetime import UTC, datetime

from app.db.mongo import MongoClient
from app.db.redis import RedisClient
from app.models.event import Event
from app.models.floor import Floor
from app.models.match import Match
from app.repositories.event_repository import EventRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.user_repository import UserRepository
from app.services.floors import get_floor
from app.services.lane_dealing import queue_order

# Snapshots outlive the longest TV timeout; the timeout itself is applied when
# the lane's state is read, so it can change without touching stored data.
SNAPSHOT_TTL_SECONDS = 25 * 60 * 60
DEFAULT_TV_IDLE_MINUTES = 60


def snapshot_key(owner: str, lane_id: str) -> str:
    return f"tv:lane:{owner}:{lane_id}"


def _name(event: Event, player_id: str | None) -> str:
    if not player_id:
        return "TBD"
    if player_id == "__ghost__":
        return "Ghost"
    return next((p.name for p in event.roster if p.player_id == player_id), player_id)


def describe(event: Event, match: Match | None, floor: Floor) -> dict | None:
    if match is None:
        return None
    return {
        "match_id": match.match_id,
        "player1": _name(event, match.player_1_id),
        "player2": _name(event, match.player_2_id),
        "stage": match.match_type,
        "lane_id": match.arena_id,
        "lane_label": floor.lane_label(match.arena_id),
    }


def next_on_lane(event: Event, matches: list[Match], lane_id: str, exclude: set[str] = frozenset()) -> Match | None:
    """The match that throws next on ``lane_id``: the first match dealt onto it
    that both throwers are decided for and no device has open."""
    return next(
        (
            m for m in sorted(matches, key=queue_order(event))
            if m.arena_id == lane_id and not m.is_finished and not m.is_locked
            and m.player_1_id and m.player_2_id and m.match_id not in exclude
        ),
        None,
    )


def now_on_lane(
    matches: list[Match], lane_id: str, snapshot: dict | None, idle_minutes: int, now: float | None = None,
) -> Match | None:
    """The match being thrown: of those dealt onto this lane, the one its
    Client publishes, else one a Client has open. None of them once it has gone
    ``idle_minutes`` without a score, as on the lane's TV; for a match with
    nothing published, since it was opened."""
    now = time.time() if now is None else now
    dealt = [m for m in matches if m.arena_id == lane_id]
    published = next((m for m in dealt if snapshot and m.match_id == snapshot.get("match_id")), None)
    if published and live_or_idle(snapshot, idle_minutes, now):
        return published
    return next(
        (
            m for m in dealt
            if m.is_locked and not m.is_finished and m is not published
            and not _idle(_timestamp(m.locked_at), idle_minutes, now)
        ),
        None,
    )


def _timestamp(moment: datetime | None) -> float | None:
    if moment is None:
        return None
    # MongoDB hands times back without a timezone; they are UTC
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).timestamp()


def _idle(since: float | None, idle_minutes: int, now: float) -> bool:
    """``since`` is longer ago than the lane TV timeout (0: never)."""
    return bool(idle_minutes) and since is not None and now - since > idle_minutes * 60


def score_signature(snapshot: dict) -> str:
    """What counts as "a score" for the TV timeout: the throws and round totals."""
    return json.dumps([snapshot.get(k) for k in ("leftScores", "rightScores", "roundRows", "gameWinner")], default=str)


def stamp_snapshot(snapshot: dict, previous: dict | None, now: float | None = None) -> dict:
    """The snapshot to store: ``scored_at`` moves only when the score changed."""
    now = time.time() if now is None else now
    sig = score_signature(snapshot)
    same = previous is not None and previous.get("score_sig") == sig
    return {**snapshot, "score_sig": sig, "scored_at": previous["scored_at"] if same else now}


def live_or_idle(live: dict | None, idle_minutes: int, now: float | None = None) -> dict | None:
    """The live snapshot, or None once it has gone ``idle_minutes`` without a score."""
    if not live:
        return None
    now = time.time() if now is None else now
    if _idle(float(live.get("scored_at") or 0), idle_minutes, now):
        return None
    return {k: v for k, v in live.items() if k != "score_sig"}


async def tv_idle_minutes(mongo_client: MongoClient, owner: str) -> int:
    doc = await UserRepository(mongo_client).get_user_doc(owner) or {}
    value = doc.get("tv_idle_minutes")
    return DEFAULT_TV_IDLE_MINUTES if value is None else int(value)


async def lane_state(mongo_client: MongoClient, redis_client: RedisClient, owner: str, lane_id: str) -> dict:
    floor = await get_floor(mongo_client, owner)
    found = floor.lane(lane_id)
    arena = found[0] if found else None
    idle = await tv_idle_minutes(mongo_client, owner)
    snapshot = await redis_client.get(snapshot_key(owner, lane_id))
    events = [e for e in await EventRepository(mongo_client).get_open_events(owner) if arena and arena.arena_id in e.arena_ids]
    match_repo = MatchRepository(mongo_client)
    upcoming = None
    group = None
    for event in events:
        matches = await match_repo.get_matches_by_event(event.event_id)
        now = now_on_lane(matches, lane_id, snapshot, idle)
        found_next = next_on_lane(event, matches, lane_id, {now.match_id} if now else set())
        if found_next or group is None:
            group = event
            upcoming = describe(event, found_next, floor)
        if found_next:
            break
    return {
        "lane_id": lane_id,
        "lane_label": floor.lane_label(lane_id),
        "arena_name": arena.name if arena else lane_id,
        "arena_color": arena.color if arena else "#333333",
        "arena_text_color": arena.text_color if arena else "#ffffff",
        # Public, so only a Venue name that was set, never the sign-in name or user id
        "venue": floor.venue_name,
        "group": group.event_name if group else None,
        # None: the TV shows its "waiting for match" screen
        "live": live_or_idle(snapshot, idle),
        "next": upcoming,
    }
