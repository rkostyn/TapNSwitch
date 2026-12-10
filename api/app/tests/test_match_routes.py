import pytest

from app.db.mongo import DB_NAME
from app.tests.helpers import decide, throw_round

EVENT_PAYLOAD = {"event_name": "Test Event", "players": ["Alice", "Bob"]}
MATCH_PAYLOAD = {
    "player_1_id": "player_1",
    "player_2_id": "player_2",
    "sequence": 1,
}


def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


def make_event(client, auth_token, **options):
    return client.post("/event", json={**EVENT_PAYLOAD, **options}, headers=auth_headers(auth_token)).json()["event_id"]


def test_create_match(client, auth_token):
    event_id = make_event(client, auth_token)
    response = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=auth_headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert data["match_id"]
    assert data["event_id"] == event_id
    assert data["player_1_id"] == MATCH_PAYLOAD["player_1_id"]
    assert data["sequence"] == MATCH_PAYLOAD["sequence"]
    assert data["is_locked"] is False


def test_create_match_without_event(client, auth_token):
    response = client.post("/match", json=MATCH_PAYLOAD, headers=auth_headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert data["match_id"]
    assert data["event_id"] is None


def test_create_match_unauthenticated(client, auth_token):
    event_id = make_event(client, auth_token)
    response = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id})
    assert response.status_code == 401


def test_get_match(client, auth_token):
    event_id = make_event(client, auth_token)
    match_id = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=auth_headers(auth_token)).json()["match_id"]
    response = client.get(f"/match/{match_id}", headers={"Authorization": f"Bearer {auth_token}"})
    assert response.status_code == 200
    assert response.json()["match_id"] == match_id


def test_get_match_not_found(client, auth_token):
    response = client.get("/match/nonexistent-match-id", headers={"Authorization": f"Bearer {auth_token}"})
    assert response.status_code == 404


def test_get_matches_by_event(client, auth_token):
    event_id = make_event(client, auth_token)
    client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id, "sequence": 1}, headers=auth_headers(auth_token))
    client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id, "sequence": 2}, headers=auth_headers(auth_token))
    response = client.get(f"/match/event/{event_id}", headers={"Authorization": f"Bearer {auth_token}"})
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 2
    assert data[0]["sequence"] == 1
    assert data[1]["sequence"] == 2


def test_lock_match(client, auth_token):
    event_id = make_event(client, auth_token)
    match_id = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=auth_headers(auth_token)).json()["match_id"]
    response = client.post(f"/match/{match_id}/lock", headers=auth_headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert data["is_locked"] is True
    assert data["locked_by"] == "test-user-id-fixed"
    assert data["locked_at"] is not None


def test_lock_match_already_locked_by_self_is_idempotent(client, auth_token):
    event_id = make_event(client, auth_token)
    match_id = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=auth_headers(auth_token)).json()["match_id"]
    client.post(f"/match/{match_id}/lock", headers=auth_headers(auth_token))
    response = client.post(f"/match/{match_id}/lock", headers=auth_headers(auth_token))
    assert response.status_code == 200
    assert response.json()["locked_by"] == "test-user-id-fixed"


def test_unlock_match(client, auth_token):
    event_id = make_event(client, auth_token)
    match_id = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=auth_headers(auth_token)).json()["match_id"]
    client.post(f"/match/{match_id}/lock", headers=auth_headers(auth_token))
    response = client.post(f"/match/{match_id}/unlock", headers=auth_headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert data["is_locked"] is False
    assert data["locked_by"] is None


@pytest.mark.asyncio
async def test_unlock_match_wrong_user(client, auth_token, mongo_client):
    event_id = client.post("/event", json=EVENT_PAYLOAD, headers=auth_headers(auth_token)).json()["event_id"]
    match_id = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=auth_headers(auth_token)).json()["match_id"]
    client.post(f"/match/{match_id}/lock", headers=auth_headers(auth_token))
    collection = await mongo_client.get_collection(DB_NAME, "matches")
    await collection.update_one({"match_id": match_id}, {"$set": {"locked_by": "another_user"}})
    response = client.post(f"/match/{match_id}/unlock", headers=auth_headers(auth_token))
    assert response.status_code == 403


def test_lock_match_not_found(client, auth_token):
    response = client.post("/match/nonexistent-match-id/lock", headers=auth_headers(auth_token))
    assert response.status_code == 404


def test_unlock_match_not_found(client, auth_token):
    response = client.post("/match/nonexistent-match-id/unlock", headers=auth_headers(auth_token))
    assert response.status_code == 404


def test_finish_match(client, auth_token):
    match = make_match(client, auth_token)
    throw_round(client, auth_token, match, 1, [5, 3, 3, 1, 0], [3, 3, 1, 1, 0])
    throw_round(client, auth_token, match, 2, [1, 1, 1, 1, 1], [0, 0, 0, 0, 0])
    response = client.post(f"/match/{match['match_id']}/finish", headers=auth_headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert data["is_finished"] is True
    assert data["finished_at"] is not None
    assert data["winner_id"] == "player_1"


def test_finish_match_already_finished(client, auth_token):
    match = make_match(client, auth_token)
    throw_round(client, auth_token, match, 1, [5] * 5, [0] * 5)
    throw_round(client, auth_token, match, 2, [5] * 5, [0] * 5)
    client.post(f"/match/{match['match_id']}/finish", headers=auth_headers(auth_token))
    response = client.post(f"/match/{match['match_id']}/finish", headers=auth_headers(auth_token))
    assert response.status_code == 423


def test_finish_with_no_throws_is_refused(client, auth_token):
    match = make_match(client, auth_token)
    response = client.post(f"/match/{match['match_id']}/finish", headers=auth_headers(auth_token))
    assert response.status_code == 409
    assert "Round 1" in response.json()["detail"]
    assert client.get(f"/match/{match['match_id']}", headers=auth_headers(auth_token)).json()["is_finished"] is False


def test_finish_with_a_round_missing_is_refused(client, auth_token):
    match = make_match(client, auth_token)
    throw_round(client, auth_token, match, 1, [5] * 5, [0] * 5)
    response = client.post(f"/match/{match['match_id']}/finish", headers=auth_headers(auth_token))
    assert response.status_code == 409
    assert "Round 2" in response.json()["detail"]


def test_finish_with_a_round_part_thrown_is_refused(client, auth_token):
    match = make_match(client, auth_token)
    throw_round(client, auth_token, match, 1, [5] * 5, [0] * 5)
    throw_round(client, auth_token, match, 2, [5, 5, 5], [0, 0])
    response = client.post(f"/match/{match['match_id']}/finish", headers=auth_headers(auth_token))
    assert response.status_code == 409
    assert "Round 2" in response.json()["detail"]


def test_finish_with_a_half_thrown_tie_breaker_attempt_is_refused(client, auth_token):
    match = make_match(client, auth_token)
    throw_round(client, auth_token, match, 1, [5] * 5, [0] * 5)
    throw_round(client, auth_token, match, 2, [0] * 5, [5] * 5)
    tie_breaker_throw = {"player_id": "player_1", "tie_breaker_attempt": 1, "match_id": match["match_id"], "points": 5}
    assert client.post("/throw/submit", json=tie_breaker_throw, headers=auth_headers(auth_token)).status_code == 200
    response = client.post(f"/match/{match['match_id']}/finish", headers=auth_headers(auth_token))
    assert response.status_code == 409
    assert "Tie Breaker attempt 1" in response.json()["detail"]


def test_finish_once_a_majority_is_won_with_play_all_rounds_off(client, auth_token):
    match = make_match(client, auth_token, rounds_per_match=3, event={"play_all_rounds": False})
    throw_round(client, auth_token, match, 1, [5] * 5, [0] * 5)
    throw_round(client, auth_token, match, 2, [5] * 5, [0] * 5)
    response = client.post(f"/match/{match['match_id']}/finish", headers=auth_headers(auth_token))
    assert response.status_code == 200
    assert response.json()["winner_id"] == "player_1"


def test_finish_before_a_majority_with_play_all_rounds_off_is_refused(client, auth_token):
    match = make_match(client, auth_token, rounds_per_match=3, event={"play_all_rounds": False})
    throw_round(client, auth_token, match, 1, [5] * 5, [0] * 5)
    throw_round(client, auth_token, match, 2, [0] * 5, [5] * 5)
    response = client.post(f"/match/{match['match_id']}/finish", headers=auth_headers(auth_token))
    assert response.status_code == 409
    assert "Round 3" in response.json()["detail"]


def test_finish_when_out_of_reach_ended_the_rounds(client, auth_token):
    match = make_match(client, auth_token, rounds_per_match=1, event={"out_of_reach": True})
    # 15 to 0 with two axes left each: Player 2 can add at most 5 + 7
    throw_round(client, auth_token, match, 1, [5, 5, 5], [0, 0, 0])
    response = client.post(f"/match/{match['match_id']}/finish", headers=auth_headers(auth_token))
    assert response.status_code == 200
    assert response.json()["winner_id"] == "player_1"


def test_finish_before_a_round_is_out_of_reach_is_refused(client, auth_token):
    match = make_match(client, auth_token, rounds_per_match=1, event={"out_of_reach": True})
    # 10 to 0 with three axes left each: Player 2 can still add 5 + 5 + 7
    throw_round(client, auth_token, match, 1, [5, 5], [0, 0])
    response = client.post(f"/match/{match['match_id']}/finish", headers=auth_headers(auth_token))
    assert response.status_code == 409


def test_finish_match_not_found(client, auth_token):
    response = client.post("/match/nonexistent-match-id/finish", headers=auth_headers(auth_token))
    assert response.status_code == 404


def test_create_match_in_finished_event(client, auth_token):
    event_id = make_event(client, auth_token)
    client.post(f"/event/{event_id}/finish", headers=auth_headers(auth_token))
    response = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=auth_headers(auth_token))
    assert response.status_code == 423


@pytest.mark.asyncio
async def test_create_match_in_event_locked_by_other(client, auth_token, mongo_client):
    event_id = make_event(client, auth_token)
    client.post(f"/event/{event_id}/lock", headers=auth_headers(auth_token))
    collection = await mongo_client.get_collection(DB_NAME, "events")
    await collection.update_one({"event_id": event_id}, {"$set": {"locked_by": "another_user"}})
    response = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=auth_headers(auth_token))
    assert response.status_code == 423


def test_create_match_in_locked_event_by_owner(client, auth_token):
    event_id = make_event(client, auth_token)
    client.post(f"/event/{event_id}/lock", headers=auth_headers(auth_token))
    response = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=auth_headers(auth_token))
    assert response.status_code == 200


def test_delete_match(client, auth_token):
    event_id = make_event(client, auth_token)
    match_id = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=auth_headers(auth_token)).json()["match_id"]
    response = client.delete(f"/match/{match_id}", headers=auth_headers(auth_token))
    assert response.status_code == 204
    assert client.get(f"/match/{match_id}", headers={"Authorization": f"Bearer {auth_token}"}).status_code == 404


def test_delete_match_not_found(client, auth_token):
    response = client.delete("/match/nonexistent-match-id", headers=auth_headers(auth_token))
    assert response.status_code == 404


def test_delete_match_unauthenticated(client, auth_token):
    event_id = make_event(client, auth_token)
    match_id = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=auth_headers(auth_token)).json()["match_id"]
    response = client.delete(f"/match/{match_id}")
    assert response.status_code == 401


def test_create_match_sequence_zero(client, auth_token):
    response = client.post("/match", json={**MATCH_PAYLOAD, "sequence": 0}, headers=auth_headers(auth_token))
    assert response.status_code == 422


def test_create_match_player_id_too_long(client, auth_token):
    response = client.post("/match", json={**MATCH_PAYLOAD, "player_1_id": "p" * 65}, headers=auth_headers(auth_token))
    assert response.status_code == 422


def test_create_match_nonexistent_event(client, auth_token):
    response = client.post("/match", json={**MATCH_PAYLOAD, "event_id": "no-such-event"}, headers=auth_headers(auth_token))
    assert response.status_code == 404

# ---------------------------------------------------------------------------
# Lock takeover, rounds update, reopen
# ---------------------------------------------------------------------------

def make_match(client, auth_token, event=None, **extra):
    """A Match between player_1 and player_2 in a new Event with ``event``'s scoring options."""
    event_id = make_event(client, auth_token, **(event or {}))
    return client.post(
        "/match", json={**MATCH_PAYLOAD, "event_id": event_id, **extra}, headers=auth_headers(auth_token)
    ).json()


@pytest.mark.asyncio
async def test_lock_match_held_by_other_reports_holder(client, auth_token, mongo_client):
    match = make_match(client, auth_token)
    client.post(f"/match/{match['match_id']}/lock", headers=auth_headers(auth_token))
    collection = await mongo_client.get_collection(DB_NAME, "matches")
    await collection.update_one({"match_id": match["match_id"]}, {"$set": {"locked_by": "other_coach"}})

    response = client.post(f"/match/{match['match_id']}/lock", headers=auth_headers(auth_token))
    assert response.status_code == 423
    assert response.json()["detail"]["locked_by"] == "other_coach"


@pytest.mark.asyncio
async def test_force_lock_takes_over(client, auth_token, mongo_client):
    match = make_match(client, auth_token)
    client.post(f"/match/{match['match_id']}/lock", headers=auth_headers(auth_token))
    collection = await mongo_client.get_collection(DB_NAME, "matches")
    await collection.update_one({"match_id": match["match_id"]}, {"$set": {"locked_by": "other_coach"}})

    response = client.post(f"/match/{match['match_id']}/lock?force=true", headers=auth_headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert data["is_locked"] is True
    assert data["locked_by"] == "test-user-id-fixed"


def test_match_defaults(client, auth_token):
    match = make_match(client, auth_token)
    assert match["match_type"] == "swiss"
    assert match["rounds_per_match"] == 2
    assert match["winner_id"] is None


def test_update_match_rounds(client, auth_token):
    match = make_match(client, auth_token)
    response = client.patch(
        f"/match/{match['match_id']}/rounds", json={"rounds_per_match": 1}, headers=auth_headers(auth_token)
    )
    assert response.status_code == 200
    assert response.json()["rounds_per_match"] == 1


def test_update_match_rounds_invalid(client, auth_token):
    match = make_match(client, auth_token)
    response = client.patch(
        f"/match/{match['match_id']}/rounds", json={"rounds_per_match": 0}, headers=auth_headers(auth_token)
    )
    assert response.status_code == 422


def test_update_match_rounds_finished(client, auth_token):
    match = make_match(client, auth_token)
    decide(client, auth_token, match["match_id"])
    client.post(f"/match/{match['match_id']}/finish", headers=auth_headers(auth_token))
    response = client.patch(
        f"/match/{match['match_id']}/rounds", json={"rounds_per_match": 1}, headers=auth_headers(auth_token)
    )
    assert response.status_code == 423


def test_reopen_match(client, auth_token):
    match = make_match(client, auth_token)
    decide(client, auth_token, match["match_id"])
    client.post(f"/match/{match['match_id']}/finish", headers=auth_headers(auth_token))
    response = client.post(f"/match/{match['match_id']}/reopen", headers=auth_headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert data["is_finished"] is False
    assert data["finished_at"] is None
    assert data["winner_id"] is None


def test_reopen_unfinished_match_conflicts(client, auth_token):
    match = make_match(client, auth_token)
    response = client.post(f"/match/{match['match_id']}/reopen", headers=auth_headers(auth_token))
    assert response.status_code == 409


def test_reopen_match_not_found(client, auth_token):
    response = client.post("/match/nonexistent/reopen", headers=auth_headers(auth_token))
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Client-id based locking
# ---------------------------------------------------------------------------

def test_lock_match_by_client_id(client, auth_token):
    match = make_match(client, auth_token)
    headers = {**auth_headers(auth_token), "X-Client-ID": "ipad-one"}
    response = client.post(f"/match/{match['match_id']}/lock", headers=headers)
    assert response.status_code == 200
    assert response.json()["locked_by"] == "ipad-one"


def test_lock_conflict_between_devices_same_user(client, auth_token):
    # Two iPads sharing one coach login still conflict with each other
    match = make_match(client, auth_token)
    client.post(f"/match/{match['match_id']}/lock", headers={**auth_headers(auth_token), "X-Client-ID": "ipad-one"})
    response = client.post(f"/match/{match['match_id']}/lock", headers={**auth_headers(auth_token), "X-Client-ID": "ipad-two"})
    assert response.status_code == 423
    assert response.json()["detail"]["locked_by"] == "ipad-one"


def test_relock_same_device_is_idempotent(client, auth_token):
    match = make_match(client, auth_token)
    headers = {**auth_headers(auth_token), "X-Client-ID": "ipad-one"}
    client.post(f"/match/{match['match_id']}/lock", headers=headers)
    response = client.post(f"/match/{match['match_id']}/lock", headers=headers)
    assert response.status_code == 200
    assert response.json()["locked_by"] == "ipad-one"


def test_force_lock_takeover_by_other_device(client, auth_token):
    match = make_match(client, auth_token)
    client.post(f"/match/{match['match_id']}/lock", headers={**auth_headers(auth_token), "X-Client-ID": "ipad-one"})
    response = client.post(
        f"/match/{match['match_id']}/lock?force=true",
        headers={**auth_headers(auth_token), "X-Client-ID": "ipad-two"},
    )
    assert response.status_code == 200
    assert response.json()["locked_by"] == "ipad-two"


def test_unlock_requires_same_device(client, auth_token):
    match = make_match(client, auth_token)
    client.post(f"/match/{match['match_id']}/lock", headers={**auth_headers(auth_token), "X-Client-ID": "ipad-one"})
    response = client.post(f"/match/{match['match_id']}/unlock", headers={**auth_headers(auth_token), "X-Client-ID": "ipad-two"})
    assert response.status_code == 403
    response = client.post(f"/match/{match['match_id']}/unlock", headers={**auth_headers(auth_token), "X-Client-ID": "ipad-one"})
    assert response.status_code == 200


def test_throw_blocked_when_other_device_holds_lock(client, auth_token):
    match = make_match(client, auth_token)
    match_id = match["match_id"]
    round_id = client.post(
        "/round",
        json={"match_id": match_id, "player_1_id": "player_1", "player_2_id": "player_2", "sequence": 1},
        headers=auth_headers(auth_token),
    ).json()["round_id"]
    client.post(f"/match/{match_id}/lock", headers={**auth_headers(auth_token), "X-Client-ID": "ipad-one"})
    payload = {"player_id": "player_1", "round_id": round_id, "match_id": match_id, "points": 3}
    blocked = client.post("/throw/submit", json=payload, headers={**auth_headers(auth_token), "X-Client-ID": "ipad-two"})
    assert blocked.status_code == 423
    allowed = client.post("/throw/submit", json=payload, headers={**auth_headers(auth_token), "X-Client-ID": "ipad-one"})
    assert allowed.status_code == 200


def test_casual_match_keeps_the_ruleset_it_was_created_with(client, auth_token):
    created = client.post("/match", json={**MATCH_PAYLOAD, "ruleset": "urban"}, headers=auth_headers(auth_token))
    assert created.status_code == 200
    assert created.json()["ruleset"] == "urban"
    fetched = client.get(f"/match/{created.json()['match_id']}", headers=auth_headers(auth_token))
    assert fetched.json()["ruleset"] == "urban"


def test_casual_match_without_a_ruleset_is_iatf(client, auth_token):
    created = client.post("/match", json=MATCH_PAYLOAD, headers=auth_headers(auth_token))
    assert created.status_code == 200
    assert created.json()["ruleset"] == "iatf"
    fetched = client.get(f"/match/{created.json()['match_id']}", headers=auth_headers(auth_token))
    assert fetched.json()["ruleset"] == "iatf"


def test_create_match_with_an_unknown_ruleset(client, auth_token):
    response = client.post("/match", json={**MATCH_PAYLOAD, "ruleset": "darts"}, headers=auth_headers(auth_token))
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_match_stored_without_a_ruleset_reads_as_iatf(client, auth_token, mongo_client):
    created = client.post("/match", json={**MATCH_PAYLOAD, "ruleset": "urban"}, headers=auth_headers(auth_token))
    match_id = created.json()["match_id"]
    collection = await mongo_client.get_collection(DB_NAME, "matches")
    await collection.update_one({"match_id": match_id}, {"$unset": {"ruleset": ""}})
    response = client.get(f"/match/{match_id}", headers=auth_headers(auth_token))
    assert response.json()["ruleset"] == "iatf"


@pytest.mark.parametrize("event_ruleset, sent", [("urban", "iatf"), ("iatf", "urban"), ("urban", None)])
def test_match_in_an_event_gets_the_events_ruleset(client, auth_token, event_ruleset, sent):
    event_id = client.post(
        "/event", json={**EVENT_PAYLOAD, "ruleset": event_ruleset}, headers=auth_headers(auth_token),
    ).json()["event_id"]
    body = {**MATCH_PAYLOAD, "event_id": event_id, **({"ruleset": sent} if sent else {})}
    created = client.post("/match", json=body, headers=auth_headers(auth_token))
    assert created.status_code == 200
    assert created.json()["ruleset"] == event_ruleset
    fetched = client.get(f"/match/{created.json()['match_id']}", headers=auth_headers(auth_token))
    assert fetched.json()["ruleset"] == event_ruleset
