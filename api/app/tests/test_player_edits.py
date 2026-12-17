"""Editing a thrower during an event: rename, leave early, remove."""
import uuid

import pytest

from app.models.event import Event
from app.repositories.event_repository import EventRepository
from app.services import cascade, roster, roster_edits
from app.services.tournament import GHOST_PLAYER_ID
from app.tests.helpers import generate, headers, win

GHOST = GHOST_PLAYER_ID


def _event(client, token, players=("Alice", "Bob", "Carol", "Dan")):
    body = {"event_name": "Night", "players": list(players)}
    return client.post("/event", json=body, headers=headers(token)).json()


def _ids(event):
    return {p["name"]: p["player_id"] for p in event["roster"]}


def _matches(client, auth_token, event_id):
    return client.get(f"/match/event/{event_id}", headers={"Authorization": f"Bearer {auth_token}"}).json()


def _scores(client, token, event_id):
    response = client.post(f"/event/{event_id}/swiss/scores", headers=headers(token))
    return {s["player"]: s for s in response.json()}


def test_every_player_gets_a_uuid(client, auth_token):
    event = _event(client, auth_token)
    ids = _ids(event)
    assert len(set(ids.values())) == 4
    assert all(uuid.UUID(i) for i in ids.values())


def test_rename_keeps_id_matches_and_scores(client, auth_token):
    event = _event(client, auth_token, ("Alice", "Bob"))
    event_id, alice = event["event_id"], _ids(event)["Alice"]
    (match,) = generate(client, auth_token, event_id)
    win(client, auth_token, match, alice)

    response = client.patch(
        f"/event/{event_id}/player/{alice}", json={"player_name": "Alicia"}, headers=headers(auth_token)
    )

    assert response.status_code == 200
    assert _ids(response.json())["Alicia"] == alice
    assert response.json()["players"] == ["Alicia", "Bob"]
    assert _scores(client, auth_token, event_id)[alice]["points"] == 5


def test_rename_to_a_taken_name_conflicts(client, auth_token):
    event = _event(client, auth_token)
    response = client.patch(
        f"/event/{event['event_id']}/player/{_ids(event)['Alice']}",
        json={"player_name": "bob"}, headers=headers(auth_token),
    )
    assert response.status_code == 409


def test_leaving_early_keeps_scores_and_gives_opponents_solo_matches(client, auth_token):
    event = _event(client, auth_token)
    event_id, ids = event["event_id"], _ids(event)
    alice = ids["Alice"]
    matches = generate(client, auth_token, event_id)
    played = next(m for m in matches if alice in (m["player_1_id"], m["player_2_id"]))
    win(client, auth_token, played, alice)

    response = client.post(f"/event/{event_id}/player/{alice}/leave", headers=headers(auth_token))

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
    matches = generate(client, auth_token, event_id)
    played = next(m for m in matches if {m["player_1_id"], m["player_2_id"]} == {alice, bob})
    win(client, auth_token, played, bob)
    _scores(client, auth_token, event_id)

    response = client.delete(f"/event/{event_id}/player/{alice}", headers=headers(auth_token))

    assert response.status_code == 200
    assert [s["player"] for s in response.json()["swiss_standings"]].count(alice) == 0
    standings = _scores(client, auth_token, event_id)
    assert alice not in standings
    assert standings[bob]["points"] == 5


def test_leaving_mid_bracket_walks_the_opponent_through(client, auth_token):
    event = _event(client, auth_token)
    event_id = event["event_id"]
    for match in generate(client, auth_token, event_id):
        win(client, auth_token, match, match["player_1_id"])
    _scores(client, auth_token, event_id)
    bracket = client.post(
        f"/event/{event_id}/bracket/generate", json={}, headers=headers(auth_token)
    ).json()
    first, second, final = sorted(bracket, key=lambda m: (m["bracket_round"], m["bracket_slot"]))

    # Leaves while the final is still waiting on their opponent
    leaver, other = second["player_1_id"], second["player_2_id"]
    win(client, auth_token, first, first["player_1_id"])
    client.post(f"/event/{event_id}/player/{leaver}/leave", headers=headers(auth_token))

    after = {m["match_id"]: m for m in _matches(client, auth_token, event_id)}
    assert after[second["match_id"]]["is_finished"]
    assert after[second["match_id"]]["winner_id"] == other
    assert after[final["match_id"]]["player_2_id"] == other


def test_a_returning_player_keeps_their_id(client, auth_token):
    event = _event(client, auth_token)
    event_id, alice = event["event_id"], _ids(event)["Alice"]
    client.post(f"/event/{event_id}/player/{alice}/leave", headers=headers(auth_token))
    response = client.post(f"/event/{event_id}/player", json={"player_name": "alice"}, headers=headers(auth_token))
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


def test_swiss_replacement_ghost_match_keeps_swiss_round_and_blocks_next_round(client, auth_token):
    event = client.post(
        "/event",
        json={"event_name": "Cup", "event_type": "tournament", "players": ["Alice", "Bob", "Carol", "Dan"]},
        headers=headers(auth_token),
    ).json()
    event_id = event["event_id"]
    first, second = generate(client, auth_token, event_id)
    win(client, auth_token, first, first["player_1_id"])

    departing, staying = second["player_1_id"], second["player_2_id"]
    response = client.post(f"/event/{event_id}/player/{departing}/leave", headers=headers(auth_token))
    assert response.status_code == 200

    after = _matches(client, auth_token, event_id)
    replacement = next(m for m in after if m["player_2_id"] == GHOST)
    assert replacement["player_1_id"] == staying
    assert replacement["swiss_round"] == 1

    # Unfinished replacement Ghost Match still guards pairing Swiss Round 2
    blocked = client.post(f"/event/{event_id}/swiss/next-round", headers=headers(auth_token))
    assert blocked.status_code == 409

    win(client, auth_token, replacement, staying)
    paired = client.post(f"/event/{event_id}/swiss/next-round", headers=headers(auth_token))
    assert paired.status_code == 200


def test_remove_player_recovers_on_retry_after_partial_failure_and_concurrent_departure(
    client, auth_token, mongo_client, monkeypatch
):
    event = _event(client, auth_token, ("Alice", "Bob", "Carol", "Dan"))
    event_id, ids = event["event_id"], _ids(event)
    alice, bob = ids["Alice"], ids["Bob"]
    generate(client, auth_token, event_id)
    _scores(client, auth_token, event_id)

    real_delete = cascade.delete_match
    failed_once = {"done": False}

    async def flaky_delete(mc, match_id):
        if not failed_once["done"]:
            failed_once["done"] = True
            raise RuntimeError("transient failure after roster commit")
        return await real_delete(mc, match_id)

    monkeypatch.setattr(cascade, "delete_match", flaky_delete)

    with pytest.raises(RuntimeError, match="transient failure"):
        client.delete(f"/event/{event_id}/player/{alice}", headers=headers(auth_token))

    # Roster already committed Alice as removed, while her Matches were still left behind
    mid_state = _matches(client, auth_token, event_id)
    assert any(alice in (m["player_1_id"], m["player_2_id"]) for m in mid_state)

    # Simulate Bob departing mid-sweep during Alice's retry so the re-read pass cleans up Bob's Ghost Match
    real_sweep = roster._sweep_departed_matches
    injected = {"done": False}

    async def sweep_with_concurrent_departure(mc, current_event):
        await real_sweep(mc, current_event)
        if not injected["done"]:
            injected["done"] = True
            await EventRepository(mc).update_roster(
                event_id, lambda r, late: roster_edits.depart(r, late, bob, "left")
            )

    monkeypatch.setattr(roster, "_sweep_departed_matches", sweep_with_concurrent_departure)

    retry_remove = client.delete(f"/event/{event_id}/player/{alice}", headers=headers(auth_token))
    assert retry_remove.status_code == 200
    assert [s["player"] for s in retry_remove.json()["swiss_standings"]].count(alice) == 0

    remaining = _matches(client, auth_token, event_id)
    for match in remaining:
        assert alice not in (match["player_1_id"], match["player_2_id"])
        assert bob not in (match["player_1_id"], match["player_2_id"])

