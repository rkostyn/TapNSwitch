"""The API is the rules authority for a Throw: its points, its position in a
Round and its Tie Breaker phase. Submitting a Throw and editing one run the
same checks (``check_throw``)."""
from dataclasses import dataclass

from app.db.mongo import MongoClient
from app.models.match import Match
from app.models.throw import ThrowsGet, ThrowSubmit
from app.models.tie_breaker import TieBreakerPhase
from app.repositories.round_repository import RoundRepository
from app.repositories.throw_repository import ThrowRepository
from app.services.errors import ConflictError, InvalidError
from app.services.match_decided import THROWS_PER_ROUND, why_no_tie_breaker
from app.services.match_guards import require_valid_throw
from app.services.match_results import event_of
from app.services.tie_breaker import attempt_points, next_phase
from app.services.tournament import GHOST_PLAYER_ID


@dataclass(frozen=True)
class TieBreakerPlace:
    """Where a Tie Breaker Throw goes: attempt ``index`` (from 0), and the
    ``phase`` it is thrown in. ``opens`` when the Throw starts that attempt."""

    index: int
    phase: TieBreakerPhase
    opens: bool


async def check_throw(
    mongo_client: MongoClient,
    match: Match,
    throw: ThrowSubmit,
    *,
    replacing: str | None = None,
) -> TieBreakerPlace | None:
    """Refuse a Throw the rules don't allow in ``match``: one by anyone but its
    Players (422; the Ghost is one in its Ghost Match), a Round that isn't the
    Match's own (409), points that aren't a score under its Ruleset (422), a
    Throw past a Player's last axe of a Round (422), a Clutch anywhere but on
    that last axe (422), a Tie Breaker Throw while the Match has no Tie Breaker
    (409, ``why_no_tie_breaker``), and in the Tie Breaker, see
    ``check_tie_breaker_throw``. ``replacing``: the id of the Throw an edit
    replaces, which then keeps its place. Returns where a Tie Breaker Throw goes."""
    if throw.player_id not in (match.player_1_id, match.player_2_id):
        raise InvalidError("Only the Match's Players throw in it")
    require_valid_throw(match.ruleset, throw)
    if throw.tie_breaker_attempt is not None:
        await _require_tie_breaker(mongo_client, match)
        return check_tie_breaker_throw(match, throw, replacing=replacing)
    round_ = await RoundRepository(mongo_client).get_round(throw.round_id)
    if round_ is None or round_.match_id != match.match_id:
        raise ConflictError("That Round isn't one of this Match's Rounds")
    await _check_round_position(mongo_client, throw, replacing)
    return None


async def _require_tie_breaker(mongo_client: MongoClient, match: Match) -> None:
    """Refuse (409) a Tie Breaker Throw while ``match`` has no Tie Breaker
    (``why_no_tie_breaker``), under its Event's settings."""
    rounds = await RoundRepository(mongo_client).get_rounds_by_match(match.match_id)
    throws = await ThrowRepository(mongo_client).get_throws_by_criteria(ThrowsGet(match_id=match.match_id))
    event = await event_of(mongo_client, match)
    reason = why_no_tie_breaker(
        match, rounds, throws,
        out_of_reach=event.out_of_reach if event else False,
        tiebreakers=event.tiebreakers if event else True,
    )
    if reason:
        raise ConflictError(reason)


async def _check_round_position(mongo_client: MongoClient, throw: ThrowSubmit, replacing: str | None) -> None:
    earlier = await ThrowRepository(mongo_client).get_throws_by_criteria(
        ThrowsGet(round_id=throw.round_id, player_id=throw.player_id)
    )
    earlier.sort(key=lambda t: t.timestamp)
    ids = [t.throw_id for t in earlier]
    # An edit keeps the replaced Throw's place; a new Throw goes after the rest
    position = ids.index(replacing) if replacing in ids else len(ids)
    if position >= THROWS_PER_ROUND:
        raise InvalidError(f"A Player throws {THROWS_PER_ROUND} axes in a Round; this Round has them all")
    if throw.clutch_called and position != THROWS_PER_ROUND - 1:
        raise InvalidError("A Clutch is called only on a Player's last axe of a Round")


def check_tie_breaker_throw(match: Match, throw: ThrowSubmit, *, replacing: str | None = None) -> TieBreakerPlace:
    """A Tie Breaker Throw goes into the current attempt, or opens the next one
    once the current attempt is thrown and level. Refused: a Player outside the
    Match (422); an old attempt, one past the next, or one after the Tie Breaker
    is decided (409); a second Throw by the same Player in an attempt (409);
    a Clutch in a bull-phase attempt (422); an edit (``replacing``) of the
    Ghost's Throw (422)."""
    p1, p2 = match.player_1_id, match.player_2_id
    if throw.player_id not in (p1, p2):
        raise InvalidError("Only the Match's Players throw in its Tie Breaker")
    if replacing and throw.player_id == GHOST_PLAYER_ID:
        raise InvalidError("The Ghost scores 0 on every throw: only the Player's Throw can be edited")
    attempts = match.tie_breaker
    number = throw.tie_breaker_attempt
    current = len(attempts)

    if number == current + 1:
        if attempts:
            points = attempt_points(attempts[-1], p1, p2)
            if points is None:
                raise ConflictError(f"Tie Breaker attempt {current} is not thrown yet")
            if points[0] != points[1]:
                raise ConflictError("The Tie Breaker is decided")
        place = TieBreakerPlace(index=current, phase=next_phase(attempts, p1, p2, match.ruleset), opens=True)
    elif number == current:
        attempt = attempts[-1]
        if any(t.player_id == throw.player_id and t.throw_id != replacing for t in attempt.throws):
            raise ConflictError(f"That Player has already thrown in Tie Breaker attempt {number}")
        place = TieBreakerPlace(index=current - 1, phase=attempt.phase, opens=False)
    else:
        raise ConflictError(f"Tie Breaker attempt {number} is not the current one; the Tie Breaker is on attempt {current or 1}")

    if throw.clutch_called and place.phase == "bull":
        raise InvalidError("No Clutch at the bull: both Players must hit the bull in a Tie Breaker attempt first")
    return place
