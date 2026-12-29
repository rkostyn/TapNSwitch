"""Pure tournament logic: swiss pairing, standings and single-elimination brackets."""
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from app.logger import get_logger
from app.models.ruleset import DEFAULT_RULESET, Ruleset
from app.repositories.documents import new_match_document
from app.services.tie_breaker import tie_breaker_winner

logger = get_logger(__name__)

# Stand-in opponent for an odd Player out. A Ghost Match is thrown solo: the
# Player throws as normal and the Ghost scores 0 on every throw, Tie Breaker
# attempts included, so the Player usually wins it. A level Ghost Match goes
# to a Tie Breaker like any other Match, and stays level with Tie Breaker off.
# Kept distinct from a Player id so it can never collide with one.
GHOST_PLAYER_ID = "__ghost__"


def _round_robin_rounds(players: list[str]) -> list[list[tuple[str, str]]]:
    """Circle-method round robin. Returns a list of rounds, each a list of pairs."""
    ps = list(players)
    if len(ps) % 2:
        ps.append(None)
    n = len(ps)
    rounds = []
    for _ in range(n - 1):
        pairs = []
        for i in range(n // 2):
            a, b = ps[i], ps[n - 1 - i]
            if a is not None and b is not None:
                pairs.append((a, b))
        rounds.append(pairs)
        ps = [ps[0], ps[-1]] + ps[1:-1]
    return rounds


def build_round_robin_pairings(
    players: list[str],
    late_players: list[str],
    cycles: int = 1,
) -> list[tuple[str, str]]:
    """Everyone plays everyone once per cycle. Late players' games go last."""
    if len(players) < 2:
        return []
    pairings: list[tuple[str, str]] = []
    for _ in range(max(int(cycles or 1), 1)):
        for round_pairs in _round_robin_rounds(players):
            pairings.extend(round_pairs)
    late = set(late_players)
    pairings.sort(key=lambda pair: pair[0] in late or pair[1] in late)
    return pairings


def build_group_pairings(
    style: str,
    players: list[str],
    late_players: list[str],
    matches_per_player: int,
) -> list[tuple[str, str]]:
    """The group-stage schedule for ``style``. The style is the event's own
    (``Event`` fills in its type's default), so an unknown one is a bug."""
    if style not in ("swiss", "round_robin"):
        raise ValueError(f"Unknown pairing style {style!r}")
    if style == "swiss":
        return build_swiss_pairings(players, late_players, matches_per_player)
    return build_round_robin_pairings(players, late_players)


def late_entry_quota(style: str, player_count: int, matches_per_player: int) -> int:
    """How many games a late joiner still needs."""
    if style == "round_robin":
        return max(player_count - 1, 1)
    return matches_per_player


def build_swiss_pairings(
    players: list[str],
    late_players: list[str],
    matches_per_player: int,
) -> list[tuple[str, str]]:
    """Build an ordered swiss schedule where each player gets matches_per_player
    matches. Pairs involving late players are pushed to the end of the schedule
    so their games start later. Rematches occur only when the pool is too small
    to avoid them. Any player who can't be paired (the odd one out when
    players * matches_per_player is odd) gets a ghost match so everyone still
    reaches matches_per_player.
    """
    if len(players) < 2:
        return []
    needed = {p: matches_per_player for p in players}
    pairings: list[tuple[str, str]] = []
    # Cycle the round robin until everyone has enough matches; one extra cycle
    # bounds the loop when the player count makes an exact fill impossible.
    for _ in range(matches_per_player + 1):
        for round_pairs in _round_robin_rounds(players):
            for a, b in round_pairs:
                if needed[a] > 0 and needed[b] > 0:
                    pairings.append((a, b))
                    needed[a] -= 1
                    needed[b] -= 1
        if all(v <= 0 for v in needed.values()):
            break
    late = set(late_players)
    pairings.sort(key=lambda pair: pair[0] in late or pair[1] in late)
    # Whoever is still short has no real opponent left — fill with ghost matches,
    # scheduled last so the contested games come first.
    for player in players:
        for _ in range(max(needed[player], 0)):
            pairings.append((player, GHOST_PLAYER_ID))
    return pairings


def build_late_entry_pairings(
    players: list[str],
    new_players: list[str],
    late_players: list[str],
    matches_per_player: int,
    existing_pairs: list[tuple[str, str]],
) -> list[tuple[str, str]]:
    """Schedule matches for players added after the swiss stage started, without
    touching the matches already played. Each new player gets matches_per_player
    games against the existing field (lightest-loaded, non-repeat opponents
    first); when no fresh opponent is left they get a ghost match.
    """
    load = {p: 0 for p in players}
    played: set[frozenset] = set()
    for a, b in existing_pairs:
        if a in load:
            load[a] += 1
        if b in load:
            load[b] += 1
        played.add(frozenset((a, b)))

    needed = {p: matches_per_player for p in new_players}
    new_pairs: list[tuple[str, str]] = []
    for entrant in new_players:
        while needed[entrant] > 0:
            candidates = [
                p for p in players
                if p != entrant and frozenset((entrant, p)) not in played
            ]
            if not candidates:
                new_pairs.append((entrant, GHOST_PLAYER_ID))
                needed[entrant] -= 1
                continue
            # Prefer opponents who also still need games, then the lightest load.
            candidates.sort(key=lambda p: (needed.get(p, 0) <= 0, load[p], p))
            opponent = candidates[0]
            new_pairs.append((entrant, opponent))
            played.add(frozenset((entrant, opponent)))
            load[entrant] += 1
            load[opponent] += 1
            needed[entrant] -= 1
            if opponent in needed:
                needed[opponent] -= 1

    late = set(late_players)
    new_pairs.sort(key=lambda pair: pair[0] in late or pair[1] in late)
    return new_pairs


# How each Ruleset ranks its Standings, best first (see Standings in
# GLOSSARY.md); the Player's name always comes last, so the order is stable
_STANDINGS_ORDER: dict[Ruleset, Callable[[dict], tuple]] = {
    "iatf": lambda s: (-s["match_wins"], -s["rounds_won"], -s["highest_round"], -s["points"], -s["strength"]),
    "urban": lambda s: (-s["match_wins"], -s["rounds_won"], -s["opponents_rounds_won"], s["rounds_lost"]),
}


def compute_swiss_standings(
    players: list[str],
    swiss_matches,
    throws,
    names: dict[str, str] | None = None,
    ruleset: Ruleset = DEFAULT_RULESET,
) -> list[dict]:
    """Pool Play Standings, ranked in ``ruleset``'s order. IATF: match wins,
    Rounds won, the best single Round, total points, then Strength of Schedule
    (the opponents' match wins added up). Urban: match wins, Rounds won,
    Opponents' Rounds Won, then fewest Rounds lost (a level Round is neither
    won nor lost). Name last, for a stable order. An opponent who isn't one of
    ``players`` (Removed) still counts in the opponents' tiebreaks."""
    from app.services.swiss import match_wins, opponents, strength_of_bracket

    swiss_match_ids = {m.match_id for m in swiss_matches}
    met = opponents(swiss_matches)
    everyone = list(dict.fromkeys([*players, *met]))
    wins = match_wins(everyone, swiss_matches)
    strength = strength_of_bracket(everyone, swiss_matches, wins)
    stats = {
        p: {
            "player": p, "match_wins": wins[p], "points": 0, "rounds_won": 0, "rounds_lost": 0,
            "highest_round": 0, "matches_played": 0, "strength": strength[p], "opponents_rounds_won": 0,
        }
        for p in everyone
    }
    totals_by_round: dict[tuple[str, str], dict[str, int]] = {}
    for t in throws:
        if t.match_id not in swiss_match_ids:
            continue
        round_totals = totals_by_round.setdefault((t.match_id, t.round_id), {})
        round_totals[t.player_id] = round_totals.get(t.player_id, 0) + t.points

    matches_played: dict[str, set[str]] = {}
    for (match_id, _round_id), totals in totals_by_round.items():
        for player, total in totals.items():
            if player not in stats:
                continue
            stats[player]["points"] += total
            stats[player]["highest_round"] = max(stats[player]["highest_round"], total)
            matches_played.setdefault(player, set()).add(match_id)
        ranked = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
        if len(ranked) >= 2 and ranked[0][1] > ranked[1][1]:
            if ranked[0][0] in stats:
                stats[ranked[0][0]]["rounds_won"] += 1
            for loser, _total in ranked[1:]:
                if loser in stats:
                    stats[loser]["rounds_lost"] += 1

    for player, match_ids in matches_played.items():
        if player in stats:
            stats[player]["matches_played"] = len(match_ids)

    for player, row in stats.items():
        row["opponents_rounds_won"] = sum(stats[o]["rounds_won"] for o in met.get(player, []))

    order = _STANDINGS_ORDER[ruleset]
    return sorted((stats[p] for p in dict.fromkeys(players)), key=lambda s: (*order(s), (names or {}).get(s["player"], s["player"])))


def _seed_order(size: int) -> list[int]:
    """Standard bracket seed placement, e.g. size 8 -> [1,8,4,5,2,7,3,6]."""
    order = [1]
    while len(order) < size:
        n = len(order) * 2
        order = [s for seed in order for s in (seed, n + 1 - seed)]
    return order


def place_winner(doc: dict, slot: int, winner: str) -> None:
    """Put the winner of a match at (round, slot) into its side of the next-round doc."""
    if slot % 2 == 0:
        doc["player_1_id"] = winner
    else:
        doc["player_2_id"] = winner


def build_bracket_matches(
    seeds: list[str],
    event_id: str,
    rounds_per_match: int,
    start_sequence: int = 1,
    finals_rounds_per_match: int | None = None,
    *,
    ruleset: Ruleset,
) -> list[dict]:
    """Build single-elimination match docs for every Bracket Round, on the
    Event's ``ruleset``, seeded so the best seed meets the worst. A first
    Bracket Round slot holding a Bye is never played: its doc is stored
    already finished, with the seed as winner moved on to the second Bracket Round.
    """
    n = len(seeds)
    if n < 2:
        raise ValueError("Bracket needs at least 2 players")
    size = 1
    while size < n:
        size *= 2
    total_rounds = size.bit_length() - 1
    slots = [seeds[s - 1] if s <= n else None for s in _seed_order(size)]

    now = datetime.now(UTC)
    matches: list[dict] = []
    index: dict[tuple[int, int], dict] = {}
    seq = start_sequence
    per_round = size // 2
    for rnd in range(1, total_rounds + 1):
        for slot in range(per_round):
            doc = new_match_document(
                event_id=event_id,
                player_1_id=None,
                player_2_id=None,
                sequence=seq,
                match_type="bracket",
                # The last three rounds (quarterfinals, semifinals, final) may be longer
                rounds_per_match=(
                    finals_rounds_per_match
                    if finals_rounds_per_match and rnd > total_rounds - 3
                    else rounds_per_match
                ),
                bracket_round=rnd,
                bracket_slot=slot,
                now=now,
                ruleset=ruleset,
            )
            matches.append(doc)
            index[(rnd, slot)] = doc
            seq += 1
        per_round //= 2

    for slot in range(size // 2):
        doc = index[(1, slot)]
        doc["player_1_id"] = slots[2 * slot]
        doc["player_2_id"] = slots[2 * slot + 1]
        winner = doc["player_1_id"] or doc["player_2_id"]
        if doc["player_1_id"] and doc["player_2_id"]:
            continue
        # Bye: only one (or zero) real players in this pairing
        doc["winner_id"] = winner
        doc["is_finished"] = True
        doc["finished_at"] = now
        if winner and total_rounds > 1:
            place_winner(index[(2, slot // 2)], slot, winner)

    logger.info("Built bracket for event %s: %d players, %d matches", event_id, n, len(matches))
    return matches


def compute_match_winner(
    player_1_id: str | None,
    player_2_id: str | None,
    throws,
    tiebreakers: bool = True,
    *,
    tie_breaker_attempts: Sequence = (),
) -> str | None:
    """Winner of a Match: whoever takes more Rounds (from ``throws``; a level
    Round counts for neither). Equal Rounds taken: with the Tie breaker setting
    (``tiebreakers``) off, the higher total score. Still level: whoever won the
    Tie Breaker (``tie_breaker_attempts``, the Match's), else a draw (None).
    Tie Breaker attempts are never counted as Rounds."""
    players = [p for p in (player_1_id, player_2_id) if p]
    if len(players) == 1:
        return players[0]
    if not players:
        return None

    totals_by_round: dict[str, dict[str, int]] = {}
    for t in throws:
        round_totals = totals_by_round.setdefault(t.round_id, {})
        round_totals[t.player_id] = round_totals.get(t.player_id, 0) + t.points

    rounds_won = {p: 0 for p in players}
    for totals in totals_by_round.values():
        v1, v2 = totals.get(players[0], 0), totals.get(players[1], 0)
        if v1 > v2:
            rounds_won[players[0]] += 1
        elif v2 > v1:
            rounds_won[players[1]] += 1

    p1, p2 = players
    if rounds_won[p1] > rounds_won[p2]:
        return p1
    if rounds_won[p2] > rounds_won[p1]:
        return p2
    if not tiebreakers:
        total1 = sum(t.get(p1, 0) for t in totals_by_round.values())
        total2 = sum(t.get(p2, 0) for t in totals_by_round.values())
        if total1 != total2:
            return p1 if total1 > total2 else p2
    return tie_breaker_winner(tie_breaker_attempts, p1, p2)
