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
    Matches already thrown are kept so their opponents keep those scores."""
    event = await _change(
        mongo_client, event_id,
        lambda roster, late: roster_edits.depart(roster, late, player_id, "removed"),
    )
    await _withdraw_from_matches(mongo_client, event, player_id)
    if event.swiss_standings is not None:
        standings = [s.model_dump() for s in event.swiss_standings if s.player != player_id]
        event = await EventRepository(mongo_client).update_event_fields(
            event_id, {"swiss_standings": standings}
        )
    return event


async def _withdraw_from_matches(mongo_client: MongoClient, event: Event, player_id: str) -> None:
    """Group matches not yet thrown are replaced by a solo (ghost) match for the
    opponent, so everyone left still throws the same number of matches. Bracket
    matches become walkovers."""
    match_repo = MatchRepository(mongo_client)
    matches = await match_repo.get_matches_by_event(event.event_id, match_type="swiss")
    throws = await ThrowRepository(mongo_client).get_throws_by_criteria(ThrowsGet(event_id=event.event_id))
    thrown = {t.match_id for t in throws}
    still_playing = set(event.player_ids())
    for match in matches:
        pair = (match.player_1_id, match.player_2_id)
        if player_id not in pair or match.is_finished or match.match_id in thrown:
            continue
        # Replaced rather than edited, so a device that has the old match open
        # cannot go on scoring the departed player.
        await cascade.delete_match(mongo_client, match.match_id)
        opponent = pair[1] if pair[0] == player_id else pair[0]
        if opponent in still_playing:
            await match_repo.insert_matches([_solo_match(match, opponent, event.ruleset)])
    await resolve_walkovers(mongo_client, event)
    logger.info("Withdrew player %s from the matches of event %s", player_id, event.event_id)


def _solo_match(replaced: Match, player_id: str, ruleset: Ruleset) -> dict:
    lane = {"arena_id": replaced.arena_id} if replaced.arena_id else {}
    return new_match_document(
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
