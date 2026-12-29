"""The Tie Breaker's rules: the phase each attempt is thrown in, and who won.
Mirrors resolveTiebreakAttempt in app/src/scoring/rules.ts.

Attempts are read duck-typed (``phase``, and ``throws`` with ``player_id`` and
``points``, and ``clutch_called`` for the phase), so models and test stand-ins both work."""
from collections.abc import Sequence
from typing import Any

from app.models.ruleset import RULESETS, Ruleset
from app.models.tie_breaker import TieBreakerPhase

# Clutch attempts in a row that both Players miss before the Tie Breaker drops back to bulls
MISSED_CLUTCH_LIMIT = 3


def _points(attempt: Any, player_id: str) -> int | None:
    return next((t.points for t in attempt.throws if t.player_id == player_id), None)


def _both_called_clutch(attempt: Any) -> bool:
    return all(t.clutch_called for t in attempt.throws)


def attempt_points(attempt: Any, player_1_id: str, player_2_id: str) -> tuple[int, int] | None:
    """Both Players' points in ``attempt``, or None while one has yet to throw."""
    p1, p2 = _points(attempt, player_1_id), _points(attempt, player_2_id)
    return None if p1 is None or p2 is None else (p1, p2)


def tie_breaker_winner(attempts: Sequence[Any], player_1_id: str, player_2_id: str) -> str | None:
    """Whoever outscored the other in the first attempt that split them, or None."""
    for attempt in attempts:
        points = attempt_points(attempt, player_1_id, player_2_id)
        if points and points[0] != points[1]:
            return player_1_id if points[0] > points[1] else player_2_id
    return None


def next_phase(attempts: Sequence[Any], player_1_id: str, player_2_id: str, ruleset: Ruleset) -> TieBreakerPhase:
    """The phase of the attempt that follows ``attempts``: both Players hitting
    the bull go up to clutch; three clutch attempts in a row that both miss go
    back to bulls. Only both hitting a called Clutch resets that count: level
    plain Throws above 0 leave it as it is."""
    phase: TieBreakerPhase = "bull"
    missed = 0
    for attempt in attempts:
        points = attempt_points(attempt, player_1_id, player_2_id)
        if not points or points[0] != points[1]:
            continue
        value = points[0]
        if phase == "bull":
            if value == RULESETS[ruleset].bull:
                phase = "clutch"
        elif value > 0:
            if _both_called_clutch(attempt):
                missed = 0
        else:
            missed += 1
            if missed >= MISSED_CLUTCH_LIMIT:
                phase, missed = "bull", 0
    return phase
