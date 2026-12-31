"""Editing a thrower during an event: rename, leave early, remove."""
import uuid

import pytest

from app.db.mongo import DB_NAME
from app.models.event import Event
from app.repositories.event_repository import EventRepository
from app.repositories.match_repository import MatchRepository
from app.services import roster_edits
from app.services.match_results import resolve_walkovers
from app.services.tournament import GHOST_PLAYER_ID
from app.tests.conftest import _fake_mongo
from app.tests.fakes import FakeCollection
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
    response = client.post(f"/event/{event_id}/swiss/scores", params={"force": True}, headers=headers(token))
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


def test_leaving_early_keeps_scores_and_gives_opponents_ghost_matches(client, auth_token):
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


def test_a_removed_opponent_still_counts_in_the_last_tiebreaks(client, auth_token):
    event = _event(client, auth_token, ("Alice", "Bob", "Carol"))
    event_id, ids = event["event_id"], _ids(event)
    alice, bob, carol = ids["Alice"], ids["Bob"], ids["Carol"]
    for match in generate(client, auth_token, event_id):
        # Alice beats both others, taking one Round of each; Bob beats Carol
        pair = {match["player_1_id"], match["player_2_id"]}
        win(client, auth_token, match, alice if alice in pair else bob)
    before = _scores(client, auth_token, event_id)

    assert client.delete(f"/event/{event_id}/player/{alice}", headers=headers(auth_token)).status_code == 200

    after = _scores(client, auth_token, event_id)
    assert set(after) == {bob, carol}
    for player in (bob, carol):
        for tiebreak in ("strength_of_schedule", "opponents_rounds_won"):
            assert after[player][tiebreak] == before[player][tiebreak] > 0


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


@pytest.fixture
def left_bracket(client, auth_token):
    """A Bracket of four whose second semifinal has lost a Player who left, with
    the walkover not run: (event_id, leaver, other, semifinal, final)."""
    event = _event(client, auth_token)
    event_id = event["event_id"]
    for match in generate(client, auth_token, event_id):
        win(client, auth_token, match, match["player_1_id"])
    _scores(client, auth_token, event_id)
    bracket = client.post(f"/event/{event_id}/bracket/generate", json={}, headers=headers(auth_token)).json()
    _, semifinal, final = sorted(bracket, key=lambda m: (m["bracket_round"], m["bracket_slot"]))
    leaver, other = semifinal["player_1_id"], semifinal["player_2_id"]
    stored = next(d for d in _fake_mongo._get_or_create(DB_NAME, "events")._docs if d["event_id"] == event_id)
    next(p for p in stored["roster"] if p["player_id"] == leaver)["status"] = "left"
    return event_id, leaver, other, semifinal["match_id"], final["match_id"]


async def _resolve(event_id):
    await resolve_walkovers(_fake_mongo, await EventRepository(_fake_mongo).get_event(event_id))


async def test_a_walkover_is_finished_with_its_winner_in_one_write(client, auth_token, left_bracket, monkeypatch):
    event_id, _, other, semifinal, final = left_bracket
    states = []

    # The Match as a crash after each write would leave it
    async def recorded(self, *args, **kwargs):
        result = await update(self, *args, **kwargs)
        states.extend((d["is_finished"], d["winner_id"]) for d in self._docs if d.get("match_id") == semifinal)
        return result

    update = FakeCollection.find_one_and_update
    monkeypatch.setattr(FakeCollection, "find_one_and_update", recorded)
    await _resolve(event_id)

    assert states and set(states) == {(True, other)}


async def test_a_walkover_cut_short_before_its_winner_moved_on_is_completed(client, auth_token, left_bracket, monkeypatch):
    event_id, _, other, semifinal, final = left_bracket

    async def crash(*args, **kwargs):
        raise RuntimeError("the API stopped here")

    with monkeypatch.context() as stopped:
        stopped.setattr(MatchRepository, "set_bracket_player", crash)
        with pytest.raises(RuntimeError):
            await _resolve(event_id)
    after = {m["match_id"]: m for m in _matches(client, auth_token, event_id)}
    assert (after[semifinal]["winner_id"], after[final]["player_2_id"]) == (other, None)

    await _resolve(event_id)

    after = {m["match_id"]: m for m in _matches(client, auth_token, event_id)}
    assert after[final]["player_2_id"] == other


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
