"""Editing a thrower during an event: rename, leave early, remove."""
import uuid

from app.models.event import Event
from app.services import roster_edits

GHOST = "__ghost__"


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _event(client, token, players=("Alice", "Bob", "Carol", "Dan")):
    body = {"event_name": "Night", "players": list(players)}
    return client.post("/event", json=body, headers=_headers(token)).json()


def _ids(event):
    return {p["name"]: p["player_id"] for p in event["roster"]}


def _matches(client, auth_token, event_id):
    return client.get(f"/match/event/{event_id}", headers={"Authorization": f"Bearer {auth_token}"}).json()


def _generate(client, token, event_id):
    return client.post(f"/event/{event_id}/swiss/generate", headers=_headers(token)).json()


def _play(client, token, match, winner):
    """One round in which ``winner`` outscores the opponent."""
    headers = _headers(token)
    pair = {k: match[k] for k in ("match_id", "player_1_id", "player_2_id")}
    round_id = client.post("/round", json={**pair, "sequence": 1}, headers=headers).json()["round_id"]
    for player in (match["player_1_id"], match["player_2_id"]):
        throw = {"player_id": player, "round_id": round_id, "match_id": match["match_id"],
                 "event_id": match["event_id"], "points": 5 if player == winner else 1}
        assert client.post("/throw/submit", json=throw, headers=headers).status_code == 200
    assert client.post(f"/match/{match['match_id']}/finish", headers=headers).status_code == 200


def _scores(client, token, event_id):
    response = client.post(f"/event/{event_id}/swiss/scores", headers=_headers(token))
    return {s["player"]: s for s in response.json()}


def test_every_player_gets_a_uuid(client, auth_token):
    event = _event(client, auth_token)
    ids = _ids(event)
    assert len(set(ids.values())) == 4
    assert all(uuid.UUID(i) for i in ids.values())


def test_rename_keeps_id_matches_and_scores(client, auth_token):
    event = _event(client, auth_token, ("Alice", "Bob"))
    event_id, alice = event["event_id"], _ids(event)["Alice"]
    (match,) = _generate(client, auth_token, event_id)
    _play(client, auth_token, match, alice)

    response = client.patch(
        f"/event/{event_id}/player/{alice}", json={"player_name": "Alicia"}, headers=_headers(auth_token)
    )

    assert response.status_code == 200
    assert _ids(response.json())["Alicia"] == alice
    assert response.json()["players"] == ["Alicia", "Bob"]
    assert _scores(client, auth_token, event_id)[alice]["points"] == 5


def test_rename_to_a_taken_name_conflicts(client, auth_token):
    event = _event(client, auth_token)
    response = client.patch(
        f"/event/{event['event_id']}/player/{_ids(event)['Alice']}",
        json={"player_name": "bob"}, headers=_headers(auth_token),
    )
    assert response.status_code == 409


def test_leaving_early_keeps_scores_and_gives_opponents_solo_matches(client, auth_token):
    event = _event(client, auth_token)
    event_id, ids = event["event_id"], _ids(event)
    alice = ids["Alice"]
    matches = _generate(client, auth_token, event_id)
    played = next(m for m in matches if alice in (m["player_1_id"], m["player_2_id"]))
    _play(client, auth_token, played, alice)

    response = client.post(f"/event/{event_id}/player/{alice}/leave", headers=_headers(auth_token))

    assert response.status_code == 200
    assert "Alice" not in response.json()["players"]
    after = _matches(client, auth_token, event_id)
    assert [m["match_id"] for m in after if alice in (m["player_1_id"], m["player_2_id"])] == [played["match_id"]]
    # Everyone left still has three matches in the round robin
    for name in ("Bob", "Carol", "Dan"):
        assert sum(ids[name] in (m["player_1_id"], m["player_2_id"]) for m in after) == 3
    assert sum(m["player_2_id"] == GHOST for m in after) == 2
    assert _scores(client, auth_token, event_id)[alice]["points"] == 5


def test_removing_drops_them_from_standings_but_keeps_opponent_scores(client, auth_token):
    event = _event(client, auth_token, ("Alice", "Bob", "Carol"))
    event_id, ids = event["event_id"], _ids(event)
    alice, bob = ids["Alice"], ids["Bob"]
    matches = _generate(client, auth_token, event_id)
    played = next(m for m in matches if {m["player_1_id"], m["player_2_id"]} == {alice, bob})
    _play(client, auth_token, played, bob)
    _scores(client, auth_token, event_id)

    response = client.delete(f"/event/{event_id}/player/{alice}", headers=_headers(auth_token))

    assert response.status_code == 200
    assert [s["player"] for s in response.json()["swiss_standings"]].count(alice) == 0
    standings = _scores(client, auth_token, event_id)
    assert alice not in standings
    assert standings[bob]["points"] == 5


def test_leaving_mid_bracket_walks_the_opponent_through(client, auth_token):
    event = _event(client, auth_token)
    event_id = event["event_id"]
    for match in _generate(client, auth_token, event_id):
        _play(client, auth_token, match, match["player_1_id"])
    _scores(client, auth_token, event_id)
    bracket = client.post(
        f"/event/{event_id}/bracket/generate", json={}, headers=_headers(auth_token)
    ).json()
    first, second, final = sorted(bracket, key=lambda m: (m["bracket_round"], m["bracket_slot"]))

    # Leaves while the final is still waiting on their opponent
    leaver, other = second["player_1_id"], second["player_2_id"]
    _play(client, auth_token, first, first["player_1_id"])
    client.post(f"/event/{event_id}/player/{leaver}/leave", headers=_headers(auth_token))

    after = {m["match_id"]: m for m in _matches(client, auth_token, event_id)}
    assert after[second["match_id"]]["is_finished"]
    assert after[second["match_id"]]["winner_id"] == other
    assert after[final["match_id"]]["player_2_id"] == other


def test_a_returning_player_keeps_their_id(client, auth_token):
    event = _event(client, auth_token)
    event_id, alice = event["event_id"], _ids(event)["Alice"]
    client.post(f"/event/{event_id}/player/{alice}/leave", headers=_headers(auth_token))
    response = client.post(f"/event/{event_id}/player", json={"player_name": "alice"}, headers=_headers(auth_token))
    assert _ids(response.json())["Alice"] == alice
    assert "Alice" in response.json()["players"]


def test_import_does_not_bring_back_renamed_or_removed_names():
    roster = roster_edits.new_roster(["Alice", "Bob"])
    roster_edits.rename(roster, roster[0].player_id, "Alicia")
    roster_edits.depart(roster, [], roster[1].player_id, "removed")
    roster_edits.merge_imported(roster, ["Alice", "Bob", "Carol"])
    assert roster_edits.active_names(roster) == ["Alicia", "Carol"]


def test_events_stored_without_a_roster_use_names_as_ids():
    event = Event(event_id="e", players=["Alice", "Bob"], late_players=["Bob"], timestamp="2026-01-01T00:00:00Z")
    assert event.player_ids() == ["Alice", "Bob"]
