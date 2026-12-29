"""Whether a Match is decided, so it can be finished: every Round it needs
is over, and a Match that goes to a Tie Breaker has been settled by it. Mirrors isRoundOver and
isGameOver in app/src/scoring/rules.ts.

Rounds and Throws are read duck-typed (``round_id``/``sequence``, and
``round_id``/``player_id``/``points``), so models and test stand-ins both work."""
from collections.abc import Sequence
from typing import Any

from app.models.match import Match
from app.models.ruleset import RULESETS, Ruleset
from app.services.tie_breaker import attempt_points, tie_breaker_winner

# Throws per Player per Round; mirrors THROWS in app/src/scoring/rules.ts
THROWS_PER_ROUND = 5


def _most_still_to_score(thrown: int, ruleset: Ruleset) -> int:
    """The best axe for each axe left, the best Clutch for the last one."""
    left = THROWS_PER_ROUND - thrown
    if left <= 0:
        return 0
    rules = RULESETS[ruleset]
    return (left - 1) * max(rules.scores) + max(rules.clutch_scores)


def round_result(
    axes_1: list[int], axes_2: list[int], *, out_of_reach: bool, ruleset: Ruleset
) -> int | None:
    """Who took a Round (1 or 2, 0 when level), or None while it isn't over:
    over once every axe is thrown or, with Out of reach, once one Player
    can't catch the other."""
    total_1, total_2 = sum(axes_1), sum(axes_2)
    complete = len(axes_1) >= THROWS_PER_ROUND and len(axes_2) >= THROWS_PER_ROUND
    out = out_of_reach and (
        total_1 + _most_still_to_score(len(axes_1), ruleset) < total_2
        or total_2 + _most_still_to_score(len(axes_2), ruleset) < total_1
    )
    if not (complete or out):
        return None
    return 1 if total_1 > total_2 else 2 if total_2 > total_1 else 0


def _round_results(match: Match, rounds: Sequence[Any], throws: Sequence[Any], *, out_of_reach: bool):
    """Each Round's ``round_result``, in order, from Round 1 to the Match's last."""
    p1, p2 = match.player_1_id, match.player_2_id
    round_ids = {r.sequence: r.round_id for r in rounds}
    for sequence in range(1, match.rounds_per_match + 1):
        round_id = round_ids.get(sequence)
        axes = {p: [t.points for t in throws if t.round_id == round_id and t.player_id == p] for p in (p1, p2)}
        yield sequence, round_result(axes[p1], axes[p2], out_of_reach=out_of_reach, ruleset=match.ruleset)


def why_no_tie_breaker(
    match: Match,
    rounds: Sequence[Any],
    throws: Sequence[Any],
    *,
    out_of_reach: bool,
    tiebreakers: bool,
) -> str | None:
    """Why ``match`` has no Tie Breaker (yet), or None when it goes to one:
    every Round is over and each Player took as many as the other. With the
    Event's Tie breaker setting off, only a Bracket Match goes to one, and
    only when the total scores are level too."""
    if not tiebreakers and match.match_type != "bracket":
        return "This Event's Tie breaker setting is off: a Match level on Rounds is decided by total score, or is a tie"
    p1, p2 = match.player_1_id, match.player_2_id
    wins = {0: 0, 1: 0, 2: 0}
    for sequence, result in _round_results(match, rounds, throws, out_of_reach=out_of_reach):
        if result is None:
            return f"Round {sequence} is not finished yet: the Tie Breaker follows the Match's last Round"
        wins[result] += 1
    if wins[1] != wins[2]:
        return "The Match isn't level on its Rounds, so there is no Tie Breaker"
    if not tiebreakers and sum(t.points for t in throws if t.player_id == p1) != sum(
        t.points for t in throws if t.player_id == p2
    ):
        return "The higher total score wins this Match (Tie breaker off), so there is no Tie Breaker"
    return None


def needs_tie_breaker(
    match: Match,
    rounds: Sequence[Any],
    throws: Sequence[Any],
    *,
    out_of_reach: bool,
    tiebreakers: bool,
) -> bool:
    """``match`` goes to a Tie Breaker (``why_no_tie_breaker``) that has no winner yet."""
    if why_no_tie_breaker(match, rounds, throws, out_of_reach=out_of_reach, tiebreakers=tiebreakers):
        return False
    return tie_breaker_winner(match.tie_breaker, match.player_1_id, match.player_2_id) is None


def why_undecided(
    match: Match,
    rounds: Sequence[Any],
    throws: Sequence[Any],
    *,
    out_of_reach: bool,
    play_all_rounds: bool,
    tiebreakers: bool,
) -> str | None:
    """Why ``match`` can't be finished yet, or None once it is decided. Its
    Rounds are needed in order until the last one, or with *Play all rounds*
    off until one Player has won most of them; then the Tie Breaker, if it goes
    to one. The attempts of a Match no longer level don't count."""
    p1, p2 = match.player_1_id, match.player_2_id
    if not (p1 and p2):
        return None
    wins = {1: 0, 2: 0}
    for sequence, result in _round_results(match, rounds, throws, out_of_reach=out_of_reach):
        if not play_all_rounds and max(wins.values()) > match.rounds_per_match / 2:
            break
        if result is None:
            return f"Round {sequence} is not finished yet"
        if result:
            wins[result] += 1
    if not needs_tie_breaker(match, rounds, throws, out_of_reach=out_of_reach, tiebreakers=tiebreakers):
        return None
    if match.tie_breaker and attempt_points(match.tie_breaker[-1], p1, p2) is None:
        return f"Tie Breaker attempt {len(match.tie_breaker)} is half-thrown: both Players throw before the Match can finish"
    return "The Match is level on its Rounds: its Tie Breaker decides it before it can finish"
