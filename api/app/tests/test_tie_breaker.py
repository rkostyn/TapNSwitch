"""The Tie Breaker through the API: each attempt is stored on its Match, not
as a Round, and the API refuses a Throw out of turn or out of phase."""
import pytest

from app.tests.helpers import generate, headers, play, throw_round


@pytest.fixture
def level_match(client, auth_token):
    """A one-Round Match between Ana and Ben, the Round thrown level (5 v 5)."""
    event = client.post("/event", json={"event_name": "Tie Night", "players": ["Ana", "Ben"]},
                        headers=headers(auth_token)).json()
    ana, ben = (p["player_id"] for p in event["roster"])
    match = client.post("/match", json={"event_id": event["event_id"], "player_1_id": ana, "player_2_id": ben,
                                        "sequence": 1, "rounds_per_match": 1},
                        headers=headers(auth_token)).json()
    match_id = match["match_id"]
    throw_round(client, auth_token, match, 1, [5, 0, 0, 0, 0], [5, 0, 0, 0, 0])
    return {"match_id": match_id, "ana": ana, "ben": ben, "event_id": event["event_id"]}


def tie_breaker_throw(client, token, match, attempt, player, points, clutch=False):
    body = {"player_id": match[player], "match_id": match["match_id"], "tie_breaker_attempt": attempt,
            "points": points, "clutch_called": clutch}
    return client.post("/throw/submit", json=body, headers=headers(token))


def get_match(client, token, match):
    return client.get(f"/match/{match['match_id']}", headers=headers(token)).json()


def test_a_tie_breaker_attempt_is_stored_on_the_match_not_as_a_round(client, auth_token, level_match):
    assert tie_breaker_throw(client, auth_token, level_match, 1, "ana", 5).status_code == 200
    assert tie_breaker_throw(client, auth_token, level_match, 1, "ben", 3).status_code == 200

    attempts = get_match(client, auth_token, level_match)["tie_breaker"]
    assert [a["phase"] for a in attempts] == ["bull"]
    assert [(t["player_id"], t["points"]) for t in attempts[0]["throws"]] == [
        (level_match["ana"], 5), (level_match["ben"], 3),
    ]
    rounds = client.get(f"/round/match/{level_match['match_id']}", headers=headers(auth_token)).json()
    assert [r["sequence"] for r in rounds] == [1]
    throws = client.get("/throw/search", params={"match_id": level_match["match_id"]},
                        headers=headers(auth_token)).json()
    assert len(throws) == 10


def throw_into_round(client, token, match, round_id, player, points, clutch=False):
    body = {"player_id": match[player], "round_id": round_id, "match_id": match["match_id"],
            "points": points, "clutch_called": clutch}
    return client.post("/throw/submit", json=body, headers=headers(token))


@pytest.fixture
def fresh_round(client, auth_token):
    """A three-Round Match between Ana and Ben, and its first Round, not yet thrown."""
    event = client.post("/event", json={"event_name": "Round Night", "players": ["Ana", "Ben"]},
                        headers=headers(auth_token)).json()
    ana, ben = (p["player_id"] for p in event["roster"])
    match_id = client.post("/match", json={"event_id": event["event_id"], "player_1_id": ana, "player_2_id": ben,
                                           "sequence": 1, "rounds_per_match": 3},
                           headers=headers(auth_token)).json()["match_id"]
    round_id = client.post("/round", json={"match_id": match_id, "player_1_id": ana, "player_2_id": ben,
                                           "sequence": 1}, headers=headers(auth_token)).json()["round_id"]
    return {"match_id": match_id, "ana": ana, "ben": ben}, round_id


# --- Throw position in a Round ----------------------------------------------

def test_a_clutch_is_refused_before_a_players_last_axe(client, auth_token, fresh_round):
    match, round_id = fresh_round
    for _ in range(3):
        assert throw_into_round(client, auth_token, match, round_id, "ana", 1).status_code == 200

    response = throw_into_round(client, auth_token, match, round_id, "ana", 7, clutch=True)

    assert response.status_code == 422
    assert "last axe" in response.json()["detail"]


def test_a_clutch_is_taken_on_a_players_last_axe(client, auth_token, fresh_round):
    match, round_id = fresh_round
    for _ in range(4):
        throw_into_round(client, auth_token, match, round_id, "ana", 1)
        throw_into_round(client, auth_token, match, round_id, "ben", 1)

    assert throw_into_round(client, auth_token, match, round_id, "ana", 7, clutch=True).status_code == 200


def test_a_sixth_throw_in_a_round_is_refused(client, auth_token, fresh_round):
    match, round_id = fresh_round
    for _ in range(5):
        assert throw_into_round(client, auth_token, match, round_id, "ben", 3).status_code == 200

    response = throw_into_round(client, auth_token, match, round_id, "ben", 3)

    assert response.status_code == 422
    assert "5 axes" in response.json()["detail"]


def test_an_edit_that_frees_the_last_axe_may_call_a_clutch(client, auth_token, fresh_round):
    # The last axe is removed, then a new one is checked like any other
    match, round_id = fresh_round
    ids = [throw_into_round(client, auth_token, match, round_id, "ana", 1).json()["throw_id"] for _ in range(5)]
    assert client.delete(f"/throw/{ids[-1]}", headers=headers(auth_token)).status_code == 204

    assert throw_into_round(client, auth_token, match, round_id, "ana", 7, clutch=True).status_code == 200


# --- The Tie Breaker ----------------------------------------------------------

def test_a_second_throw_by_the_same_player_in_an_attempt_is_refused(client, auth_token, level_match):
    tie_breaker_throw(client, auth_token, level_match, 1, "ana", 3)

    response = tie_breaker_throw(client, auth_token, level_match, 1, "ana", 5)

    assert response.status_code == 409
    assert [len(a["throws"]) for a in get_match(client, auth_token, level_match)["tie_breaker"]] == [1]


def test_the_next_attempt_waits_for_both_players(client, auth_token, level_match):
    tie_breaker_throw(client, auth_token, level_match, 1, "ana", 3)

    assert tie_breaker_throw(client, auth_token, level_match, 2, "ben", 3).status_code == 409


def test_a_level_attempt_opens_the_next_one_and_never_writes_into_an_old_one(client, auth_token, level_match):
    tie_breaker_throw(client, auth_token, level_match, 1, "ana", 3)
    tie_breaker_throw(client, auth_token, level_match, 1, "ben", 3)

    assert tie_breaker_throw(client, auth_token, level_match, 2, "ben", 1).status_code == 200
    assert tie_breaker_throw(client, auth_token, level_match, 1, "ana", 1).status_code == 409
    assert tie_breaker_throw(client, auth_token, level_match, 4, "ana", 1).status_code == 409
    assert [len(a["throws"]) for a in get_match(client, auth_token, level_match)["tie_breaker"]] == [2, 1]


def test_no_attempt_after_the_tie_breaker_is_decided(client, auth_token, level_match):
    tie_breaker_throw(client, auth_token, level_match, 1, "ana", 5)
    tie_breaker_throw(client, auth_token, level_match, 1, "ben", 3)

    response = tie_breaker_throw(client, auth_token, level_match, 2, "ana", 5)

    assert response.status_code == 409
    assert "decided" in response.json()["detail"]


def test_a_clutch_is_refused_in_a_bull_phase_attempt(client, auth_token, level_match):
    response = tie_breaker_throw(client, auth_token, level_match, 1, "ana", 7, clutch=True)

    assert response.status_code == 422
    assert "bull" in response.json()["detail"]


def both_throw(client, token, match, attempt, points, clutch=False):
    for player in ("ana", "ben"):
        assert tie_breaker_throw(client, token, match, attempt, player, points, clutch).status_code == 200


def test_both_hitting_the_bull_unlocks_clutch(client, auth_token, level_match):
    both_throw(client, auth_token, level_match, 1, 5)

    assert tie_breaker_throw(client, auth_token, level_match, 2, "ana", 7, clutch=True).status_code == 200
    assert [a["phase"] for a in get_match(client, auth_token, level_match)["tie_breaker"]] == ["bull", "clutch"]


def test_a_level_attempt_off_the_bull_stays_at_the_bull(client, auth_token, level_match):
    both_throw(client, auth_token, level_match, 1, 3)

    assert tie_breaker_throw(client, auth_token, level_match, 2, "ana", 7, clutch=True).status_code == 422


def test_three_missed_clutch_attempts_go_back_to_bulls(client, auth_token, level_match):
    both_throw(client, auth_token, level_match, 1, 5)
    for attempt in (2, 3, 4):
        both_throw(client, auth_token, level_match, attempt, 0, clutch=True)

    assert tie_breaker_throw(client, auth_token, level_match, 5, "ana", 7, clutch=True).status_code == 422
    both_throw(client, auth_token, level_match, 5, 5)
    assert tie_breaker_throw(client, auth_token, level_match, 6, "ana", 7, clutch=True).status_code == 200
    phases = [a["phase"] for a in get_match(client, auth_token, level_match)["tie_breaker"]]
    assert phases == ["bull", "clutch", "clutch", "clutch", "bull", "clutch"]


def test_a_landed_clutch_attempt_resets_the_miss_count(client, auth_token, level_match):
    both_throw(client, auth_token, level_match, 1, 5)
    both_throw(client, auth_token, level_match, 2, 0, clutch=True)
    both_throw(client, auth_token, level_match, 3, 0, clutch=True)
    both_throw(client, auth_token, level_match, 4, 7, clutch=True)
    both_throw(client, auth_token, level_match, 5, 0, clutch=True)

    assert tie_breaker_throw(client, auth_token, level_match, 6, "ana", 7, clutch=True).status_code == 200


def test_only_the_matchs_players_throw_in_its_tie_breaker(client, auth_token, level_match):
    body = {"player_id": "someone-else", "match_id": level_match["match_id"], "tie_breaker_attempt": 1, "points": 5}
    assert client.post("/throw/submit", json=body, headers=headers(auth_token)).status_code == 422


def test_a_throw_names_a_round_or_a_tie_breaker_attempt(client, auth_token, level_match):
    body = {"player_id": level_match["ana"], "match_id": level_match["match_id"], "points": 5}
    assert client.post("/throw/submit", json=body, headers=headers(auth_token)).status_code == 422


def test_the_tie_breaker_decides_a_finished_match(client, auth_token, level_match):
    both_throw(client, auth_token, level_match, 1, 5)
    tie_breaker_throw(client, auth_token, level_match, 2, "ana", 0, clutch=True)
    tie_breaker_throw(client, auth_token, level_match, 2, "ben", 7, clutch=True)

    response = client.post(f"/match/{level_match['match_id']}/finish", headers=headers(auth_token))

    assert response.status_code == 200
    assert response.json()["winner_id"] == level_match["ben"]


# --- Standings -------------------------------------------------------------------

@pytest.mark.parametrize("pairing_style", ["swiss", "round_robin"])
def test_a_tie_breaker_clutch_is_not_a_round_in_the_standings(client, auth_token, pairing_style):
    # The audit's probe: Ana's best Round is 3; her Tie Breaker Clutch 7 must not replace it
    event = client.post("/event", json={"event_name": "Probe", "players": ["Ana", "Ben"]},
                        headers=headers(auth_token)).json()
    event_id = event["event_id"]
    ana, ben = (p["player_id"] for p in event["roster"])
    config = {"swiss_matches_per_player": 1, "swiss_rounds_per_match": 2, "pairing_style": pairing_style}
    assert client.put(f"/event/{event_id}/swiss-config", json=config, headers=headers(auth_token)).status_code == 200
    (match,) = generate(client, auth_token, event_id)

    play(client, auth_token, match, ana, [(3, 0), (0, 3)], tie_breaker=[(5, 5), (7, 0)])

    standings = client.post(f"/event/{event_id}/swiss/scores", headers=headers(auth_token)).json()
    rows = {s["player"]: s for s in standings}
    assert (rows[ana]["match_wins"], rows[ben]["match_wins"]) == (1, 0)
    for player in (ana, ben):
        assert (rows[player]["rounds_won"], rows[player]["highest_round"], rows[player]["points"]) == (1, 3, 3)


def test_no_round_past_the_matchs_last_round(client, auth_token, level_match):
    # The Tie Breaker is thrown in attempts: a Match never grows an extra Round for it
    body = {"match_id": level_match["match_id"], "player_1_id": level_match["ana"],
            "player_2_id": level_match["ben"], "sequence": 2}
    response = client.post("/round", json=body, headers=headers(auth_token))

    assert response.status_code == 422
    assert "Tie Breaker" in response.json()["detail"]


# --- Retried submits (client-minted throw_id) ---------------------------------

def test_a_retried_last_axe_is_not_refused_as_a_sixth(client, auth_token, fresh_round):
    match, round_id = fresh_round
    for _ in range(4):
        throw_into_round(client, auth_token, match, round_id, "ana", 1)
    body = {"throw_id": "ana-last", "player_id": match["ana"], "round_id": round_id, "match_id": match["match_id"],
            "points": 7, "clutch_called": True}

    for _ in range(2):
        response = client.post("/throw/submit", json=body, headers=headers(auth_token))
        assert response.status_code == 200
        assert response.json()["throw_id"] == "ana-last"


def test_a_retried_tie_breaker_throw_is_stored_once(client, auth_token, level_match):
    body = {"throw_id": "ana-tb-1", "player_id": level_match["ana"], "match_id": level_match["match_id"],
            "tie_breaker_attempt": 1, "points": 5}

    for _ in range(2):
        response = client.post("/throw/submit", json=body, headers=headers(auth_token))
        assert response.status_code == 200
        assert response.json()["throw_id"] == "ana-tb-1"

    [attempt] = get_match(client, auth_token, level_match)["tie_breaker"]
    assert [t["throw_id"] for t in attempt["throws"]] == ["ana-tb-1"]


# --- When there is a Tie Breaker -----------------------------------------------

def one_round_match(client, token, *, tiebreakers=True, match_type="swiss"):
    """A one-Round Match between Ana and Ben in an Event with the given Tie breaker setting."""
    event = client.post("/event", json={"event_name": "Due Night", "players": ["Ana", "Ben"],
                                        "tiebreakers": tiebreakers}, headers=headers(token)).json()
    ana, ben = (p["player_id"] for p in event["roster"])
    match = client.post("/match", json={"event_id": event["event_id"], "player_1_id": ana, "player_2_id": ben,
                                        "sequence": 1, "rounds_per_match": 1, "match_type": match_type},
                        headers=headers(token)).json()
    return {**match, "ana": ana, "ben": ben}


def test_no_tie_breaker_throw_before_the_last_round_is_thrown(client, auth_token, fresh_round):
    match, round_id = fresh_round
    throw_into_round(client, auth_token, match, round_id, "ana", 5)

    response = tie_breaker_throw(client, auth_token, match, 1, "ana", 5)

    assert response.status_code == 409
    assert "Round 1" in response.json()["detail"]


def test_no_tie_breaker_throw_when_a_player_took_more_rounds(client, auth_token):
    match = one_round_match(client, auth_token)
    throw_round(client, auth_token, match, 1, [5, 0, 0, 0, 0], [3, 0, 0, 0, 0])

    response = tie_breaker_throw(client, auth_token, match, 1, "ana", 5)

    assert response.status_code == 409
    assert "level" in response.json()["detail"]


def test_no_tie_breaker_throw_with_the_tie_breaker_setting_off(client, auth_token):
    match = one_round_match(client, auth_token, tiebreakers=False)
    throw_round(client, auth_token, match, 1, [5, 0, 0, 0, 0], [5, 0, 0, 0, 0])

    response = tie_breaker_throw(client, auth_token, match, 1, "ana", 5)

    assert response.status_code == 409
    assert "Tie breaker" in response.json()["detail"]


def test_a_level_bracket_match_has_a_tie_breaker_with_the_setting_off(client, auth_token):
    match = one_round_match(client, auth_token, tiebreakers=False, match_type="bracket")
    throw_round(client, auth_token, match, 1, [5, 0, 0, 0, 0], [5, 0, 0, 0, 0])

    assert tie_breaker_throw(client, auth_token, match, 1, "ana", 5).status_code == 200
