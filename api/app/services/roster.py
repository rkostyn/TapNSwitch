"""Roster changes to a running event, including what happens to the matches
of someone who stops playing."""
from datetime import UTC, datetime

from app.db.mongo import MongoClient
from app.logger import get_logger
from app.models.event import Event
from app.models.match import Match
from app.models.ruleset import Ruleset
from app.models.throw import ThrowsGet
from app.repositories.documents import new_match_document
from app.repositories.event_repository import EventRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.throw_repository import ThrowRepository
from app.services import cascade, roster_edits
from app.services.errors import NotFoundError
from app.services.event_stages import get_open_event
from app.services.match_results import resolve_walkovers
from app.services.tournament import GHOST_PLAYER_ID

logger = get_logger(__name__)


async def _change(mongo_client: MongoClient, event_id: str, change) -> Event:
    repo = EventRepository(mongo_client)
    await get_open_event(repo, event_id)
    updated = await repo.update_roster(event_id, change)
    if not updated:
        raise NotFoundError("Event not found")
    return updated


async def add_player(mongo_client: MongoClient, event_id: str, name: str) -> Event:
    return await _change(mongo_client, event_id, lambda roster, _late: roster_edits.add(roster, name))


async def rename_player(mongo_client: MongoClient, event_id: str, player_id: str, name: str) -> Event:
    return await _change(
        mongo_client, event_id, lambda roster, _late: roster_edits.rename(roster, player_id, name)
    )


async def set_player_late(mongo_client: MongoClient, event_id: str, player_id: str, late: bool) -> Event:
    return await _change(
        mongo_client, event_id,
        lambda roster, late_ids: roster_edits.set_late(roster, late_ids, player_id, late),
    )


async def player_leaves(mongo_client: MongoClient, event_id: str, player_id: str) -> Event:
    """Leave early: their scores stay in the standings; they play no more."""
    event = await _change(
        mongo_client, event_id,
        lambda roster, late: roster_edits.depart(roster, late, player_id, "left"),
    )
    await _withdraw_from_matches(mongo_client, event, player_id)
    return event


async def remove_player(mongo_client: MongoClient, event_id: str, player_id: str) -> Event:
    """Remove completely: as leaving, and they also drop out of the standings.
    Matches already thrown are kept so their opponents keep those scores.
    Idempotent if retried after a partial failure."""
    try:
        event = await _change(
            mongo_client, event_id,
            lambda roster, late: roster_edits.depart(roster, late, player_id, "removed"),
        )
    except NotFoundError:
        current = await get_open_event(EventRepository(mongo_client), event_id)
        if not any(p.player_id == player_id and p.status == "removed" for p in current.roster):
            raise
        event = current
    await _withdraw_from_matches(mongo_client, event, player_id)
    if event.swiss_standings is not None and any(s.player == player_id for s in event.swiss_standings):
        standings = [s.model_dump() for s in event.swiss_standings if s.player != player_id]
        event = await EventRepository(mongo_client).update_event_fields(
            event_id, {"swiss_standings": standings}
        )
    return event


async def _withdraw_from_matches(mongo_client: MongoClient, event: Event, player_id: str) -> None:
    """Pool Play Matches not yet thrown for any departed Player are replaced by a
    Ghost Match for an active opponent (preserving ``swiss_round``), or removed
    when neither side is still playing. Bracket Matches become walkovers."""
    event_repo = EventRepository(mongo_client)
    current = event
    for _ in range(2):
        await _sweep_departed_matches(mongo_client, current)
        latest = await event_repo.get_event(event.event_id)
        if latest is None or set(latest.player_ids("left", "removed")) == set(current.player_ids("left", "removed")):
            break
        current = latest
    await resolve_walkovers(mongo_client, current)
    logger.info("Withdrew player %s from the matches of event %s", player_id, event.event_id)


async def _sweep_departed_matches(mongo_client: MongoClient, event: Event) -> None:
    match_repo = MatchRepository(mongo_client)
    matches = await match_repo.get_matches_by_event(event.event_id, match_type="swiss")
    throws = await ThrowRepository(mongo_client).get_throws_by_criteria(ThrowsGet(event_id=event.event_id))
    thrown = {t.match_id for t in throws}
    still_playing = set(event.player_ids())
    departed = set(event.player_ids("left", "removed"))
    for match in matches:
        pair = (match.player_1_id, match.player_2_id)
        if match.is_finished or match.match_id in thrown or not departed.intersection(pair):
            continue
        # Replaced rather than edited, so a Client that has the old Match open
        # cannot go on scoring the departed Player. Only the deleter inserts the
        # replacement so concurrent retries cannot create twin Ghost Matches.
        if not await cascade.delete_match(mongo_client, match.match_id):
            continue
        opponent = next((p for p in pair if p in still_playing), None)
        if opponent is not None:
            await match_repo.insert_matches([_solo_match(match, opponent, event.ruleset)])


def _solo_match(replaced: Match, player_id: str, ruleset: Ruleset) -> dict:
    lane = {"arena_id": replaced.arena_id} if replaced.arena_id else {}
    doc = new_match_document(
        event_id=replaced.event_id,
        player_1_id=player_id,
        player_2_id=GHOST_PLAYER_ID,
        sequence=replaced.sequence,
        match_type=replaced.match_type,
        rounds_per_match=replaced.rounds_per_match,
        now=datetime.now(UTC),
        ruleset=ruleset,
        **lane,
    )
    if replaced.swiss_round is not None:
        doc["swiss_round"] = replaced.swiss_round
    return doc
