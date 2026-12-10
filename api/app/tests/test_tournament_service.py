from types import SimpleNamespace

from app.services.tournament import (
    GHOST_PLAYER_ID,
    build_bracket_matches,
    build_late_entry_pairings,
    build_round_robin_pairings,
    build_swiss_pairings,
    compute_match_winner,
    compute_swiss_standings,
    late_entry_quota,
)


def throw(player, round_id, points, match_id="m1"):
    return SimpleNamespace(player_id=player, round_id=round_id, points=points, match_id=match_id)


# ---------------------------------------------------------------------------
# Round robin pairings
# ---------------------------------------------------------------------------

def test_round_robin_four_players_play_everyone_once():
    pairings = build_round_robin_pairings(["A", "B", "C", "D"], [])
    assert len(pairings) == 6
    counts = {p: 0 for p in "ABCD"}
    for a, b in pairings:
        counts[a] += 1
        counts[b] += 1
    assert counts == {"A": 3, "B": 3, "C": 3, "D": 3}
    assert {frozenset(pair) for pair in pairings} == {
        frozenset(("A", "B")), frozenset(("A", "C")), frozenset(("A", "D")),
        frozenset(("B", "C")), frozenset(("B", "D")), frozenset(("C", "D")),
    }


def test_round_robin_late_players_last():
    pairings = build_round_robin_pairings(["A", "B", "C", "D"], ["D"])
    involves_late = [("D" in pair) for pair in pairings]
    first_late = involves_late.index(True)
    assert all(involves_late[first_late:])


def test_late_entry_quota_round_robin_is_everyone_else():
    assert late_entry_quota("round_robin", 5, 2) == 4
    assert late_entry_quota("swiss", 5, 2) == 2


# ---------------------------------------------------------------------------
# Swiss pairings
# ---------------------------------------------------------------------------

def test_swiss_default_two_matches_per_player():
    players = ["A", "B", "C", "D"]
    pairings = build_swiss_pairings(players, [], 2)
    counts = {p: 0 for p in players}
    for a, b in pairings:
        counts[a] += 1
        counts[b] += 1
    assert all(c == 2 for c in counts.values())


def test_swiss_two_players_rematch():
    pairings = build_swiss_pairings(["A", "B"], [], 2)
    assert len(pairings) == 2
    assert {frozenset(p) for p in pairings} == {frozenset(("A", "B"))}


def test_swiss_no_self_pairing():
    pairings = build_swiss_pairings(["A", "B", "C", "D", "E"], [], 3)
    assert all(a != b for a, b in pairings)


def test_swiss_late_players_scheduled_last():
    pairings = build_swiss_pairings(["A", "B", "C", "D"], ["D"], 2)
    involves_late = [("D" in pair) for pair in pairings]
    # Once a late pairing appears, every following pairing also involves the late player
    first_late = involves_late.index(True)
    assert all(involves_late[first_late:])


def test_swiss_single_player_no_matches():
    assert build_swiss_pairings(["A"], [], 2) == []


def test_swiss_odd_imbalance_adds_ghost_match():
    # 5 players x 1 match each is odd: the odd one out throws a ghost match
    pairings = build_swiss_pairings(["A", "B", "C", "D", "E"], [], 1)
    ghosts = [p for p in pairings if p[1] == GHOST_PLAYER_ID]
    assert len(ghosts) == 1
    counts = {p: 0 for p in ["A", "B", "C", "D", "E"]}
    for a, b in pairings:
        counts[a] += 1
        if b != GHOST_PLAYER_ID:
            counts[b] += 1
    assert all(c == 1 for c in counts.values())


def test_swiss_even_pool_has_no_ghost():
    pairings = build_swiss_pairings(["A", "B", "C", "D"], [], 1)
    assert all(b != GHOST_PLAYER_ID for _, b in pairings)


def test_swiss_ghost_match_winner_is_real_player():
    # A ghost match's throws: the real player wins since the ghost scores 0
    throws = [throw("A", "r1", 5), throw(GHOST_PLAYER_ID, "r1", 0)]
    assert compute_match_winner("A", GHOST_PLAYER_ID, throws) == "A"


# ---------------------------------------------------------------------------
# Late-entry pairings (player added after play started)
# ---------------------------------------------------------------------------

def test_late_entry_gets_full_quota():
    players = ["A", "B", "C", "D", "E"]
    existing = [("A", "B"), ("C", "D"), ("A", "C"), ("B", "D")]
    new_pairs = build_late_entry_pairings(players, ["E"], [], 2, existing)
    assert len(new_pairs) == 2
    assert all("E" in pair for pair in new_pairs)
    # No repeat opponents within the new schedule
    opps = [b if a == "E" else a for a, b in new_pairs]
    assert len(set(opps)) == len(opps)


def test_late_entry_avoids_existing_matchups():
    # E already played A and B, so the new matches should use other opponents
    players = ["A", "B", "C", "D", "E"]
    existing = [("E", "A"), ("E", "B")]
    new_pairs = build_late_entry_pairings(players, ["E"], [], 2, existing)
    opps = {b if a == "E" else a for a, b in new_pairs}
    assert opps.isdisjoint({"A", "B"})


def test_late_entry_ghost_when_no_opponents_left():
    # E has already played everyone — extra games fall back to a ghost
    players = ["A", "B", "E"]
    existing = [("E", "A"), ("E", "B")]
    new_pairs = build_late_entry_pairings(players, ["E"], [], 2, existing)
    assert all(pair == ("E", GHOST_PLAYER_ID) for pair in new_pairs)


# ---------------------------------------------------------------------------
# Standings
# ---------------------------------------------------------------------------

def _m(match_id, p1="A", p2="B", winner=None, finished=False):
    """A group match as standings and pairing read it."""
    from types import SimpleNamespace

    return SimpleNamespace(match_id=match_id, player_1_id=p1, player_2_id=p2, winner_id=winner, is_finished=finished)


def test_standings_sorted_by_points():
    throws = [
        throw("A", "r1", 5), throw("B", "r1", 3),
        throw("A", "r2", 1), throw("B", "r2", 7),
    ]
    standings = compute_swiss_standings(["A", "B"], [_m("m1")], throws)
    assert standings[0]["player"] == "B"
    assert standings[0]["points"] == 10
    assert standings[1]["points"] == 6


def test_standings_tiebreak_rounds_won():
    # A and B tie on points but A wins more rounds
    throws = [
        throw("A", "r1", 5), throw("B", "r1", 3),
        throw("A", "r2", 5), throw("B", "r2", 3),
        throw("A", "r3", 0), throw("B", "r3", 4),
    ]
    # totals: A=10, B=10; rounds won: A=2, B=1
    standings = compute_swiss_standings(["A", "B"], [_m("m1")], throws)
    assert standings[0]["player"] == "A"
    assert standings[0]["rounds_won"] == 2


def test_standings_tiebreak_highest_round():
    # Equal points and rounds won; B has the higher single round
    throws = [
        throw("A", "r1", 4), throw("B", "r1", 6, match_id="m2"),
        throw("A", "r2", 4), throw("B", "r2", 2, match_id="m2"),
    ]
    standings = compute_swiss_standings(["A", "B"], [_m("m1"), _m("m2")], throws)
    assert standings[0]["player"] == "B"
    assert standings[0]["highest_round"] == 6


def test_standings_ignores_non_swiss_matches():
    throws = [
        throw("A", "r1", 5),
        throw("A", "r9", 50, match_id="bracket-match"),
    ]
    standings = compute_swiss_standings(["A"], [_m("m1")], throws)
    assert standings[0]["points"] == 5


# ---------------------------------------------------------------------------
# Bracket
# ---------------------------------------------------------------------------

def test_bracket_four_players():
    matches = build_bracket_matches(["S1", "S2", "S3", "S4"], "ev1", 3, ruleset="iatf")
    assert len(matches) == 3
    round1 = [m for m in matches if m["bracket_round"] == 1]
    final = [m for m in matches if m["bracket_round"] == 2]
    assert len(round1) == 2 and len(final) == 1
    # Best seed plays worst seed
    pairs = {frozenset((m["player_1_id"], m["player_2_id"])) for m in round1}
    assert pairs == {frozenset(("S1", "S4")), frozenset(("S2", "S3"))}
    assert all(m["rounds_per_match"] == 3 for m in matches)


def test_bracket_byes_advance_top_seeds():
    matches = build_bracket_matches(["S1", "S2", "S3"], "ev1", 3, ruleset="iatf")
    round1 = {m["bracket_slot"]: m for m in matches if m["bracket_round"] == 1}
    final = [m for m in matches if m["bracket_round"] == 2][0]
    # S1 had a bye and sits in the final already
    bye = [m for m in round1.values() if m["is_finished"]]
    assert len(bye) == 1
    assert bye[0]["winner_id"] == "S1"
    assert "S1" in (final["player_1_id"], final["player_2_id"])


def test_bracket_two_players_single_final():
    matches = build_bracket_matches(["S1", "S2"], "ev1", 1, ruleset="iatf")
    assert len(matches) == 1
    assert matches[0]["rounds_per_match"] == 1


# ---------------------------------------------------------------------------
# Match winner
# ---------------------------------------------------------------------------

def test_match_winner_most_rounds():
    throws = [
        throw("A", "r1", 5), throw("B", "r1", 3),
        throw("A", "r2", 2), throw("B", "r2", 1),
        throw("A", "r3", 0), throw("B", "r3", 5),
    ]
    assert compute_match_winner("A", "B", throws) == "A"


def test_match_winner_tie_returns_none():
    throws = [throw("A", "r1", 3), throw("B", "r1", 3)]
    assert compute_match_winner("A", "B", throws) is None


def test_match_winner_equal_rounds_is_draw():
    # 1 round each is a draw regardless of total points — ties are settled
    # with tie-breaker throws, not point counts
    throws = [
        throw("A", "r1", 5), throw("B", "r1", 0),
        throw("A", "r2", 0), throw("B", "r2", 7),
    ]
    assert compute_match_winner("A", "B", throws) is None


def attempt(phase, a_points, b_points):
    """A Tie Breaker attempt in which A and B throw once each."""
    return SimpleNamespace(phase=phase, throws=[
        SimpleNamespace(player_id="A", points=a_points), SimpleNamespace(player_id="B", points=b_points),
    ])


LEVEL_ON_ROUNDS = [
    throw("A", "r1", 5), throw("B", "r1", 0),
    throw("A", "r2", 0), throw("B", "r2", 7),
]


def test_match_winner_tie_breaker_settles_a_match_level_on_rounds():
    tie_breaker = [attempt("bull", 5, 5), attempt("clutch", 0, 0), attempt("clutch", 0, 7)]
    assert compute_match_winner("A", "B", LEVEL_ON_ROUNDS, tie_breaker_attempts=tie_breaker) == "B"


def test_match_winner_undecided_tie_breaker_leaves_a_draw():
    tie_breaker = [attempt("bull", 5, 5), SimpleNamespace(phase="clutch", throws=[SimpleNamespace(player_id="A", points=7)])]
    assert compute_match_winner("A", "B", LEVEL_ON_ROUNDS, tie_breaker_attempts=tie_breaker) is None


def test_match_winner_rounds_decide_before_the_tie_breaker():
    # The Rounds were edited after a Tie Breaker: B now takes more Rounds
    throws = [throw("A", "r1", 5), throw("B", "r1", 0), throw("A", "r2", 0), throw("B", "r2", 7),
              throw("A", "r3", 0), throw("B", "r3", 1)]
    assert compute_match_winner("A", "B", throws, tie_breaker_attempts=[attempt("bull", 5, 0)]) == "B"


def test_match_winner_never_adds_tie_breaker_throws_to_a_round():
    # Tie Breaker attempts are not Rounds: a lone attempt after one level Round
    # decides the Match, it doesn't become a second Round
    throws = [throw("A", "r1", 3), throw("B", "r1", 3)]
    assert compute_match_winner("A", "B", throws, tie_breaker_attempts=[attempt("bull", 0, 5)]) == "B"


def test_match_winner_tie_breaker_off_decides_on_totals_before_any_tie_breaker():
    # Totals 5 v 7 decide with Tie Breaker off; a Bracket Tie Breaker only settles level totals
    assert compute_match_winner("A", "B", LEVEL_ON_ROUNDS, False, tie_breaker_attempts=[attempt("bull", 5, 0)]) == "B"
    level = [throw("A", "r1", 5), throw("B", "r1", 0), throw("A", "r2", 0), throw("B", "r2", 5)]
    assert compute_match_winner("A", "B", level, False, tie_breaker_attempts=[attempt("bull", 5, 0)]) == "A"


def test_match_winner_single_player_bye():
    assert compute_match_winner("A", None, []) == "A"


# ---------------------------------------------------------------------------
# Event-type defaults
# ---------------------------------------------------------------------------

def test_group_pairings_follow_explicit_style():
    from app.services.tournament import build_group_pairings
    assert len(build_group_pairings("round_robin", ["A", "B", "C", "D"], [], 2)) == 6
    assert len(build_group_pairings("swiss", ["A", "B", "C", "D"], [], 2)) == 4


def test_group_pairings_reject_unknown_style():
    import pytest

    from app.services.tournament import build_group_pairings
    with pytest.raises(ValueError):
        build_group_pairings(None, ["A", "B", "C", "D"], [], 2)


def _event(**fields):
    from datetime import UTC, datetime

    from app.models.event import Event
    return Event(event_id="e", event_name="n", players=["A"], created_by="u", timestamp=datetime.now(UTC), **fields)


def test_event_model_default_pairing_style_follows_its_type():
    assert _event().event_type == "standard"
    assert _event().pairing_style == "round_robin"
    assert _event(event_type="tournament").pairing_style == "swiss"
    assert _event(event_type="tournament", pairing_style="round_robin").pairing_style == "round_robin"


def test_event_model_reads_legacy_document_as_standard():
    # Stored before event types existed: no event_type, and no pairing_style.
    assert _event(event_type=None).event_type == "standard"
    assert _event(pairing_style=None).pairing_style == "round_robin"


def test_new_event_document_pairing_style_follows_type():
    from app.repositories.documents import new_event_document

    def doc(**kw):
        return new_event_document(
            event_name="n", players=["A"], created_by="u", start_timestamp=None,
            swiss_matches_per_player=2, swiss_rounds_per_match=2, suggested_arena_count=1, **kw,
        )

    assert (doc()["event_type"], doc()["pairing_style"]) == ("standard", "round_robin")
    tournament = doc(event_type="tournament")
    assert (tournament["event_type"], tournament["pairing_style"]) == ("tournament", "swiss")
