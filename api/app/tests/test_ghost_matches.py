"""A Ghost Match is scored like any other Match: the Ghost scores 0 on every
throw, Tie Breaker attempts included, and the result counts in the standings,
Strength of Schedule and Swiss pairing by what actually happened."""
from app.db.mongo import DB_NAME
from app.services.tournament import GHOST_PLAYER_ID as GHOST
from app.tests.conftest import _fake_mongo
from app.tests.helpers import generate, headers, play


def _event(client, token, players, **extra):
    body = {"event_name": "Ghost Night", "players": list(players), **extra}
    event = client.post("/event", json=body, headers=headers(token)).json()
    return event["event_id"], {p["name"]: p["player_id"] for p in event["roster"]}


def _swiss(client, token, event_id, swiss_rounds=2, rounds_per_match=2):
    response = client.put(
        f"/event/{event_id}/swiss-config",
        json={"swiss_matches_per_player": swiss_rounds, "swiss_rounds_per_match": rounds_per_match,
              "pairing_style": "swiss"},
        headers=headers(token),
    )
    assert response.status_code == 200


def _matches(client, token, event_id):
    return client.get(f"/match/event/{event_id}", headers=headers(token)).json()


def _players(match):
    """Both sides of a match, Ghost included."""
    return match["player_1_id"], match["player_2_id"]


def _standings(client, token, event_id):
    response = client.post(f"/event/{event_id}/swiss/scores", params={"force": True}, headers=headers(token))
    assert response.status_code == 200
    return {s["player"]: s for s in response.json()}


def _ghost_match(matches):
    return next(m for m in matches if GHOST in _players(m))


def _real(match):
    (player,) = set(_players(match)) - {GHOST}
    return player


def test_level_ghost_match_with_tie_breaker_off_is_half_a_win(client, auth_token):
    event_id, _ = _event(client, auth_token, ["Alice", "Bob", "Carol"], tiebreakers=False)
    _swiss(client, auth_token, event_id)
    ghost_match = _ghost_match(generate(client, auth_token, event_id))
    player = _real(ghost_match)

    play(client, auth_token, ghost_match, player, [(0, 0), (0, 0)])

    assert _standings(client, auth_token, event_id)[player]["match_wins"] == 0.5


def test_player_who_wins_more_rounds_than_the_ghost_gets_a_match_win(client, auth_token):
    event_id, _ = _event(client, auth_token, ["Alice", "Bob", "Carol"])
    _swiss(client, auth_token, event_id)
    ghost_match = _ghost_match(generate(client, auth_token, event_id))
    player = _real(ghost_match)

    play(client, auth_token, ghost_match, player, [(5, 0), (0, 0)])

    assert _standings(client, auth_token, event_id)[player]["match_wins"] == 1


def test_tie_breaker_hit_against_the_ghost_is_a_match_win(client, auth_token):
    event_id, _ = _event(client, auth_token, ["Alice", "Bob", "Carol"], tiebreakers=True)
    _swiss(client, auth_token, event_id)
    ghost_match = _ghost_match(generate(client, auth_token, event_id))
    player = _real(ghost_match)

    # Level on Rounds, a missed Tie Breaker attempt, then a hit
    play(client, auth_token, ghost_match, player, [(0, 0), (0, 0)], tie_breaker=[(0, 0), (1, 0)])

    assert _standings(client, auth_token, event_id)[player]["match_wins"] == 1


def test_tie_breaker_throws_against_the_ghost_are_not_rounds_in_the_standings(client, auth_token):
    # The Player scores 0 in every Round, then wins the Tie Breaker at the bull
    event_id, _ = _event(client, auth_token, ["Alice", "Bob", "Carol"], tiebreakers=True)
    _swiss(client, auth_token, event_id)
    ghost_match = _ghost_match(generate(client, auth_token, event_id))
    player = _real(ghost_match)

    play(client, auth_token, ghost_match, player, [(0, 0), (0, 0)], tie_breaker=[(5, 0)])

    row = _standings(client, auth_token, event_id)[player]
    assert row["match_wins"] == 1
    assert (row["rounds_won"], row["highest_round"], row["points"]) == (0, 0, 0)


def test_rounds_won_highest_round_and_points_from_a_ghost_match_count(client, auth_token):
    event_id, _ = _event(client, auth_token, ["Alice", "Bob", "Carol"])
    _swiss(client, auth_token, event_id)
    ghost_match = _ghost_match(generate(client, auth_token, event_id))
    player = _real(ghost_match)

    play(client, auth_token, ghost_match, player, [(5, 0), (3, 0)])

    row = _standings(client, auth_token, event_id)[player]
    assert (row["rounds_won"], row["highest_round"], row["points"]) == (2, 5, 8)


def _drawn_ghost_then_next_swiss_round(client, token):
    """Swiss Round 1 of three Players with Tie Breaker off: the Ghost Match is
    drawn and the real match won. Returns the event, the Players by role and
    the Swiss Round 2 matches."""
    event_id, _ = _event(client, token, ["Alice", "Bob", "Carol"], tiebreakers=False)
    _swiss(client, token, event_id)
    round_1 = generate(client, token, event_id)
    ghost_match = _ghost_match(round_1)
    drew = _real(ghost_match)
    real_match = next(m for m in round_1 if m is not ghost_match)
    winner, loser = _players(real_match)
    play(client, token, ghost_match, drew, [(0, 0), (0, 0)])
    play(client, token, real_match, winner, [(5, 1), (5, 1)])

    response = client.post(f"/event/{event_id}/swiss/next-round", headers=headers(token))
    assert response.status_code == 200
    round_2 = [m for m in response.json() if m["swiss_round"] == 2]
    return event_id, {"drew": drew, "winner": winner, "loser": loser}, round_2


def test_swiss_pairs_a_drawn_ghost_match_on_its_half_point_record(client, auth_token):
    event_id, _ = _event(client, auth_token, ["Alice", "Bob", "Carol", "Dan", "Eve"], tiebreakers=False)
    _swiss(client, auth_token, event_id)
    round_1 = generate(client, auth_token, event_id)
    ghost_match = _ghost_match(round_1)
    drew = _real(ghost_match)
    play(client, auth_token, ghost_match, drew, [(0, 0), (0, 0)])
    winners, losers = set(), set()
    for match in round_1:
        if match is not ghost_match:
            winner, loser = _players(match)
            play(client, auth_token, match, winner, [(5, 1), (5, 1)])
            winners.add(winner)
            losers.add(loser)

    response = client.post(f"/event/{event_id}/swiss/next-round", headers=headers(auth_token))
    assert response.status_code == 200

    # Records 1, 1, 0.5, 0, 0: the two winners meet, the Ghost Match goes to a
    # loser (the drawer has had one), and the drawer meets the other loser
    pairs = [set(_players(m)) for m in response.json() if m["swiss_round"] == 2]
    assert winners in pairs
    (ghost_player,) = [pair - {GHOST} for pair in pairs if GHOST in pair]
    assert ghost_player < losers
    assert {drew} | (losers - ghost_player) in pairs


def test_ghost_is_left_out_of_standings_but_its_result_counts_for_opponents(client, auth_token):
    event_id, players, round_2 = _drawn_ghost_then_next_swiss_round(client, auth_token)
    real_match = next(m for m in round_2 if GHOST not in _players(m))
    ghost_match = _ghost_match(round_2)
    play(client, auth_token, real_match, players["winner"], [(5, 1), (5, 1)])
    play(client, auth_token, ghost_match, players["loser"], [(3, 0), (3, 0)])

    standings = _standings(client, auth_token, event_id)

    assert set(standings) == set(players.values())
    assert standings[players["drew"]]["match_wins"] == 0.5
    # The winner met the loser (1 Ghost Match win) and the drawer (half a win)
    assert standings[players["winner"]]["strength_of_schedule"] == 1.5


def _ghost_match_left_by(client, token, edit):
    """Round Robin of three with Tie Breaker off; Alice leaves before throwing
    (``edit`` is how), so Bob's match against her becomes a Ghost Match."""
    event_id, ids = _event(client, token, ["Alice", "Bob", "Carol"], tiebreakers=False)
    assert client.get(f"/event/{event_id}", headers=headers(token)).json()["pairing_style"] == "round_robin"
    generate(client, token, event_id)
    edit(event_id, ids["Alice"])
    bob = ids["Bob"]
    ghost_match = next(
        m for m in _matches(client, token, event_id)
        if set(_players(m)) == {bob, GHOST}
    )
    return event_id, bob, ghost_match


def test_round_robin_ghost_match_left_by_a_removed_opponent_is_scored_by_its_result(client, auth_token):
    def remove(event_id, player_id):
        response = client.delete(f"/event/{event_id}/player/{player_id}", headers=headers(auth_token))
        assert response.status_code == 200

    event_id, bob, ghost_match = _ghost_match_left_by(client, auth_token, remove)
    play(client, auth_token, ghost_match, bob, [(0, 0), (0, 0)])

    assert _standings(client, auth_token, event_id)[bob]["match_wins"] == 0.5


def test_round_robin_ghost_match_left_by_an_opponent_who_left_early_is_scored_by_its_result(client, auth_token):
    def leave(event_id, player_id):
        response = client.post(f"/event/{event_id}/player/{player_id}/leave", headers=headers(auth_token))
        assert response.status_code == 200

    event_id, bob, ghost_match = _ghost_match_left_by(client, auth_token, leave)
    play(client, auth_token, ghost_match, bob, [(0, 0), (0, 0)])

    assert _standings(client, auth_token, event_id)[bob]["match_wins"] == 0.5


def test_standings_stored_before_ghost_matches_were_scored_are_read_corrected(client, auth_token):
    def remove(event_id, player_id):
        response = client.delete(f"/event/{event_id}/player/{player_id}", headers=headers(auth_token))
        assert response.status_code == 200

    event_id, bob, ghost_match = _ghost_match_left_by(client, auth_token, remove)
    play(client, auth_token, ghost_match, bob, [(0, 0), (0, 0)])
    _standings(client, auth_token, event_id)
    # Scores generated when a Ghost Match always counted as a win
    (stored,) = [e for e in _fake_mongo._get_or_create(DB_NAME, "events")._docs if e["event_id"] == event_id]
    for row in stored["swiss_standings"]:
        if row["player"] == bob:
            row["match_wins"] = 1

    response = client.get(f"/event/{event_id}/standings", headers=headers(auth_token))

    assert response.status_code == 200
    assert {s["player"]: s for s in response.json()}[bob]["match_wins"] == 0.5


def test_a_swiss_ghost_match_gets_the_events_ruleset(client, auth_token):
    event_id, _ = _event(client, auth_token, ["Alice", "Bob", "Carol"], ruleset="urban")
    _swiss(client, auth_token, event_id)

    ghost_match = _ghost_match(generate(client, auth_token, event_id))

    assert ghost_match["ruleset"] == "urban"


def test_a_ghost_match_left_by_an_opponent_who_left_early_gets_the_events_ruleset(client, auth_token):
    event_id, ids = _event(client, auth_token, ["Alice", "Bob", "Carol"], ruleset="urban")
    generate(client, auth_token, event_id)

    response = client.post(f"/event/{event_id}/player/{ids['Alice']}/leave", headers=headers(auth_token))
    assert response.status_code == 200

    ghost_matches = [m for m in _matches(client, auth_token, event_id) if GHOST in _players(m)]
    assert ghost_matches and {m["ruleset"] for m in ghost_matches} == {"urban"}
