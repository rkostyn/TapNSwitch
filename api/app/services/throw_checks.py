"""The API is the rules authority for a Throw: its points, its position in a
Round and its Tie Breaker phase. Submitting a Throw and editing one run the
same checks (``check_throw``)."""
from dataclasses import dataclass

from app.db.mongo import MongoClient
from app.models.match import Match
from app.models.throw import ThrowsGet, ThrowSubmit
from app.models.tie_breaker import TieBreakerPhase
from app.repositories.throw_repository import ThrowRepository
from app.services.errors import ConflictError, InvalidError
from app.services.match_guards import require_valid_throw
from app.services.tie_breaker import attempt_points, next_phase

# Throws per Player per Round; mirrors THROWS in app/src/scoring/rules.ts
THROWS_PER_ROUND = 5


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
    """Refuse a Throw the rules don't allow in ``match``: points that aren't a
    score under its Ruleset (422), a Throw past a Player's last axe of a Round
    (422), a Clutch anywhere but on that last axe (422), and in the Tie Breaker,
    see ``check_tie_breaker_throw``. ``replacing``: the id of the Throw an edit
    replaces, which then keeps its place. Returns where a Tie Breaker Throw goes."""
    require_valid_throw(match.ruleset, throw)
    if throw.tie_breaker_attempt is not None:
        return check_tie_breaker_throw(match, throw, replacing=replacing)
    await _check_round_position(mongo_client, throw, replacing)
    return None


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
    a Clutch in a bull-phase attempt (422)."""
    p1, p2 = match.player_1_id, match.player_2_id
    if throw.player_id not in (p1, p2):
        raise InvalidError("Only the Match's Players throw in its Tie Breaker")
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
