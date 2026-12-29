"""Recompute match winners from throws and keep bracket progression in sync."""
from collections.abc import Callable

from app.db.mongo import MongoClient
from app.logger import get_logger
from app.models.event import Event
from app.models.match import Match
from app.models.throw import ThrowsGet
from app.repositories.event_repository import EventRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.round_repository import RoundRepository
from app.repositories.throw_repository import ThrowRepository
from app.services.errors import ConflictError
from app.services.match_decided import needs_tie_breaker, why_undecided
from app.services.tournament import compute_match_winner

logger = get_logger(__name__)


async def event_of(mongo_client: MongoClient, match: Match) -> Event | None:
    """The Event ``match`` belongs to; None for a Casual Match."""
    return await EventRepository(mongo_client).get_event(match.event_id) if match.event_id else None


async def decide_match_winner(
    mongo_client: MongoClient, match: Match, change: Callable[[list], list] | None = None,
) -> str | None:
    """Who won ``match`` on its Rounds' Throws and its Tie Breaker, under its
    Event's Tie Breaker setting (``compute_match_winner``); None for a draw.
    ``change``: what a write would make of the Throws, to see who would win then."""
    throw_repo = ThrowRepository(mongo_client)
    throws = await throw_repo.get_throws_by_criteria(ThrowsGet(match_id=match.match_id))
    if change:
        throws = change(throws)
    event = await event_of(mongo_client, match)
    return compute_match_winner(
        match.player_1_id, match.player_2_id, throws, event.tiebreakers if event else True,
        tie_breaker_attempts=match.tie_breaker,
    )


# Why a change to a Bracket Match whose winner has moved on is refused; each refusal adds what it refuses
WINNER_MOVED_ON = "The winner of this Bracket Match has already gone through to the next Bracket Round"


async def winner_moved_on(mongo_client: MongoClient, match: Match) -> bool:
    """``match`` is a finished Bracket Match whose winner is already placed in
    the next Bracket Round, whether or not that Match has started."""
    if match.match_type != "bracket" or not match.is_finished or not match.winner_id or match.bracket_round is None:
        return False
    next_match = await MatchRepository(mongo_client).get_bracket_match(
        match.event_id, match.bracket_round + 1, match.bracket_slot // 2
    )
    if not next_match:
        return False
    placed = (next_match.player_1_id, next_match.player_2_id)[match.bracket_slot % 2]
    return placed == match.winner_id


async def require_winner_kept(mongo_client: MongoClient, match: Match, change: Callable[[list], list]) -> None:
    """Refuse (409) a change to ``match``'s Throws that would change its winner
    once that winner has moved on (``winner_moved_on``): the Bracket is set in
    stone. A change that keeps the winner goes ahead."""
    if not await winner_moved_on(mongo_client, match):
        return
    if await decide_match_winner(mongo_client, match, change) != match.winner_id:
        raise ConflictError(f"{WINNER_MOVED_ON}, so a score change that would change the winner is refused")


async def require_decided(mongo_client: MongoClient, match: Match) -> None:
    """Refuse to finish ``match`` (409) until it is decided (``why_undecided``),
    under its Event's Out of reach, Play all rounds and Tie breaker settings."""
    rounds = await RoundRepository(mongo_client).get_rounds_by_match(match.match_id)
    throws = await ThrowRepository(mongo_client).get_throws_by_criteria(ThrowsGet(match_id=match.match_id))
    event = await event_of(mongo_client, match)
    reason = why_undecided(
        match, rounds, throws,
        out_of_reach=event.out_of_reach if event else False,
        play_all_rounds=event.play_all_rounds if event else True,
        tiebreakers=event.tiebreakers if event else True,
    )
    if reason:
        raise ConflictError(reason)


async def settle_edited_match(mongo_client: MongoClient, match_id: str, holder: str) -> None:
    """After a score of a finished Match changed: recompute its winner
    (``update_match_winner``), or Reopen it for ``holder`` when the change
    leaves it needing a Tie Breaker."""
    match_repo = MatchRepository(mongo_client)
    match = await match_repo.get_match(match_id)
    if not match:
        return
    rounds = await RoundRepository(mongo_client).get_rounds_by_match(match_id)
    throws = await ThrowRepository(mongo_client).get_throws_by_criteria(ThrowsGet(match_id=match_id))
    event = await event_of(mongo_client, match)
    level = needs_tie_breaker(
        match, rounds, throws,
        out_of_reach=event.out_of_reach if event else False,
        tiebreakers=event.tiebreakers if event else True,
    )
    if level and await match_repo.reopen_match(match_id, holder):
        return
    await update_match_winner(mongo_client, match_id)


async def update_match_winner(mongo_client: MongoClient, match_id: str) -> str | None:
    """Recompute the winner of a Match as it is stored now, persist it, and
    advance the winner into the next bracket round unless that match already finished."""
    match_repo = MatchRepository(mongo_client)
    match = await match_repo.get_match(match_id)
    if not match:
        return None
    winner = await decide_match_winner(mongo_client, match)
    await match_repo.set_winner(match.match_id, winner)

    if match.match_type == "bracket" and match.event_id and winner is not None:
        await _advance(match_repo, match, winner)
        event = await EventRepository(mongo_client).get_event(match.event_id)
        if event:
            await resolve_walkovers(mongo_client, event)
    return winner


async def _advance(match_repo: MatchRepository, match: Match, winner: str) -> None:
    if match.bracket_round is None:
        return
    next_match = await match_repo.get_bracket_match(
        match.event_id, match.bracket_round + 1, match.bracket_slot // 2
    )
    if next_match and not next_match.is_finished:
        await match_repo.set_bracket_player(next_match.match_id, match.bracket_slot % 2, winner)
        logger.info("Advanced %s to bracket round %d", winner, match.bracket_round + 1)


async def _place_winner(match_repo: MatchRepository, match: Match) -> None:
    """Advance a finished Bracket Match's winner if an earlier run stopped
    before placing them in the next Bracket Match."""
    if not match.winner_id or match.bracket_round is None:
        return
    next_match = await match_repo.get_bracket_match(match.event_id, match.bracket_round + 1, match.bracket_slot // 2)
    if next_match and (next_match.player_1_id, next_match.player_2_id)[match.bracket_slot % 2] is None:
        await _advance(match_repo, match, match.winner_id)


async def resolve_walkovers(mongo_client: MongoClient, event: Event) -> None:
    """Decide every bracket match that is waiting on someone who left or was
    removed: the opponent goes through. If both are gone, one is advanced
    anyway so whoever they would have met next gets the walkover. Safe to run
    again: a winner saved but not yet placed is placed then."""
    gone = set(event.player_ids("left", "removed"))
    if not gone:
        return
    match_repo = MatchRepository(mongo_client)
    bracket = await match_repo.get_matches_by_event(event.event_id, match_type="bracket")
    for stale in sorted(bracket, key=lambda m: m.bracket_round or 0):
        # Re-read: an earlier walkover may have just filled this match
        match = await match_repo.get_match(stale.match_id)
        pair = (match.player_1_id, match.player_2_id)
        if match.is_finished:
            await _place_winner(match_repo, match)
            continue
        if not all(pair) or not gone.intersection(pair):
            continue
        winner = next((p for p in pair if p not in gone), pair[0])
        if not await match_repo.finish_match(match.match_id, winner):
            continue  # finished by a Client meanwhile
        await _advance(match_repo, match, winner)
        logger.info("Walkover in match %s of event %s", match.match_id, event.event_id)
