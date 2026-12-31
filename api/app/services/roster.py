"""Roster changes to a running event, including what happens to the matches
of someone who stops playing."""
import uuid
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
from app.services.errors import ConflictError, NotFoundError
from app.services.event_stages import get_open_event, live_standings
from app.services.match_results import resolve_walkovers
from app.services.roster_edits import PlayersLockedError, RemovedNameError, require_players_open
from app.services.tournament import GHOST_PLAYER_ID

logger = get_logger(__name__)


async def _change(mongo_client: MongoClient, event_id: str, change, check=None) -> Event:
    repo = EventRepository(mongo_client)
    await get_open_event(repo, event_id)
    updated = await repo.update_roster(event_id, change, check)
    if not updated:
        raise NotFoundError("Event not found")
    return updated


async def add_player(mongo_client: MongoClient, event_id: str, name: str, as_new: bool = False) -> Event:
    """Add a Player, or bring back one who left early. The name of a Removed
    Player is refused with who was Removed and their scores, for Staff to
    choose one to bring back (``return_player``) or ask again ``as_new``."""
    try:
        return await _change(
            mongo_client, event_id, lambda roster, _late: roster_edits.add(roster, name, as_new),
            require_players_open,
        )
    except RemovedNameError as e:
        event = await get_open_event(EventRepository(mongo_client), event_id)
        require_players_open(event, event.roster)
        matches = await MatchRepository(mongo_client).get_matches_by_event(event_id, match_type="swiss")
        scores = await live_standings(mongo_client, event, matches, [p.player_id for p in e.removed])
        names = {p.player_id: p.name for p in e.removed}
        raise ConflictError({
            "message": e.detail,
            "removed": [
                {
                    "player_id": s["player"], "name": names[s["player"]],
                    "matches_played": s["matches_played"], "match_wins": s["match_wins"], "points": s["points"],
                }
                for s in scores
            ],
            "can_add_new": not event.closed_to_new_players,
        }) from e


async def return_player(mongo_client: MongoClient, event_id: str, player_id: str) -> Event:
    """Bring back a Player who left early or was Removed, with their scores."""
    event = await _change(
        mongo_client, event_id, lambda roster, _late: roster_edits.bring_back(roster, player_id),
        require_players_open,
    )
    if event.swiss_standings is not None:
        matches = await MatchRepository(mongo_client).get_matches_by_event(event_id, match_type="swiss")
        event = await EventRepository(mongo_client).update_event_fields(
            event_id, {"swiss_standings": await live_standings(mongo_client, event, matches)}
        )
    return event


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
    """Leave early: their scores stay in the standings; they play no more.
    Idempotent if retried after a partial failure."""
    try:
        event = await _change(
            mongo_client, event_id,
            lambda roster, late: roster_edits.depart(roster, late, player_id, "left"),
            require_players_open,
        )
    except PlayersLockedError:
        current = await get_open_event(EventRepository(mongo_client), event_id)
        if not any(p.player_id == player_id and p.status == "left" for p in current.roster):
            raise
        event = current
    await _withdraw_from_matches(mongo_client, event, player_id)
    return event


async def remove_player(mongo_client: MongoClient, event_id: str, player_id: str) -> Event:
    """Remove completely: as leaving, and they also drop out of the standings.
    Matches already thrown are kept so their opponents keep those scores.
    Idempotent if retried after a partial failure."""
    event_repo = EventRepository(mongo_client)
    try:
        event = await _change(
            mongo_client, event_id,
            lambda roster, late: roster_edits.depart(roster, late, player_id, "removed"),
            require_players_open,
        )
    except NotFoundError:
        current = await get_open_event(event_repo, event_id)
        if not any(p.player_id == player_id and p.status == "removed" for p in current.roster):
            raise
        event = current
    await _withdraw_from_matches(mongo_client, event, player_id)
    return await event_repo.remove_player_from_standings(event_id, player_id) or event


async def _withdraw_from_matches(mongo_client: MongoClient, event: Event, player_id: str) -> None:
    """Pool Play Matches not yet thrown for any departed Player are replaced by a
    Ghost Match for an active opponent (preserving ``swiss_round``), or removed
    when neither side is still playing. Bracket Matches become walkovers."""
    event_repo = EventRepository(mongo_client)
    current = await event_repo.get_event(event.event_id) or event
    for _ in range(len(current.roster) + 2):
        await _sweep_departed_matches(mongo_client, current)
        latest = await event_repo.get_event(event.event_id)
        if latest is None or set(latest.player_ids("left", "removed")) == set(current.player_ids("left", "removed")):
            break
        current = latest
    await resolve_walkovers(mongo_client, current)
    logger.info("Withdrew player %s from the matches of event %s", player_id, event.event_id)


async def _sweep_departed_matches(mongo_client: MongoClient, event: Event) -> None:
    match_repo = MatchRepository(mongo_client)
    throw_repo = ThrowRepository(mongo_client)
    matches = await match_repo.get_matches_by_event(event.event_id, match_type="swiss")
    throws = await throw_repo.get_throws_by_criteria(ThrowsGet(event_id=event.event_id))
    thrown = {t.match_id for t in throws}
    still_playing = set(event.player_ids())
    departed = set(event.player_ids("left", "removed"))
    for match in matches:
        pair = (match.player_1_id, match.player_2_id)
        if match.is_finished or match.match_id in thrown:
            if match.is_being_removed:
                await match_repo.cancel_delete(match.match_id)
            continue
        if not departed.intersection(pair):
            continue
        # Close the replaced Match to scoring first and re-check its Throws so an
        # accepted Throw is never discarded and the original cannot be scored
        # before retry; then upsert the deterministic replacement Ghost Match
        # before cascade-deleting the original.
        if not await match_repo.start_delete(match.match_id):
            continue
        latest_match = await match_repo.get_match(match.match_id)
        if latest_match is None:
            continue
        if latest_match.is_finished or await throw_repo.get_throws_by_criteria(ThrowsGet(match_id=match.match_id)):
            await match_repo.cancel_delete(match.match_id)
            continue
        opponent = next((p for p in pair if p in still_playing), None)
        if opponent is not None:
            await match_repo.ensure_match(_solo_match(match, opponent, event.ruleset))
        await cascade.delete_match(mongo_client, match.match_id)


def _replacement_match_id(replaced_match_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_OID, f"tapnswitch:ghost-replacement:{replaced_match_id}"))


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
    doc["match_id"] = _replacement_match_id(replaced.match_id)
    if replaced.swiss_round is not None:
        doc["swiss_round"] = replaced.swiss_round
    return doc
