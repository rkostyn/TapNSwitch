"""Urban Events rank their Standings by Urban Axes' published order: match
wins, Rounds won, Opponents' Rounds Won, then fewest Rounds lost, then name.
IATF Events keep their own order."""
from types import SimpleNamespace

from app.services.tournament import compute_swiss_standings
from app.tests.helpers import generate, headers, play


def _match(match_id, p1, p2, winner):
    return SimpleNamespace(match_id=match_id, player_1_id=p1, player_2_id=p2, winner_id=winner, is_finished=True)


def _rounds(match_id, p1, p2, *scores):
    """One Throw each per Round: ``scores`` are (p1's points, p2's points)."""
    throws = []
    for i, (a, b) in enumerate(scores, start=1):
        round_id = f"{match_id}-r{i}"
        throws.append(SimpleNamespace(player_id=p1, match_id=match_id, round_id=round_id, points=a))
        throws.append(SimpleNamespace(player_id=p2, match_id=match_id, round_id=round_id, points=b))
    return throws


def _standings(players, matches, throws, ruleset, names=None):
    return compute_swiss_standings(players, matches, throws, names, ruleset=ruleset)


def _order(players, matches, throws, ruleset="urban", names=None):
    return [s["player"] for s in _standings(players, matches, throws, ruleset, names)]


def test_match_wins_come_first():
    # a won on one Round; b lost a Match in which it won more Rounds (y took
    # it in the Tie Breaker, which counts toward no Round)
    matches = [_match("m1", "a", "x", "a"), _match("m2", "b", "y", "y")]
    throws = _rounds("m1", "a", "x", (5, 0)) + _rounds("m2", "b", "y", (5, 0), (5, 0), (0, 5), (0, 5))

    order = _order(list("abxy"), matches, throws)
    assert order.index("a") < order.index("b")


def test_rounds_won_break_a_tie_on_match_wins():
    # a and b: 1-0. a won 2 Rounds and lost 1; b won 1 and lost none, and b's
    # opponent won more Rounds than a's did
    matches = [_match("m1", "a", "x", "a"), _match("m2", "b", "y", "b"), _match("m3", "y", "z", "y")]
    throws = (
        _rounds("m1", "a", "x", (5, 0), (0, 5), (5, 0))
        + _rounds("m2", "b", "y", (5, 0))
        + _rounds("m3", "y", "z", (5, 0), (5, 0))
    )

    order = _order(list("abxyz"), matches, throws)
    assert order.index("a") < order.index("b")


def test_opponents_rounds_won_breaks_a_tie_on_wins_and_rounds_won():
    # a and b: 1-0 with 1 Round won each. a's opponent x won a Round; b's
    # opponent y won none. b has the better best Round, which IATF ranks first.
    matches = [_match("m1", "a", "x", "a"), _match("m2", "b", "y", "b")]
    throws = _rounds("m1", "a", "x", (4, 0), (0, 5)) + _rounds("m2", "b", "y", (5, 0), (0, 0))

    rows = {s["player"]: s for s in _standings(list("abxy"), matches, throws, "urban")}
    assert (rows["a"]["opponents_rounds_won"], rows["b"]["opponents_rounds_won"]) == (1, 0)
    assert _order(list("abxy"), matches, throws)[:2] == ["a", "b"]
    assert _order(list("abxy"), matches, throws, ruleset="iatf")[:2] == ["b", "a"]


def test_opponents_rounds_won_counts_finished_matches_only():
    # a is part way through a Match with y, who has won a Round
    matches = [_match("m1", "a", "x", "a"), _match("m2", "y", "z", "y"),
               SimpleNamespace(match_id="m3", player_1_id="a", player_2_id="y", winner_id=None, is_finished=False)]
    throws = _rounds("m1", "a", "x", (5, 0)) + _rounds("m2", "y", "z", (5, 0))

    rows = {s["player"]: s for s in _standings(list("axyz"), matches, throws, "urban")}
    assert rows["a"]["opponents_rounds_won"] == 0


def test_fewest_rounds_lost_breaks_a_tie_on_everything_before_it():
    # b and a: 1-0, 1 Round won, and each opponent won 1 Round. b drew a Round
    # (a level Round is neither won nor lost); a lost one. b goes first,
    # though a comes first by name.
    matches = [_match("m1", "b", "x", "b"), _match("m2", "a", "y", "a"), _match("m3", "x", "z", "x")]
    throws = (
        _rounds("m1", "b", "x", (5, 0), (3, 3))
        + _rounds("m2", "a", "y", (5, 0), (0, 5))
        + _rounds("m3", "x", "z", (5, 0))
    )

    rows = {s["player"]: s for s in _standings(list("abxyz"), matches, throws, "urban")}
    assert (rows["b"]["rounds_lost"], rows["a"]["rounds_lost"]) == (0, 1)
    assert rows["b"]["opponents_rounds_won"] == rows["a"]["opponents_rounds_won"] == 1
    assert _order(list("abxyz"), matches, throws)[:2] == ["b", "a"]


def test_name_settles_a_tie_on_every_step():
    matches = [_match("m1", "p1", "x", "p1"), _match("m2", "p2", "y", "p2")]
    throws = _rounds("m1", "p1", "x", (5, 0)) + _rounds("m2", "p2", "y", (5, 0))
    names = {"p1": "Zoe", "p2": "Amy", "x": "Xavi", "y": "Yan"}

    assert _order(["p1", "p2", "x", "y"], matches, throws, names=names)[:2] == ["p2", "p1"]


def _one_swiss_round_played(client, token, ruleset):
    """Four Players, one Swiss Round of 3-Round Matches, Tie Breaker off.
    ``p`` beats ``q`` 3-0, 3-0, 0-5; ``r`` beats ``s`` 5-0, 5-0, 0-0. Urban
    ranks p first (its opponent won a Round); IATF ranks r first (best Round
    5 to p's 3). Returns the event id and the Players by role."""
    body = {"event_name": "Urban Night", "event_type": "tournament", "players": ["Ann", "Ben", "Cat", "Dov"],
            "tiebreakers": False, "ruleset": ruleset}
    event_id = client.post("/event", json=body, headers=headers(token)).json()["event_id"]
    config = {"swiss_matches_per_player": 1, "swiss_rounds_per_match": 3, "pairing_style": "swiss"}
    assert client.put(f"/event/{event_id}/swiss-config", json=config, headers=headers(token)).status_code == 200
    first, second = generate(client, token, event_id)
    roles = {
        "p": first["player_1_id"], "q": first["player_2_id"],
        "r": second["player_1_id"], "s": second["player_2_id"],
    }
    play(client, token, first, roles["p"], [(3, 0), (3, 0), (0, 5)])
    play(client, token, second, roles["r"], [(5, 0), (5, 0), (0, 0)])
    return event_id, roles


def _scores(client, token, event_id):
    response = client.post(f"/event/{event_id}/swiss/scores", headers=headers(token))
    assert response.status_code == 200
    return response.json()


def _bracket_pairs(client, token, event_id):
    """Who meets whom in the Bracket's first Bracket Round."""
    response = client.post(f"/event/{event_id}/bracket/generate", json={}, headers=headers(token))
    assert response.status_code == 200
    return {frozenset((m["player_1_id"], m["player_2_id"])) for m in response.json() if m["bracket_round"] == 1}


def test_urban_event_standings_and_bracket_seeding_follow_the_urban_order(client, auth_token):
    event_id, roles = _one_swiss_round_played(client, auth_token, "urban")
    by_role = {player: role for role, player in roles.items()}

    standings = _scores(client, auth_token, event_id)

    assert [by_role[s["player"]] for s in standings] == ["p", "r", "q", "s"]
    rows = {by_role[s["player"]]: s for s in standings}
    assert (rows["p"]["rounds_lost"], rows["p"]["opponents_rounds_won"]) == (1, 1)
    assert (rows["r"]["rounds_lost"], rows["r"]["opponents_rounds_won"]) == (0, 0)
    # Seeded 1 v 4, 2 v 3
    assert _bracket_pairs(client, auth_token, event_id) == {
        frozenset((roles["p"], roles["s"])), frozenset((roles["r"], roles["q"])),
    }


def test_board_ranks_an_urban_event_in_urban_order_with_its_columns(client, auth_token):
    event_id, roles = _one_swiss_round_played(client, auth_token, "urban")
    by_role = {player: role for role, player in roles.items()}

    board = client.get(f"/event/{event_id}/board").json()

    assert board["ruleset"] == "urban"
    assert [by_role[row["player"]] for row in board["standings"]] == ["p", "r", "q", "s"]
    assert {(by_role[row["player"]], row["rounds_lost"], row["opponents_rounds_won"]) for row in board["standings"]} == {
        ("p", 1, 1), ("r", 0, 0), ("q", 2, 2), ("s", 2, 2),
    }


def test_iatf_event_keeps_the_iatf_order(client, auth_token):
    event_id, roles = _one_swiss_round_played(client, auth_token, "iatf")
    by_role = {player: role for role, player in roles.items()}

    assert [by_role[s["player"]] for s in _scores(client, auth_token, event_id)] == ["r", "p", "q", "s"]
    assert _bracket_pairs(client, auth_token, event_id) == {
        frozenset((roles["r"], roles["s"])), frozenset((roles["p"], roles["q"])),
    }
