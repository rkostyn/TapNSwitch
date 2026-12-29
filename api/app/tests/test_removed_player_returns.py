"""Adding the name of a Removed Player: Staff are asked whether to bring them
back, with their scores, or add someone new."""
from app.tests.helpers import generate, headers, win


def _event(client, token, players=("Ann", "Ben", "Cat")):
    event = client.post("/event", json={"event_name": "Back", "players": list(players)}, headers=headers(token)).json()
    return event["event_id"], {p["name"]: p["player_id"] for p in event["roster"]}


def _add(client, token, event_id, name, **extra):
    return client.post(f"/event/{event_id}/player", json={"player_name": name, **extra}, headers=headers(token))


def _remove(client, token, event_id, player_id):
    assert client.delete(f"/event/{event_id}/player/{player_id}", headers=headers(token)).status_code == 200


def _return(client, token, event_id, player_id):
    return client.post(f"/event/{event_id}/player/{player_id}/return", headers=headers(token))


def _scores(client, token, event_id):
    response = client.post(f"/event/{event_id}/swiss/scores", params={"force": True}, headers=headers(token))
    return {s["player"]: s for s in response.json()}


def _played(client, token):
    """Round Robin in which Ann beat both others: (event_id, ids)."""
    event_id, ids = _event(client, token)
    for match in generate(client, token, event_id):
        pair = {match["player_1_id"], match["player_2_id"]}
        win(client, token, match, ids["Ann"] if ids["Ann"] in pair else ids["Ben"])
    return event_id, ids


def test_adding_a_removed_name_asks_and_changes_nothing(client, auth_token):
    event_id, ids = _played(client, auth_token)
    _remove(client, auth_token, event_id, ids["Ann"])

    response = _add(client, auth_token, event_id, "ann")

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert "removed" in detail["message"]
    assert detail["can_add_new"] is True
    assert detail["removed"] == [
        {"player_id": ids["Ann"], "name": "Ann", "matches_played": 2, "match_wins": 2.0, "points": 10},
    ]
    assert client.get(f"/event/{event_id}", headers=headers(auth_token)).json()["players"] == ["Ben", "Cat"]


def test_bringing_a_removed_player_back_restores_their_id_and_scores(client, auth_token):
    event_id, ids = _played(client, auth_token)
    before = _scores(client, auth_token, event_id)
    _remove(client, auth_token, event_id, ids["Ann"])

    response = _return(client, auth_token, event_id, ids["Ann"])

    assert response.status_code == 200
    assert response.json()["players"] == ["Ann", "Ben", "Cat"]
    assert {s["player"]: s for s in response.json()["swiss_standings"]} == before
    assert _scores(client, auth_token, event_id) == before


def test_a_new_player_can_take_a_removed_name(client, auth_token):
    event_id, ids = _played(client, auth_token)
    _remove(client, auth_token, event_id, ids["Ann"])

    event = _add(client, auth_token, event_id, "Ann", as_new=True).json()

    (new,) = [p for p in event["roster"] if p["name"] == "Ann" and p["status"] == "active"]
    assert new["player_id"] != ids["Ann"]
    assert _scores(client, auth_token, event_id)[new["player_id"]]["points"] == 0
    # The name is taken now, so the old Ann can't come back under it
    assert _return(client, auth_token, event_id, ids["Ann"]).status_code == 409


def test_every_removed_player_of_the_name_is_listed_and_any_can_come_back(client, auth_token):
    event_id, ids = _played(client, auth_token)
    _remove(client, auth_token, event_id, ids["Ann"])
    event = _add(client, auth_token, event_id, "Ann", as_new=True).json()
    second = event["roster"][-1]["player_id"]
    _remove(client, auth_token, event_id, second)

    removed = _add(client, auth_token, event_id, "Ann").json()["detail"]["removed"]

    assert {p["player_id"]: p["points"] for p in removed} == {ids["Ann"]: 10, second: 0}
    event = _return(client, auth_token, event_id, second).json()
    assert {p["player_id"]: p["status"] for p in event["roster"]}[second] == "active"
    assert {p["player_id"]: p["status"] for p in event["roster"]}[ids["Ann"]] == "removed"


def test_a_player_who_left_early_returns_the_same_way(client, auth_token):
    event_id, ids = _event(client, auth_token)
    client.post(f"/event/{event_id}/player/{ids['Ben']}/leave", headers=headers(auth_token))
    assert _return(client, auth_token, event_id, ids["Ben"]).json()["players"] == ["Ann", "Ben", "Cat"]
    assert _return(client, auth_token, event_id, "nobody").status_code == 404
