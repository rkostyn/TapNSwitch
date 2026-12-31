"""Editing a thrower during an event: rename, leave early, remove."""
import asyncio
import uuid

import httpx
import pytest

from app.db.mongo import DB_NAME
from app.models.event import Event
from app.repositories.event_repository import EventRepository
from app.repositories.match_repository import MatchRepository
from app.services import cascade, roster_edits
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
        for tiebreak in ("strength", "opponents_rounds_won"):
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


def test_swiss_replacement_ghost_match_keeps_swiss_round_and_blocks_next_round(client, auth_token):
    event = _event(client, auth_token, ("Alice", "Bob", "Carol", "Dan"))
    event_id = event["event_id"]
    configured = client.put(
        f"/event/{event_id}/swiss-config",
        json={"pairing_style": "swiss", "swiss_matches_per_player": 2, "swiss_rounds_per_match": 2},
        headers=headers(auth_token),
    )
    assert configured.status_code == 200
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


def test_remove_player_retry_recovers_after_crash_before_insert_or_before_delete(
    client, auth_token, monkeypatch
):
    event = _event(client, auth_token, ("Alice", "Bob", "Carol", "Dan"))
    event_id, ids = event["event_id"], _ids(event)
    alice, bob, carol, dan = ids["Alice"], ids["Bob"], ids["Carol"], ids["Dan"]
    generate(client, auth_token, event_id)
    _scores(client, auth_token, event_id)

    # Crash #1: fails before replacement Ghost Match is inserted (after roster commit)
    with monkeypatch.context() as crash_insert:
        async def fail_insert(*_args, **_kwargs):
            raise RuntimeError("crash before insert")

        crash_insert.setattr(MatchRepository, "ensure_match", fail_insert)
        with pytest.raises(RuntimeError, match="crash before insert"):
            client.delete(f"/event/{event_id}/player/{alice}", headers=headers(auth_token))

    # Crash #2: retry inserts replacement Ghost Match, then fails before old Match is deleted
    with monkeypatch.context() as crash_delete:
        async def fail_delete(*_args, **_kwargs):
            raise RuntimeError("crash after insert before delete")

        crash_delete.setattr(cascade, "delete_match", fail_delete)
        with pytest.raises(RuntimeError, match="crash after insert before delete"):
            client.delete(f"/event/{event_id}/player/{alice}", headers=headers(auth_token))

    # Final retry completes cleanly without losing or duplicating any opponent's Ghost Match
    recovered = client.delete(f"/event/{event_id}/player/{alice}", headers=headers(auth_token))
    assert recovered.status_code == 200
    assert [s["player"] for s in recovered.json()["swiss_standings"]].count(alice) == 0

    remaining = _matches(client, auth_token, event_id)
    assert len(remaining) == 6
    for match in remaining:
        assert alice not in (match["player_1_id"], match["player_2_id"])
    for survivor in (bob, carol, dan):
        owned = [m for m in remaining if survivor in (m["player_1_id"], m["player_2_id"])]
        assert len(owned) == 3
        assert sum(1 for m in owned if GHOST in (m["player_1_id"], m["player_2_id"])) == 1


async def test_overlapping_concurrent_departures_create_no_duplicate_ghost_matches(
    client, auth_token, monkeypatch
):
    event = _event(client, auth_token, ("Alice", "Bob", "Carol", "Dan"))
    event_id, ids = event["event_id"], _ids(event)
    alice, bob, carol, dan = ids["Alice"], ids["Bob"], ids["Carol"], ids["Dan"]
    generate(client, auth_token, event_id)

    # Yield inside every async FakeCollection method and inside cascade._delete_match_children
    # so the two concurrent departures genuinely interleave mid-sweep.
    for method_name in ("find_one", "find_one_and_update", "update_one", "delete_one", "delete_many"):
        original = getattr(FakeCollection, method_name)

        def make_yielding(fn):
            async def wrapped(self, *args, **kwargs):
                await asyncio.sleep(0)
                result = await fn(self, *args, **kwargs)
                await asyncio.sleep(0)
                return result

            return wrapped

        monkeypatch.setattr(FakeCollection, method_name, make_yielding(original))

    real_children = cascade._delete_match_children

    async def yielding_children(mc, match_ids):
        await asyncio.sleep(0)
        await real_children(mc, match_ids)
        await asyncio.sleep(0)

    monkeypatch.setattr(cascade, "_delete_match_children", yielding_children)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=client.app), base_url="http://testserver"
    ) as async_http:
        left_a, left_c = await asyncio.gather(
            async_http.post(f"/event/{event_id}/player/{alice}/leave", headers=headers(auth_token)),
            async_http.post(f"/event/{event_id}/player/{carol}/leave", headers=headers(auth_token)),
        )
    assert (left_a.status_code, left_c.status_code) == (200, 200)

    remaining = _matches(client, auth_token, event_id)
    assert len(remaining) == 5
    assert len({m["match_id"] for m in remaining}) == 5
    for departed in (alice, carol):
        assert all(departed not in (m["player_1_id"], m["player_2_id"]) for m in remaining)
    for survivor in (bob, dan):
        owned = [m for m in remaining if survivor in (m["player_1_id"], m["player_2_id"])]
        assert len(owned) == 3
        assert sum(1 for m in owned if GHOST in (m["player_1_id"], m["player_2_id"])) == 2


async def test_departure_preserves_throw_accepted_after_initial_snapshot_and_blocks_scoring_during_crash(
    client, auth_token, monkeypatch
):
    event = _event(client, auth_token, ("Alice", "Bob", "Carol", "Dan"))
    event_id, ids = event["event_id"], _ids(event)
    alice, bob = ids["Alice"], ids["Bob"]
    matches = generate(client, auth_token, event_id)
    ab_match = next(m for m in matches if {m["player_1_id"], m["player_2_id"]} == {alice, bob})

    # Part 1: A Throw accepted right before start_delete aborts replacement and keeps the Match playable
    real_start_delete = MatchRepository.start_delete
    injected_throw = {"done": False}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=client.app), base_url="http://testserver"
    ) as async_http:
        async def start_delete_after_late_throw(self, match_id):
            if match_id == ab_match["match_id"] and not injected_throw["done"]:
                injected_throw["done"] = True
                round_resp = await async_http.post(
                    "/round",
                    json={
                        "match_id": match_id,
                        "player_1_id": ab_match["player_1_id"],
                        "player_2_id": ab_match["player_2_id"],
                        "sequence": 1,
                    },
                    headers=headers(auth_token),
                )
                assert round_resp.status_code == 200
                throw_resp = await async_http.post(
                    "/throw/submit",
                    json={
                        "match_id": match_id,
                        "round_id": round_resp.json()["round_id"],
                        "player_id": bob,
                        "points": 5,
                    },
                    headers=headers(auth_token),
                )
                assert throw_resp.status_code == 200
            return await real_start_delete(self, match_id)

        with monkeypatch.context() as late_throw_ctx:
            late_throw_ctx.setattr(MatchRepository, "start_delete", start_delete_after_late_throw)
            left_resp = await async_http.post(
                f"/event/{event_id}/player/{alice}/leave", headers=headers(auth_token)
            )
            assert left_resp.status_code == 200

    after_late_throw = {m["match_id"]: m for m in _matches(client, auth_token, event_id)}
    assert ab_match["match_id"] in after_late_throw
    stored_throws = client.get(
        "/throw/search",
        params={"match_id": ab_match["match_id"]},
        headers=headers(auth_token),
    ).json()
    assert len(stored_throws) == 1

    # Simulate a crash that left a partly thrown Match marked is_being_removed before cancel_delete ran:
    # retrying departure clears is_being_removed so the Match can continue being scored
    await MatchRepository(_fake_mongo).start_delete(ab_match["match_id"])
    retry_leave = client.post(f"/event/{event_id}/player/{alice}/leave", headers=headers(auth_token))
    assert retry_leave.status_code == 200
    follow_up_throw = client.post(
        "/throw/submit",
        json={
            "match_id": ab_match["match_id"],
            "round_id": stored_throws[0]["round_id"],
            "player_id": alice,
            "points": 3,
        },
        headers=headers(auth_token),
    )
    assert follow_up_throw.status_code == 200

    # Part 2: In a Swiss Tournament, if removal crashes between insert and delete and another Match's
    # Throw then locks Players, the original Match is already closed (423) and retry still finishes (200)
    tourney = client.post(
        "/event",
        json={"event_name": "Cup", "event_type": "tournament", "players": ["Ann", "Ben", "Cat", "Dov"]},
        headers=headers(auth_token),
    ).json()
    t_id, t_ids = tourney["event_id"], _ids(tourney)
    t_matches = generate(client, auth_token, t_id)
    ann = t_ids["Ann"]
    ann_match = next(m for m in t_matches if ann in (m["player_1_id"], m["player_2_id"]))
    other_match = next(m for m in t_matches if m["match_id"] != ann_match["match_id"])

    ann_round = client.post(
        "/round",
        json={
            "match_id": ann_match["match_id"],
            "player_1_id": ann_match["player_1_id"],
            "player_2_id": ann_match["player_2_id"],
            "sequence": 1,
        },
        headers=headers(auth_token),
    ).json()

    with monkeypatch.context() as crash_ctx:
        async def crash_delete(*_args, **_kwargs):
            raise RuntimeError("crash before final delete")

        crash_ctx.setattr(cascade, "delete_match", crash_delete)
        with pytest.raises(RuntimeError, match="crash before final delete"):
            client.delete(f"/event/{t_id}/player/{ann}", headers=headers(auth_token))

    # Original Match is already marked is_being_removed, so scoring it is refused (423)
    refused = client.post(
        "/throw/submit",
        json={
            "match_id": ann_match["match_id"],
            "round_id": ann_round["round_id"],
            "player_id": ann_match["player_1_id"],
            "points": 5,
        },
        headers=headers(auth_token),
    )
    assert refused.status_code == 423

    # Scoring the other Match locks the Tournament's Players, yet retrying Ann's already-committed removal succeeds
    win(client, auth_token, other_match, other_match["player_1_id"])
    retried = client.delete(f"/event/{t_id}/player/{ann}", headers=headers(auth_token))
    assert retried.status_code == 200
    final_matches = _matches(client, auth_token, t_id)
    assert len(final_matches) == 2
    assert all(ann not in (m["player_1_id"], m["player_2_id"]) for m in final_matches)


async def test_concurrent_removals_drop_both_players_from_stored_standings(client, auth_token, monkeypatch):
    event = _event(client, auth_token, ("Alice", "Bob", "Carol", "Dan"))
    event_id, ids = event["event_id"], _ids(event)
    alice, carol = ids["Alice"], ids["Carol"]
    generate(client, auth_token, event_id)
    _scores(client, auth_token, event_id)

    real_find_and_update = FakeCollection.find_one_and_update

    async def yielding_update(self, *args, **kwargs):
        await asyncio.sleep(0)
        return await real_find_and_update(self, *args, **kwargs)

    monkeypatch.setattr(FakeCollection, "find_one_and_update", yielding_update)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=client.app), base_url="http://testserver"
    ) as async_http:
        rem_a, rem_c = await asyncio.gather(
            async_http.delete(f"/event/{event_id}/player/{alice}", headers=headers(auth_token)),
            async_http.delete(f"/event/{event_id}/player/{carol}", headers=headers(auth_token)),
        )
    assert (rem_a.status_code, rem_c.status_code) == (200, 200)

    stored = client.get(f"/event/{event_id}", headers=headers(auth_token)).json()
    standing_ids = {s["player"] for s in (stored["swiss_standings"] or [])}
    assert alice not in standing_ids
    assert carol not in standing_ids
    assert standing_ids == {ids["Bob"], ids["Dan"]}
