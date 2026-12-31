"""Running an event's stages: swiss schedule, late entries, standings, bracket.

``app.services.tournament`` holds the pure pairing/standings/bracket logic;
this module loads and stores what that logic needs. Errors are raised as
``app.services.errors`` domain errors with the API's detail messages.
"""
from datetime import UTC, datetime

from app.db.mongo import MongoClient
from app.db.redis import RedisClient
from app.logger import get_logger
from app.models.event import Event, EventType, default_pairing_style
from app.models.match import Match
from app.models.ruleset import Ruleset
from app.models.throw import ThrowsGet
from app.repositories.documents import new_match_document
from app.repositories.event_repository import EventRepository, event_type_condition
from app.repositories.match_repository import MatchRepository
from app.repositories.throw_repository import ThrowRepository
from app.services.errors import ConflictError, LockedError, NotFoundError
from app.services.lanes import deal_new_matches
from app.services.swiss import had_ghost_match, match_wins, pair_round, played_pairs
from app.services.tournament import (
    GHOST_PLAYER_ID,
    build_bracket_matches,
    build_late_entry_pairings,
    build_round_robin_pairings,
    compute_swiss_standings,
    late_entry_quota,
)

logger = get_logger(__name__)


async def get_event_or_404(repo: EventRepository, event_id: str) -> Event:
    event = await repo.get_event(event_id)
    if not event:
        raise NotFoundError("Event not found")
    return event


async def get_open_event(repo: EventRepository, event_id: str) -> Event:
    event = await get_event_or_404(repo, event_id)
    if event.is_finished:
        raise LockedError("Event is finished")
    return event


def swiss_match_docs(
    event_id: str,
    pairings: list[tuple[str, str]],
    rounds_per_match: int,
    now: datetime,
    start_sequence: int = 1,
    lane_ids: list[str] | None = None,
    swiss_round: int | None = None,
    *,
    ruleset: Ruleset,
) -> list[dict]:
    """Match documents for a swiss schedule, on the Event's ``ruleset``. With
    ``lane_ids`` (even empty), each match gets an ``arena_id``, dealt
    round-robin onto the lanes."""
    docs = []
    for i, (p1, p2) in enumerate(pairings):
        extra = {}
        if lane_ids is not None:
            extra["arena_id"] = lane_ids[i % len(lane_ids)] if lane_ids else None
        docs.append(new_match_document(
            event_id=event_id,
            player_1_id=p1,
            player_2_id=p2,
            sequence=start_sequence + i,
            match_type="swiss",
            rounds_per_match=rounds_per_match,
            now=now,
            ruleset=ruleset,
            **extra,
        ))
        if swiss_round is not None:
            docs[-1]["swiss_round"] = swiss_round
    return docs


async def swiss_played(mongo_client: MongoClient, event_id: str, swiss_match_ids: set[str]) -> bool:
    """Whether any throw has been recorded in the event's swiss matches. Once
    play starts, the schedule is extended rather than rebuilt."""
    if not swiss_match_ids:
        return False
    throws = await ThrowRepository(mongo_client).get_throws_by_criteria(ThrowsGet(event_id=event_id))
    return any(t.match_id in swiss_match_ids for t in throws)


async def update_swiss_config(mongo_client: MongoClient, event_id: str, fields: dict) -> Event:
    repo = EventRepository(mongo_client)
    event = await get_open_event(repo, event_id)
    if event.bracket_generated_at:
        raise ConflictError("Bracket already generated")
    existing = await MatchRepository(mongo_client).get_matches_by_event(event_id, match_type="swiss")
    if await swiss_played(mongo_client, event_id, {m.match_id for m in existing}):
        raise ConflictError("Swiss scores already recorded")
    return await repo.update_event_fields(event_id, fields)


async def set_event_type(mongo_client: MongoClient, event_id: str, event_type: EventType) -> Event:
    """Change an event's type until its matches are generated. The pairing
    style resets to the new type's default; setting the current type is a
    no-op.

    Race safety: the type is written in one conditional update that only
    applies while the event is open and no group stage or bracket has been
    generated, and swiss generation only marks itself done while the event
    still has the type it built the schedule for (otherwise it removes its
    matches and answers 409). A manually created match does not touch the
    event, so one created between the match check and the write can still
    slip through.
    """
    repo = EventRepository(mongo_client)
    event = await get_open_event(repo, event_id)
    if event.event_type == event_type:
        return event
    if event.bracket_generated_at or event.swiss_generated_at:
        raise ConflictError("Matches already generated; the event type can no longer change")
    if await MatchRepository(mongo_client).event_has_matches(event_id):
        raise ConflictError("The event already has matches; the event type can no longer change")
    updated = await repo.set_event_type(
        event_id, event.event_type, event_type, default_pairing_style(event_type)
    )
    if updated is not None:
        logger.info("Event %s type changed from %s to %s", event_id, event.event_type, event_type)
        return updated
    # The event changed between the read and the write; report its state now.
    current = await get_open_event(repo, event_id)
    if current.event_type == event_type:
        return current
    raise ConflictError("Matches already generated; the event type can no longer change")


async def generate_swiss_matches(mongo_client: MongoClient, event_id: str, *, redis_client: RedisClient) -> list[Match]:
    """Build the swiss (or round robin) schedule from the roster. Before any
    score is recorded the schedule is rebuilt from scratch; after, only players
    added since get new games."""
    repo = EventRepository(mongo_client)
    event = await get_open_event(repo, event_id)
    if event.bracket_generated_at:
        raise ConflictError("Bracket already generated; swiss matches are locked")
    if len(event.player_ids()) < 2:
        raise ConflictError("At least 2 players are required")
    match_repo = MatchRepository(mongo_client)
    existing = await match_repo.get_matches_by_event(event_id, match_type="swiss")
    now = datetime.now(UTC)

    if existing and await swiss_played(mongo_client, event_id, {m.match_id for m in existing}):
        return await _schedule_late_entrants(repo, match_repo, redis_client, event, existing, now)

    if existing:
        await match_repo.delete_matches_by_event(event_id, match_type="swiss")
    if event.pairing_style == "swiss":
        # Swiss is paired a round at a time: round 1 now, at random
        active = event.player_ids()
        pairings = pair_round(active, {p: 0.0 for p in active}, set(), set())
        docs = swiss_match_docs(
            event_id, pairings, event.swiss_rounds_per_match, now, swiss_round=1, ruleset=event.ruleset,
        )
        swiss_round = 1
    else:
        pairings = build_round_robin_pairings(event.player_ids(), event.late_players)
        docs = swiss_match_docs(event_id, pairings, event.swiss_rounds_per_match, now, ruleset=event.ruleset)
        swiss_round = 0
    matches = await match_repo.insert_matches(docs)
    # Conditional on the type the schedule was built for: if the type was
    # switched while we were building, the new matches do not belong to it.
    marked = await repo.update_event_fields_where(
        event_id,
        event_type_condition(event.event_type),
        {"swiss_generated_at": now, "swiss_round": swiss_round, "swiss_standings": None,
         "standings_generated_at": None, "players_locked_at": None},
    )
    if marked is None:
        await match_repo.delete_matches([m.match_id for m in matches])
        raise ConflictError("Event type changed while generating matches; try again")
    await deal_new_matches(mongo_client, redis_client, event)
    logger.info("Generated %d swiss matches for event %s", len(matches), event_id)
    return await match_repo.get_matches_by_event(event_id, match_type="swiss")


async def _schedule_late_entrants(
    repo: EventRepository,
    match_repo: MatchRepository,
    redis_client: RedisClient,
    event: Event,
    existing: list[Match],
    now: datetime,
) -> list[Match]:
    """Keep the scored matches and only schedule games for players added since,
    so a late entrant can still join the swiss stage."""
    scheduled = {
        p for m in existing for p in (m.player_1_id, m.player_2_id)
        if p and p != GHOST_PLAYER_ID
    }
    active = event.player_ids()
    new_players = [p for p in active if p not in scheduled]
    if not new_players:
        return existing
    start_sequence = max((m.sequence for m in existing), default=0) + 1
    if event.pairing_style == "swiss" and event.swiss_round:
        # Late entrants join the Swiss Round in progress, paired among themselves
        # (a Ghost Match if odd), and are paired with everyone from the next Swiss Round on
        pairings = pair_round(new_players, {p: 0.0 for p in new_players}, played_pairs(existing), set())
        docs = swiss_match_docs(
            event.event_id, pairings, event.swiss_rounds_per_match, now, start_sequence,
            swiss_round=event.swiss_round, ruleset=event.ruleset,
        )
    else:
        pairings = build_late_entry_pairings(
            active, new_players, event.late_players,
            late_entry_quota(event.pairing_style, len(active), event.swiss_matches_per_player),
            [(m.player_1_id, m.player_2_id) for m in existing],
        )
        docs = swiss_match_docs(
            event.event_id, pairings, event.swiss_rounds_per_match, now, start_sequence,
            ruleset=event.ruleset,
        )
    added = await match_repo.insert_matches(docs)
    # New games make the stored standings stale until recomputed.
    await repo.update_event_fields(
        event.event_id, {"swiss_standings": None, "standings_generated_at": None}
    )
    await deal_new_matches(repo.mongo_client, redis_client, event)
    logger.info("Added %d swiss matches for %d late entrant(s) in event %s",
                len(added), len(new_players), event.event_id)
    return await match_repo.get_matches_by_event(event.event_id, match_type="swiss")


async def pair_next_swiss_round(
    mongo_client: MongoClient, event_id: str, force: bool = False, *, redis_client: RedisClient,
) -> list[Match]:
    """Pair the next Swiss Round from the results so far. Pressed by Staff;
    never automatic. Refused while the current Swiss Round has unfinished Matches
    unless ``force`` (Staff confirmed): those Matches stay playable, and
    count toward records once finished."""
    repo = EventRepository(mongo_client)
    event = await get_open_event(repo, event_id)
    if event.pairing_style != "swiss" or not event.swiss_generated_at:
        raise ConflictError("Only Swiss Pool Play is paired one Swiss Round at a time")
    if event.bracket_generated_at:
        raise ConflictError("Bracket already generated; swiss matches are locked")
    if not event.swiss_round:
        raise ConflictError("These Swiss Matches were made before Swiss Rounds; regenerate the Matches to pair by Swiss Round")
    current, total = event.swiss_round, event.swiss_matches_per_player
    if current >= total:
        raise ConflictError(f"All {total} swiss rounds are paired")
    match_repo = MatchRepository(mongo_client)
    matches = await match_repo.get_matches_by_event(event_id, match_type="swiss")
    left = [m for m in matches if m.swiss_round == current and not m.is_finished]
    if left and not force:
        raise ConflictError(
            f"Swiss Round {current} isn't finished: {len(left)} Match{'es' if len(left) != 1 else ''} left"
        )
    active = event.player_ids()
    if len(active) < 2:
        raise ConflictError("At least 2 players are required")
    # Claim the Swiss Round first, so two Clients pressing at once pair it only once
    claimed = await repo.update_event_fields_where(
        event_id, {"swiss_round": current}, {"swiss_round": current + 1},
    )
    if claimed is None:
        raise ConflictError("The next Swiss Round was just paired on another Client")
    pairings = pair_round(
        active, match_wins(active, matches), played_pairs(matches), had_ghost_match(matches),
    )
    start_sequence = max((m.sequence for m in matches), default=0) + 1
    docs = swiss_match_docs(
        event_id, pairings, event.swiss_rounds_per_match, datetime.now(UTC), start_sequence,
        swiss_round=current + 1, ruleset=event.ruleset,
    )
    await match_repo.insert_matches(docs)
    await repo.update_event_fields(event_id, {"swiss_standings": None, "standings_generated_at": None})
    await deal_new_matches(mongo_client, redis_client, claimed)
    logger.info("Paired swiss round %d (%d matches) for event %s", current + 1, len(docs), event_id)
    return await match_repo.get_matches_by_event(event_id, match_type="swiss")


async def live_standings(
    mongo_client: MongoClient, event: Event, swiss_matches: list[Match], players: list[str] | None = None,
) -> list[dict]:
    """Standings worked out from the Matches and Throws as they stand. The one
    place standings are computed: the standings route, Generate Scores and the
    Board all read them through here, never from a stored copy. Ranked in the
    Event's Ruleset order, so Bracket seeding follows it too. ``players``: whose
    (default: everyone not Removed)."""
    if players is None:
        players = event.player_ids("active", "left")
    if not swiss_matches:
        return compute_swiss_standings(players, [], [], ruleset=event.ruleset)
    throws = await ThrowRepository(mongo_client).get_throws_by_criteria(ThrowsGet(event_id=event.event_id))
    return compute_swiss_standings(
        players,
        swiss_matches,
        throws,
        {p.player_id: p.name for p in event.roster},
        ruleset=event.ruleset,
    )


def _require_pool_play_finished(swiss_matches: list[Match]) -> None:
    """Refuse (409) while a Pool Play Match is unfinished, with how many are
    left: Staff are asked before going ahead."""
    left = sum(not m.is_finished for m in swiss_matches)
    if left:
        raise ConflictError({
            "message": f"{left} Pool Play Match{'es' if left != 1 else ''} not finished",
            "unfinished": left,
        })


async def generate_swiss_standings(mongo_client: MongoClient, event_id: str, force: bool = False) -> list[dict]:
    """Generate Scores: mark Pool Play as done. Refused while a Pool Play Match
    is unfinished, unless ``force`` (Staff said to go ahead)."""
    repo = EventRepository(mongo_client)
    event = await get_event_or_404(repo, event_id)
    swiss_matches = await MatchRepository(mongo_client).get_matches_by_event(event_id, match_type="swiss")
    if not swiss_matches:
        raise ConflictError("No swiss matches generated yet")
    if not force:
        _require_pool_play_finished(swiss_matches)
    standings = await live_standings(mongo_client, event, swiss_matches)
    await repo.update_event_fields(
        event_id,
        {"swiss_standings": standings, "standings_generated_at": datetime.now(UTC)},
    )
    logger.info("Generated swiss standings for event %s", event_id)
    return standings


async def get_standings(mongo_client: MongoClient, event_id: str) -> list[dict]:
    """Available once the scores are generated, but always worked out afresh,
    so standings stored under older scoring rules are never served stale."""
    event = await get_event_or_404(EventRepository(mongo_client), event_id)
    if event.swiss_standings is None:
        raise NotFoundError("Standings not generated yet")
    swiss_matches = await MatchRepository(mongo_client).get_matches_by_event(event_id, match_type="swiss")
    return await live_standings(mongo_client, event, swiss_matches)


async def generate_bracket(
    mongo_client: MongoClient, event_id: str, rounds_per_match: int, players: int | None = None,
    finals_rounds_per_match: int | None = None, force: bool = False, *, redis_client: RedisClient,
) -> list[Match]:
    """Single elimination for the top ``players`` of the standings (default:
    the event's bracket_size, else everyone). Seeded opposite: 1 v N, 2 v N-1,
    so the middle meets the middle; when the field isn't a power of two the
    top seeds get byes. Seeded from the standings as they stand now
    (``live_standings``), never from Generate Scores' stored copy. Refused while
    a Pool Play Match is unfinished, unless ``force`` (Staff said to go ahead)."""
    repo = EventRepository(mongo_client)
    event = await get_open_event(repo, event_id)
    if event.bracket_generated_at:
        raise ConflictError("Bracket already generated")
    if not event.swiss_standings:
        raise ConflictError("Generate swiss scores before building the bracket")
    match_repo = MatchRepository(mongo_client)
    existing = await match_repo.get_matches_by_event(event_id)
    swiss_matches = [m for m in existing if m.match_type == "swiss"]
    if not force:
        _require_pool_play_finished(swiss_matches)
    standings = await live_standings(mongo_client, event, swiss_matches)
    active = set(event.player_ids())
    seeds = [s["player"] for s in standings if s["player"] in active]
    size = players or event.bracket_size
    if size:
        seeds = seeds[:size]
    if len(seeds) < 2:
        raise ConflictError("At least 2 players are required")
    finals = finals_rounds_per_match or event.finals_rounds_per_match
    docs = build_bracket_matches(
        seeds, event_id, rounds_per_match, start_sequence=len(existing) + 1, finals_rounds_per_match=finals,
        ruleset=event.ruleset,
    )
    matches = await match_repo.insert_matches(docs)
    await repo.update_event_fields(
        event_id,
        {
            "bracket_generated_at": datetime.now(UTC),
            "bracket_rounds_per_match": rounds_per_match,
            "bracket_size": len(seeds),
            "finals_rounds_per_match": finals,
        },
    )
    await deal_new_matches(mongo_client, redis_client, event)
    logger.info("Generated bracket with %d matches for event %s", len(matches), event_id)
    return await match_repo.get_matches_by_event(event_id, match_type="bracket")


async def get_bracket(mongo_client: MongoClient, event_id: str) -> list[Match]:
    await get_event_or_404(EventRepository(mongo_client), event_id)
    return await MatchRepository(mongo_client).get_matches_by_event(event_id, match_type="bracket")
