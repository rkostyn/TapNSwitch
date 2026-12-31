"""Swiss pairing, one Swiss Round at a time.

Every Player throws once per Swiss Round. Swiss Round 1 is random. Each later
Swiss Round pairs Players with the same match record (2-0 with 2-0, 1-1 with
1-1); when a group has an odd one out, they meet the closest record below.
Rematches are avoided unless nothing else works. With an odd number of
Players, one gets a Ghost Match: a solo match against the Ghost, scored like any other match. It goes
to the lowest record that has not had one yet, whatever their earlier Ghost
Match's result.
"""
import random
from collections.abc import Iterable

from app.logger import get_logger
from app.services.tournament import GHOST_PLAYER_ID

logger = get_logger(__name__)

# The pairing search stops looking for a better pairing after this many steps
_SEARCH_LIMIT = 20_000


def _pair(match) -> tuple[str | None, str | None]:
    return match.player_1_id, match.player_2_id


def match_wins(players: Iterable[str], matches) -> dict[str, float]:
    """Wins from finished matches: 1 for a win, 0.5 each for a match that
    finished level. A Ghost Match counts like any other (the Ghost is never
    in ``players``, so a level one gives the Player their half)."""
    wins = {p: 0.0 for p in players}
    for match in matches:
        if not match.is_finished:
            continue
        a, b = _pair(match)
        if match.winner_id in wins:
            wins[match.winner_id] += 1
        elif match.winner_id is None:
            for p in (a, b):
                if p in wins:
                    wins[p] += 0.5
    return wins


def opponents(matches) -> dict[str, list[str]]:
    """Who each Player has met in a finished Match, once for each (Ghost Matches
    left out)."""
    met: dict[str, list[str]] = {}
    for match in matches:
        a, b = _pair(match)
        if not match.is_finished or not a or not b or GHOST_PLAYER_ID in (a, b):
            continue
        met.setdefault(a, []).append(b)
        met.setdefault(b, []).append(a)
    return met


def strength_of_bracket(players: Iterable[str], matches, wins: dict[str, float]) -> dict[str, float]:
    """Each Player's opponents' match wins added up. ``wins`` holds the
    opponents' too, Removed ones included."""
    met = opponents(matches)
    return {p: sum(wins.get(o, 0.0) for o in met.get(p, [])) for p in players}


def had_bye(matches) -> set[str]:
    """Throwers who have already had a bye."""
    byes = set()
    for match in matches:
        a, b = _pair(match)
        if GHOST_PLAYER_ID in (a, b):
            byes.add(b if a == GHOST_PLAYER_ID else a)
    return byes


def played_pairs(matches) -> set[frozenset]:
    return {frozenset(_pair(m)) for m in matches if all(_pair(m))}


def _cost(wins: dict[str, float], a: str, b: str) -> float:
    """How far apart two records are; squared, so one big gap costs more than two small ones."""
    return (wins.get(a, 0.0) - wins.get(b, 0.0)) ** 2


def _best_pairing(order: list[str], wins: dict[str, float], played: set[frozenset]) -> list[tuple[str, str]] | None:
    """The pairing of ``order`` with the smallest total record gap and no pair
    from ``played``, or None if there is none. Branch and bound: closest
    opponents are tried first, and a branch is dropped once it can't beat the
    best found. Past the search limit the best found so far is kept."""
    best: dict = {"pairs": None, "cost": float("inf"), "left": _SEARCH_LIMIT}

    def search(remaining: list[str], chosen: list[tuple[str, str]], cost: float) -> None:
        if cost >= best["cost"] or best["left"] <= 0:
            return
        if not remaining:
            best["pairs"], best["cost"] = list(chosen), cost
            return
        best["left"] -= 1
        first, rest = remaining[0], remaining[1:]
        for other in sorted(rest, key=lambda q: (_cost(wins, first, q), rest.index(q))):
            if frozenset((first, other)) in played:
                continue
            chosen.append((first, other))
            search([p for p in rest if p != other], chosen, cost + _cost(wins, first, other))
            chosen.pop()
            if best["cost"] == 0:
                return

    search(order, [], 0.0)
    return best["pairs"]


def pair_round(
    players: list[str],
    wins: dict[str, float],
    played: set[frozenset],
    byes: set[str],
    rng: random.Random | None = None,
) -> list[tuple[str, str]]:
    """One round's pairings. Equal records meet first, then the closest."""
    rng = rng or random.Random()
    if len(players) < 2:
        return [(players[0], GHOST_PLAYER_ID)] if players else []
    shuffle = {p: rng.random() for p in players}
    order = sorted(players, key=lambda p: (-wins.get(p, 0.0), shuffle[p]))

    bye = None
    if len(order) % 2:
        bye = min(order, key=lambda p: (p in byes, wins.get(p, 0.0), shuffle[p]))
        order.remove(bye)

    pairs = _best_pairing(order, wins, played)
    if pairs is None:
        logger.warning(
            "No rematch-free Swiss pairing found for %d Players; allowing rematches",
            len(order),
        )
        pairs = _best_pairing(order, wins, set()) or []
    if bye:
        pairs.append((bye, GHOST_PLAYER_ID))
    return pairs
