"""A Ghost Match is scored like any other Match: the Ghost scores 0 on every
throw, Tie Breaker attempts included, and the result counts in the standings,
Strength of Schedule and Swiss pairing by what actually happened."""
GHOST = "__ghost__"


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _event(client, token, players, **extra):
    body = {"event_name": "Ghost Night", "players": list(players), **extra}
    event = client.post("/event", json=body, headers=_headers(token)).json()
    return event["event_id"], {p["name"]: p["player_id"] for p in event["roster"]}


def _swiss(client, token, event_id, swiss_rounds=2, rounds_per_match=2):
    response = client.put(
        f"/event/{event_id}/swiss-config",
        json={"swiss_matches_per_player": swiss_rounds, "swiss_rounds_per_match": rounds_per_match,
              "pairing_style": "swiss"},
        headers=_headers(token),
    )
    assert response.status_code == 200


def _generate(client, token, event_id):
    response = client.post(f"/event/{event_id}/swiss/generate", headers=_headers(token))
    assert response.status_code == 200
    return response.json()


def _matches(client, token, event_id):
    return client.get(f"/match/event/{event_id}", headers=_headers(token)).json()


def _sides(match, player):
    """The match's players as (player, other)."""
    a, b = match["player_1_id"], match["player_2_id"]
    return (a, b) if a == player else (b, a)


def _play(client, token, match, player, rounds):
    """Throw ``rounds`` (pairs of (player's points, other side's points)), one
    Round each, Tie Breaker attempts arriving as extra Rounds, then finish."""
    headers = _headers(token)
    me, other = _sides(match, player)
    pair = {k: match[k] for k in ("match_id", "player_1_id", "player_2_id")}
    for sequence, (mine, theirs) in enumerate(rounds, start=1):
        round_id = client.post("/round", json={**pair, "sequence": sequence}, headers=headers).json()["round_id"]
        for who, points in ((me, mine), (other, theirs)):
            throw = {"player_id": who, "round_id": round_id, "match_id": match["match_id"],
                     "event_id": match["event_id"], "points": points}
            assert client.post("/throw/submit", json=throw, headers=headers).status_code == 200
    assert client.post(f"/match/{match['match_id']}/finish", headers=headers).status_code == 200


def _standings(client, token, event_id):
    response = client.post(f"/event/{event_id}/swiss/scores", headers=_headers(token))
    assert response.status_code == 200
    return {s["player"]: s for s in response.json()}


def _ghost_match(matches):
    return next(m for m in matches if GHOST in (m["player_1_id"], m["player_2_id"]))


def _real(match):
    return match["player_2_id"] if match["player_1_id"] == GHOST else match["player_1_id"]


def test_level_ghost_match_with_tie_breaker_off_is_half_a_win(client, auth_token):
    event_id, _ = _event(client, auth_token, ["Alice", "Bob", "Carol"], tiebreakers=False)
    _swiss(client, auth_token, event_id)
    ghost_match = _ghost_match(_generate(client, auth_token, event_id))
    player = _real(ghost_match)

    _play(client, auth_token, ghost_match, player, [(0, 0), (0, 0)])

    assert _standings(client, auth_token, event_id)[player]["match_wins"] == 0.5


def test_player_who_wins_more_rounds_than_the_ghost_gets_a_match_win(client, auth_token):
    event_id, _ = _event(client, auth_token, ["Alice", "Bob", "Carol"])
    _swiss(client, auth_token, event_id)
    ghost_match = _ghost_match(_generate(client, auth_token, event_id))
    player = _real(ghost_match)

    _play(client, auth_token, ghost_match, player, [(5, 0), (0, 0)])

    assert _standings(client, auth_token, event_id)[player]["match_wins"] == 1


def test_tie_breaker_hit_against_the_ghost_is_a_match_win(client, auth_token):
    event_id, _ = _event(client, auth_token, ["Alice", "Bob", "Carol"], tiebreakers=True)
    _swiss(client, auth_token, event_id)
    ghost_match = _ghost_match(_generate(client, auth_token, event_id))
    player = _real(ghost_match)

    # Level on Rounds, a missed Tie Breaker attempt, then a hit
    _play(client, auth_token, ghost_match, player, [(0, 0), (0, 0), (0, 0), (1, 0)])

    assert _standings(client, auth_token, event_id)[player]["match_wins"] == 1


def test_rounds_won_highest_round_and_points_from_a_ghost_match_count(client, auth_token):
    event_id, _ = _event(client, auth_token, ["Alice", "Bob", "Carol"])
    _swiss(client, auth_token, event_id)
    ghost_match = _ghost_match(_generate(client, auth_token, event_id))
    player = _real(ghost_match)

    _play(client, auth_token, ghost_match, player, [(5, 0), (3, 0)])

    row = _standings(client, auth_token, event_id)[player]
    assert (row["rounds_won"], row["highest_round"], row["points"]) == (2, 5, 8)


def _drawn_ghost_then_next_swiss_round(client, token):
    """Swiss Round 1 of three Players with Tie Breaker off: the Ghost Match is
    drawn and the real match won. Returns the event, the Players by role and
    the Swiss Round 2 matches."""
    event_id, _ = _event(client, token, ["Alice", "Bob", "Carol"], tiebreakers=False)
    _swiss(client, token, event_id)
    round_1 = _generate(client, token, event_id)
    ghost_match = _ghost_match(round_1)
    drew = _real(ghost_match)
    real_match = next(m for m in round_1 if m is not ghost_match)
    winner, loser = real_match["player_1_id"], real_match["player_2_id"]
    _play(client, token, ghost_match, drew, [(0, 0), (0, 0)])
    _play(client, token, real_match, winner, [(5, 1), (5, 1)])

    response = client.post(f"/event/{event_id}/swiss/next-round", headers=_headers(token))
    assert response.status_code == 200
    round_2 = [m for m in response.json() if m["swiss_round"] == 2]
    return event_id, {"drew": drew, "winner": winner, "loser": loser}, round_2


def test_swiss_pairs_a_drawn_ghost_match_on_its_half_point_record(client, auth_token):
    event_id, _ = _event(client, auth_token, ["Alice", "Bob", "Carol", "Dan", "Eve"], tiebreakers=False)
    _swiss(client, auth_token, event_id)
    round_1 = _generate(client, auth_token, event_id)
    ghost_match = _ghost_match(round_1)
    drew = _real(ghost_match)
    _play(client, auth_token, ghost_match, drew, [(0, 0), (0, 0)])
    winners, losers = set(), set()
    for match in round_1:
        if match is not ghost_match:
            _play(client, auth_token, match, match["player_1_id"], [(5, 1), (5, 1)])
            winners.add(match["player_1_id"])
            losers.add(match["player_2_id"])

    response = client.post(f"/event/{event_id}/swiss/next-round", headers=_headers(auth_token))
    assert response.status_code == 200

    # Records 1, 1, 0.5, 0, 0: the two winners meet, the Ghost Match goes to a
    # loser (the drawer has had one), and the drawer meets the other loser
    pairs = [{m["player_1_id"], m["player_2_id"]} for m in response.json() if m["swiss_round"] == 2]
    assert winners in pairs
    (bye,) = [pair - {GHOST} for pair in pairs if GHOST in pair]
    assert bye < losers
    assert {drew} | (losers - bye) in pairs


def test_ghost_is_left_out_of_standings_but_its_result_counts_for_opponents(client, auth_token):
    event_id, players, round_2 = _drawn_ghost_then_next_swiss_round(client, auth_token)
    real_match = next(m for m in round_2 if GHOST not in (m["player_1_id"], m["player_2_id"]))
    ghost_match = _ghost_match(round_2)
    _play(client, auth_token, real_match, players["winner"], [(5, 1), (5, 1)])
    _play(client, auth_token, ghost_match, players["loser"], [(4, 0), (4, 0)])

    standings = _standings(client, auth_token, event_id)

    assert set(standings) == set(players.values())
    assert standings[players["drew"]]["match_wins"] == 0.5
    # The winner met the loser (1 Ghost Match win) and the drawer (half a win)
    assert standings[players["winner"]]["strength"] == 1.5


def _ghost_match_left_by(client, token, edit):
    """Round Robin of three with Tie Breaker off; Alice leaves before throwing
    (``edit`` is how), so Bob's match against her becomes a Ghost Match."""
    event_id, ids = _event(client, token, ["Alice", "Bob", "Carol"], tiebreakers=False)
    _generate(client, token, event_id)
    edit(event_id, ids["Alice"])
    bob = ids["Bob"]
    ghost_match = next(
        m for m in _matches(client, token, event_id)
        if {m["player_1_id"], m["player_2_id"]} == {bob, GHOST}
    )
    return event_id, bob, ghost_match


def test_ghost_match_left_by_a_removed_opponent_is_scored_the_same_way(client, auth_token):
    def remove(event_id, player_id):
        response = client.delete(f"/event/{event_id}/player/{player_id}", headers=_headers(auth_token))
        assert response.status_code == 200

    event_id, bob, ghost_match = _ghost_match_left_by(client, auth_token, remove)
    _play(client, auth_token, ghost_match, bob, [(0, 0), (0, 0)])

    assert _standings(client, auth_token, event_id)[bob]["match_wins"] == 0.5


def test_ghost_match_left_by_an_opponent_who_left_early_is_scored_the_same_way(client, auth_token):
    def leave(event_id, player_id):
        response = client.post(f"/event/{event_id}/player/{player_id}/leave", headers=_headers(auth_token))
        assert response.status_code == 200

    event_id, bob, ghost_match = _ghost_match_left_by(client, auth_token, leave)
    _play(client, auth_token, ghost_match, bob, [(0, 0), (0, 0)])

    assert _standings(client, auth_token, event_id)[bob]["match_wins"] == 0.5
