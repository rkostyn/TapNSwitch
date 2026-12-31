"""Swiss: paired a round at a time by match record; standings by record first."""
import random
import uuid
from types import SimpleNamespace

from app.services.swiss import had_ghost_match, match_wins, pair_round, played_pairs, strength_of_schedule
from app.services.tournament import GHOST_PLAYER_ID, compute_swiss_standings
from app.tests.helpers import headers, win

GHOST = GHOST_PLAYER_ID


def _m(p1, p2, winner=None, finished=True, match_id=None):
    return SimpleNamespace(
        match_id=match_id or uuid.uuid4().hex, player_1_id=p1, player_2_id=p2,
        winner_id=winner, is_finished=finished,
    )


def _everyone_once(pairs, players):
    seen = [p for pair in pairs for p in pair if p != GHOST]
    return sorted(seen) == sorted(players)


# ---------------------------------------------------------------------------
# Pairing
# ---------------------------------------------------------------------------

def test_round_one_is_random_and_everyone_plays_once():
    players = [f"p{i}" for i in range(8)]
    seen = set()
    for seed in range(20):
        pairs = pair_round(players, dict.fromkeys(players, 0.0), set(), set(), random.Random(seed))
        assert len(pairs) == 4 and _everyone_once(pairs, players)
        seen.add(frozenset(frozenset(p) for p in pairs))
    assert len(seen) > 5  # not the same draw every time


def test_odd_count_gives_one_ghost_match():
    players = ["a", "b", "c", "d", "e"]
    pairs = pair_round(players, dict.fromkeys(players, 0.0), set(), set(), random.Random(1))
    assert _everyone_once(pairs, players)
    assert sum(GHOST in pair for pair in pairs) == 1


def test_round_two_puts_winners_against_winners():
    winners, losers = ["w1", "w2", "w3", "w4"], ["l1", "l2", "l3", "l4"]
    wins = {**dict.fromkeys(winners, 1.0), **dict.fromkeys(losers, 0.0)}
    played = {frozenset(p) for p in zip(winners, losers, strict=True)}
    for seed in range(20):
        pairs = pair_round(winners + losers, wins, played, set(), random.Random(seed))
        assert all(wins[a] == wins[b] for a, b in pairs), pairs


def test_round_three_keeps_two_and_oh_together():
    wins = {"a": 2, "b": 2, "c": 1, "d": 1, "e": 1, "f": 1, "g": 0, "h": 0}
    played = {frozenset(p) for p in [("a", "c"), ("b", "d"), ("e", "g"), ("f", "h"),
                                     ("a", "e"), ("b", "f"), ("c", "g"), ("d", "h")]}
    for seed in range(20):
        pairs = pair_round(list(wins), wins, played, set(), random.Random(seed))
        assert ("a", "b") in pairs or ("b", "a") in pairs
        assert all(wins[x] == wins[y] for x, y in pairs)


def test_an_odd_group_floats_to_the_closest_record():
    wins = {"a": 2, "b": 1, "c": 1, "d": 1, "e": 0, "f": 0}
    pairs = pair_round(list(wins), wins, set(), set(), random.Random(3))
    partner = {x: y for pair in pairs for x, y in (pair, pair[::-1])}
    assert wins[partner["a"]] == 1  # nobody else has 2; the next record down
    # a-b, then the 1-0s and 0-1s among themselves: the least mismatch possible
    assert sum(abs(wins[x] - wins[y]) for x, y in pairs) == 1


def test_rematches_are_avoided_until_they_cannot_be():
    wins = {"a": 1, "b": 1, "c": 0, "d": 0}
    pairs = pair_round(list(wins), wins, {frozenset(("a", "b"))}, set(), random.Random(0))
    assert frozenset(("a", "b")) not in {frozenset(p) for p in pairs}
    # Two throwers can only meet again
    assert pair_round(["a", "b"], {"a": 1, "b": 0}, {frozenset(("a", "b"))}, set()) in ([("a", "b")], [("b", "a")])


def test_the_ghost_match_goes_to_the_lowest_record_without_one():
    wins = {"a": 1, "b": 1, "c": 0, "d": 0, "e": 0}
    pairs = pair_round(list(wins), wins, set(), {"e"}, random.Random(0))
    ghost_player = next(p for p, q in pairs if q == GHOST)
    assert ghost_player in {"c", "d"}  # lowest record, and e already had one


# ---------------------------------------------------------------------------
# Records and standings
# ---------------------------------------------------------------------------

def test_records_count_wins_and_level_matches_as_halves():
    matches = [
        _m("a", "b", "a"),                       # a wins
        _m("c", GHOST, "c"),                     # c beats the Ghost: a win
        _m("b", "d", None),                      # finished level: half each
        _m("d", "e", "e", finished=False),       # not finished: nothing yet
    ]
    wins = match_wins(["a", "b", "c", "d", "e"], matches)
    assert wins == {"a": 1, "b": 0.5, "c": 1, "d": 0.5, "e": 0}
    assert had_ghost_match(matches) == {"c"}
    assert frozenset(("a", "b")) in played_pairs(matches)


def test_strength_of_schedule_adds_up_opponents_wins():
    matches = [_m("a", "b", "a"), _m("c", "d", "c"), _m("a", "c", "a"), _m("b", "d", "b")]
    wins = match_wins("abcd", matches)  # a 2, b 1, c 1, d 0
    assert strength_of_schedule("abcd", matches, wins) == {"a": 2, "b": 2, "c": 2, "d": 2}


def _throw(player, match_id, round_id, points):
    return SimpleNamespace(player_id=player, match_id=match_id, round_id=round_id, points=points)


def test_standings_rank_match_wins_before_axe_points():
    m1, m2 = _m("a", "b", "a", match_id="m1"), _m("c", "d", "c", match_id="m2")
    throws = [
        _throw("a", "m1", "r1", 3), _throw("b", "m1", "r1", 2),   # a wins on a low score
        _throw("c", "m2", "r2", 25), _throw("d", "m2", "r2", 24),  # d loses with lots of points
    ]
    order = [s["player"] for s in compute_swiss_standings(list("abcd"), [m1, m2], throws)]
    assert order.index("a") < order.index("d")


def test_standings_tiebreaks_in_order():
    # All 1-0. Rounds won, then best Round, then points, then Strength of Schedule.
    ms = [_m("a", "x", "a", match_id="m1"), _m("b", "y", "b", match_id="m2"),
          _m("c", "z", "c", match_id="m3"), _m("d", "w", "d", match_id="m4")]
    throws = [
        _throw("a", "m1", "r1", 10), _throw("x", "m1", "r1", 0), _throw("a", "m1", "r2", 10), _throw("x", "m1", "r2", 0),
        _throw("b", "m2", "r3", 12), _throw("y", "m2", "r3", 0), _throw("b", "m2", "r4", 1), _throw("y", "m2", "r4", 5),
        _throw("c", "m3", "r5", 9), _throw("z", "m3", "r5", 0), _throw("c", "m3", "r6", 9), _throw("z", "m3", "r6", 10),
    ]
    standings = compute_swiss_standings(list("abcd") + list("xyzw"), ms, throws)
    top = [s["player"] for s in standings[:4]]
    # a: 2 rounds won. b and c: 1 round won each; b's best round (12) beats c's (9). d: no rounds thrown.
    assert top == ["a", "b", "c", "d"]


def test_strength_of_schedule_is_the_last_tiebreak():
    ms = [_m("a", "x", "a", match_id="m1"), _m("b", "y", "b", match_id="m2"), _m("x", "z", "x", match_id="m3")]
    standings = compute_swiss_standings(["a", "b", "x", "y", "z"], ms, [])
    order = [s["player"] for s in standings]
    # a and b: 1 win each, no throws; a's opponent x has a win, b's opponent y doesn't
    assert order.index("a") < order.index("b")
    assert next(s for s in standings if s["player"] == "a")["strength_of_schedule"] == 1


def test_only_opponents_of_finished_matches_count_and_a_rematch_counts_twice():
    # a has met x (1 win) twice and is part way through a Match with z (1 win)
    ms = [_m("a", "x", "a"), _m("a", "x", "a"), _m("x", "w", "x"), _m("z", "w", "z"), _m("a", "z", finished=False)]
    wins = match_wins("axwz", ms)
    assert strength_of_schedule("axwz", ms, wins)["a"] == 2


def test_a_removed_opponent_counts_with_what_they_had_earned():
    # x beat y and lost to a, then was Removed: not among the Players
    ms = [_m("x", "y", "x", match_id="m1"), _m("a", "x", "a", match_id="m2")]
    throws = [
        _throw("x", "m1", "r1", 5), _throw("y", "m1", "r1", 0), _throw("x", "m1", "r2", 5), _throw("y", "m1", "r2", 0),
        _throw("a", "m2", "r3", 5), _throw("x", "m2", "r3", 0), _throw("a", "m2", "r4", 0), _throw("x", "m2", "r4", 5),
    ]
    rows = {s["player"]: s for s in compute_swiss_standings(["a", "y"], ms, throws)}
    assert set(rows) == {"a", "y"}
    assert (rows["a"]["strength_of_schedule"], rows["a"]["opponents_rounds_won"]) == (1, 3)


# ---------------------------------------------------------------------------
# Through the API: a round at a time, on the coach's button
# ---------------------------------------------------------------------------

def test_swiss_rounds_are_paired_by_record_on_request(client, auth_token):
    players = [f"T{i}" for i in range(8)]
    body = {"event_name": "Swiss night", "players": players, "event_type": "tournament",
            "swiss_matches_per_player": 3}
    event = client.post("/event", json=body, headers=headers(auth_token)).json()
    event_id = event["event_id"]
    url = f"/event/{event_id}/swiss"

    round_matches = client.post(f"{url}/generate", headers=headers(auth_token)).json()
    assert len(round_matches) == 4 and {m["swiss_round"] for m in round_matches} == {1}
    assert client.get(f"/event/{event_id}", headers=headers(auth_token)).json()["swiss_round"] == 1

    # Not until the Swiss Round is finished
    refused = client.post(f"{url}/next-round", headers=headers(auth_token))
    assert refused.status_code == 409 and "Swiss Round 1 isn't finished" in refused.json()["detail"]

    for swiss_round in (1, 2, 3):
        for match in round_matches:
            win(client, auth_token, match, match["player_1_id"])
        if swiss_round == 3:
            break
        everything = client.post(f"{url}/next-round", headers=headers(auth_token)).json()
        finished = [m for m in everything if m["is_finished"]]
        wins = {r["player_id"]: sum(m["winner_id"] == r["player_id"] for m in finished) for r in event["roster"]}
        round_matches = [m for m in everything if m["swiss_round"] == swiss_round + 1]
        assert len(round_matches) == 4
        # Equal records meet: winners v winners, 2-0 v 2-0, ...
        assert all(wins[m["player_1_id"]] == wins[m["player_2_id"]] for m in round_matches)
        # No rematches
        earlier = {frozenset((m["player_1_id"], m["player_2_id"])) for m in finished}
        assert not earlier & {frozenset((m["player_1_id"], m["player_2_id"])) for m in round_matches}

    done = client.post(f"{url}/next-round", headers=headers(auth_token))
    assert done.status_code == 409 and "All 3 swiss rounds" in done.json()["detail"]

    standings = client.post(f"{url}/scores", headers=headers(auth_token)).json()
    assert standings[0]["match_wins"] == 3
    assert [s["match_wins"] for s in standings] == sorted((s["match_wins"] for s in standings), reverse=True)


def test_round_robin_is_not_paired_by_round(client, auth_token):
    event = client.post("/event", json={"event_name": "Floor", "players": ["A", "B", "C"]}, headers=headers(auth_token)).json()
    matches = client.post(f"/event/{event['event_id']}/swiss/generate", headers=headers(auth_token)).json()
    assert len(matches) == 3 and all(m["swiss_round"] is None for m in matches)
    assert client.post(f"/event/{event['event_id']}/swiss/next-round", headers=headers(auth_token)).status_code == 409


# ---------------------------------------------------------------------------
# The bracket cut
# ---------------------------------------------------------------------------

def _standings_event(client, token, players, **extra):
    body = {"event_name": "Cut", "players": players, "event_type": "tournament",
            "swiss_matches_per_player": 1, **extra}
    event = client.post("/event", json=body, headers=headers(token)).json()
    for match in client.post(f"/event/{event['event_id']}/swiss/generate", headers=headers(token)).json():
        win(client, token, match, match["player_1_id"])
    standings = client.post(f"/event/{event['event_id']}/swiss/scores", headers=headers(token)).json()
    return event, [s["player"] for s in standings]


def test_only_the_top_of_the_standings_make_the_bracket(client, auth_token):
    event, order = _standings_event(client, auth_token, [f"T{i}" for i in range(8)], bracket_size=4)
    assert event["bracket_size"] == 4
    assert client.get(f"/event/{event['event_id']}/board").json()["bracket_size"] == 4
    bracket = client.post(f"/event/{event['event_id']}/bracket/generate", json={}, headers=headers(auth_token)).json()
    first_round = sorted((m for m in bracket if m["bracket_round"] == 1), key=lambda m: m["bracket_slot"])
    # Opposite seeds: 1 v 4, 2 v 3
    assert [{m["player_1_id"], m["player_2_id"]} for m in first_round] == [{order[0], order[3]}, {order[1], order[2]}]
    assert len(bracket) == 3


def test_the_cut_can_be_changed_when_the_bracket_starts(client, auth_token):
    event, order = _standings_event(client, auth_token, [f"S{i}" for i in range(8)], bracket_size=4)
    bracket = client.post(f"/event/{event['event_id']}/bracket/generate", json={"players": 8},
                          headers=headers(auth_token)).json()
    first_round = sorted((m for m in bracket if m["bracket_round"] == 1), key=lambda m: m["bracket_slot"])
    pairs = [{m["player_1_id"], m["player_2_id"]} for m in first_round]
    # 1 v 8, 4 v 5, 2 v 7, 3 v 6: top against bottom, middle against middle
    assert pairs == [{order[0], order[7]}, {order[3], order[4]}, {order[1], order[6]}, {order[2], order[5]}]
    assert client.get(f"/event/{event['event_id']}", headers=headers(auth_token)).json()["bracket_size"] == 8


def test_a_cut_that_isnt_a_power_of_two_gives_the_top_seeds_byes(client, auth_token):
    event, order = _standings_event(client, auth_token, [f"B{i}" for i in range(8)], bracket_size=6)
    bracket = client.post(f"/event/{event['event_id']}/bracket/generate", json={}, headers=headers(auth_token)).json()
    seeded = {p for m in bracket if m["bracket_round"] == 1 for p in (m["player_1_id"], m["player_2_id"]) if p}
    assert seeded == set(order[:6])
    byes = [m for m in bracket if m["bracket_round"] == 1 and m["is_finished"]]
    assert {m["winner_id"] for m in byes} == {order[0], order[1]}


def test_board_standings_count_wins_from_finished_matches(client, auth_token):
    event, _ = _standings_event(client, auth_token, ["W1", "W2", "W3", "W4"])
    board = client.get(f"/event/{event['event_id']}/board").json()
    assert sorted(row["match_wins"] for row in board["standings"]) == [0, 0, 1, 1]
    assert all(row["strength_of_schedule"] is not None for row in board["standings"])


async def test_standings_saved_before_match_records_show_as_unknown(client, auth_token, mongo_client):
    from app.db.mongo import DB_NAME
    from app.models.event import SwissStanding

    old = SwissStanding(player="a", points=10, rounds_won=2, highest_round=6, matches_played=1)
    assert old.match_wins is None and old.strength_of_schedule is None

    # Standings stored under the older "strength" field name read back as strength_of_schedule
    event, _ = _standings_event(client, auth_token, ["A", "B"])
    events = await mongo_client.get_collection(DB_NAME, "events")
    await events.update_one(
        {"event_id": event["event_id"]},
        {"$set": {"swiss_standings": [{"player": "p1", "match_wins": 1.0, "points": 10, "rounds_won": 2,
                                       "highest_round": 5, "matches_played": 1, "strength": 1.5}]}},
    )
    loaded = client.get(f"/event/{event['event_id']}", headers=headers(auth_token)).json()
    assert loaded["swiss_standings"][0]["strength_of_schedule"] == 1.5
    assert "strength" not in loaded["swiss_standings"][0]



def test_a_coach_can_pair_the_next_round_with_matches_still_open(client, auth_token):
    body = {"event_name": "Early", "players": ["E1", "E2", "E3", "E4"], "event_type": "tournament"}
    event_id = client.post("/event", json=body, headers=headers(auth_token)).json()["event_id"]
    first, second = client.post(f"/event/{event_id}/swiss/generate", headers=headers(auth_token)).json()
    win(client, auth_token, first, first["player_1_id"])

    assert client.post(f"/event/{event_id}/swiss/next-round", headers=headers(auth_token)).status_code == 409
    response = client.post(f"/event/{event_id}/swiss/next-round", params={"force": True}, headers=headers(auth_token))
    assert response.status_code == 200
    matches = response.json()
    assert {m["swiss_round"] for m in matches} == {1, 2}
    # The open match is still there to finish
    still_open = next(m for m in matches if m["match_id"] == second["match_id"])
    assert not still_open["is_finished"]


# ---------------------------------------------------------------------------
# Scoring options
# ---------------------------------------------------------------------------

def test_without_tie_breakers_the_higher_total_wins_a_match_level_on_rounds():
    from app.services.tournament import compute_match_winner

    throws = [_throw("a", "m", "r1", 20), _throw("b", "m", "r1", 10),   # a takes round 1
              _throw("a", "m", "r2", 9), _throw("b", "m", "r2", 12)]    # b takes round 2
    assert compute_match_winner("a", "b", throws) is None               # Tie Breaker decides
    assert compute_match_winner("a", "b", throws, tiebreakers=False) == "a"  # 29 v 22
    level = [_throw("a", "m", "r1", 10), _throw("b", "m", "r1", 9),
             _throw("a", "m", "r2", 9), _throw("b", "m", "r2", 10)]
    assert compute_match_winner("a", "b", level, tiebreakers=False) is None  # a tie


def test_quarterfinals_and_finals_can_be_longer():
    from app.services.tournament import build_bracket_matches

    matches = build_bracket_matches([f"s{i}" for i in range(16)], "e", 3, finals_rounds_per_match=5, ruleset="iatf")
    by_round = {}
    for m in matches:
        by_round.setdefault(m["bracket_round"], set()).add(m["rounds_per_match"])
    # 16 seeds: round of 16, quarterfinals, semifinals, final
    assert by_round == {1: {3}, 2: {5}, 3: {5}, 4: {5}}


def test_event_settings_carry_into_the_bracket_and_board(client, auth_token):
    event, order = _standings_event(client, auth_token, [f"F{i}" for i in range(4)],
                                    finals_rounds_per_match=5, tiebreakers=False,
                                    out_of_reach=True, play_all_rounds=False)
    assert (event["tiebreakers"], event["out_of_reach"], event["play_all_rounds"]) == (False, True, False)
    event_id = event["event_id"]
    assert client.get(f"/event/{event_id}/board").json()["bracket"] == []
    bracket = client.post(f"/event/{event_id}/bracket/generate", json={"rounds_per_match": 3},
                          headers=headers(auth_token)).json()
    assert {m["rounds_per_match"] for m in bracket} == {5}  # 4 seeds: semifinals and final
    board = client.get(f"/event/{event_id}/board").json()["bracket"]
    assert [(m["round"], m["slot"]) for m in board] == [(1, 0), (1, 1), (2, 0)]
    assert {m["player1"] for m in board if m["round"] == 1} <= set(
        r["name"] for r in client.get(f"/event/{event_id}", headers=headers(auth_token)).json()["roster"]
    )
