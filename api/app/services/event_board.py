"""The public tournament board: what is on each of an event's lanes, who is
on deck, and the standings."""
from app.db.mongo import MongoClient
from app.db.redis import RedisClient
from app.models.throw import ThrowsGet
from app.repositories.event_repository import EventRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.throw_repository import ThrowRepository
from app.services.event_stages import get_event_or_404
from app.services.floors import get_floor
from app.services.lane_status import (
    DEFAULT_TV_IDLE_MINUTES,
    describe,
    live_or_idle,
    next_on_lane,
    now_on_lane,
    snapshot_key,
    tv_idle_minutes,
)
from app.services.tournament import compute_swiss_standings
from app.venue import default_floor


async def event_board(mongo_client: MongoClient, redis_client: RedisClient, event_id: str) -> dict:
    event = await get_event_or_404(EventRepository(mongo_client), event_id)
    matches = await MatchRepository(mongo_client).get_matches_by_event(event_id)
    names = {p.player_id: p.name for p in event.roster}

    lanes = []
    claimed: set[str] = set()
    floor = await get_floor(mongo_client, event.owner) if event.owner else default_floor()
    idle = await tv_idle_minutes(mongo_client, event.owner) if event.owner else DEFAULT_TV_IDLE_MINUTES
    for lane_id in floor.lanes_for(event.arena_ids):
        stored = await redis_client.get(snapshot_key(event.owner, lane_id)) if event.owner else None
        live = live_or_idle(stored, idle)
        now = now_on_lane(matches, lane_id, live)
        if now:
            claimed.add(now.match_id)
        on_deck = next_on_lane(event, matches, lane_id, claimed)
        if on_deck:
            claimed.add(on_deck.match_id)
        arena = floor.lane(lane_id)[0]
        lanes.append({
            "lane_id": lane_id,
            "lane_label": floor.lane_label(lane_id),
            "arena_color": arena.color,
            "arena_text_color": arena.text_color,
            "now": describe(event, now, floor),
            "on_deck": describe(event, on_deck, floor),
        })

    # Always worked out from the results as they stand, so the board is never
    # behind a saved copy; "final" once a coach has generated the scores
    swiss = [m for m in matches if m.match_type == "swiss"]
    throws = await ThrowRepository(mongo_client).get_throws_by_criteria(ThrowsGet(event_id=event_id)) if swiss else []
    standings = compute_swiss_standings(event.player_ids("active", "left"), swiss, throws, names)
    final = event.standings_generated_at is not None
    for row in standings:
        row["name"] = names.get(row["player"], row["player"])

    bracket = [
        {
            **describe(event, m, floor),
            "round": m.bracket_round,
            "slot": m.bracket_slot,
            "winner": names.get(m.winner_id, m.winner_id) if m.winner_id else None,
            "is_finished": m.is_finished,
            "is_locked": m.is_locked,
        }
        for m in sorted(matches, key=lambda m: (m.bracket_round or 0, m.bracket_slot or 0))
        if m.match_type == "bracket"
    ]

    return {
        "event_id": event.event_id,
        # Single elimination, round by round; empty until the bracket is generated
        "bracket": bracket,
        "event_name": event.event_name,
        "event_type": event.event_type,
        "is_finished": event.is_finished,
        "lanes": lanes,
        "standings": standings,
        "standings_final": final,
        # How many of the top of the standings make the bracket; None: everyone
        "bracket_size": event.bracket_size,
    }
