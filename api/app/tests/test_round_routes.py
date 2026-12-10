import pytest

from app.db.mongo import DB_NAME
from app.tests.helpers import decide

EVENT_PAYLOAD = {"event_name": "Test Event", "players": ["Alice", "Bob"]}
MATCH_PAYLOAD = {"player_1_id": "player_1", "player_2_id": "player_2", "sequence": 1, "rounds_per_match": 3}
ROUND_PAYLOAD = {"player_1_id": "player_1", "player_2_id": "player_2", "sequence": 1}


def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


def make_match(client, auth_token):
    event_id = client.post("/event", json=EVENT_PAYLOAD, headers=auth_headers(auth_token)).json()["event_id"]
    return client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=auth_headers(auth_token)).json()["match_id"]


def test_create_round(client, auth_token):
    match_id = make_match(client, auth_token)
    response = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id}, headers=auth_headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert data["round_id"]
    assert data["match_id"] == match_id
    assert data["player_1_id"] == ROUND_PAYLOAD["player_1_id"]
    assert data["sequence"] == ROUND_PAYLOAD["sequence"]
    assert data["is_locked"] is False


def test_create_round_keeps_the_client_minted_round_id(client, auth_token):
    match_id = make_match(client, auth_token)
    body = {**ROUND_PAYLOAD, "match_id": match_id, "round_id": "client-round"}
    response = client.post("/round", json=body, headers=auth_headers(auth_token))
    assert response.status_code == 200
    assert response.json()["round_id"] == "client-round"


def test_a_retried_round_create_returns_the_round_it_made(client, auth_token):
    match_id = make_match(client, auth_token)
    body = {**ROUND_PAYLOAD, "match_id": match_id, "round_id": "retried-round"}
    first = client.post("/round", json=body, headers=auth_headers(auth_token)).json()
    second = client.post("/round", json=body, headers=auth_headers(auth_token)).json()
    assert second == first
    rounds = client.get(f"/round/match/{match_id}", headers=auth_headers(auth_token)).json()
    assert [r["round_id"] for r in rounds] == ["retried-round"]


def test_creating_a_round_at_a_taken_sequence_returns_the_existing_round(client, auth_token):
    # Another Client, or a retry without a round_id, asks for the same Round
    match_id = make_match(client, auth_token)
    first = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id}, headers=auth_headers(auth_token)).json()
    second = client.post(
        "/round", json={**ROUND_PAYLOAD, "match_id": match_id, "round_id": "another-id"}, headers=auth_headers(auth_token),
    ).json()
    assert second["round_id"] == first["round_id"]
    assert len(client.get(f"/round/match/{match_id}", headers=auth_headers(auth_token)).json()) == 1


def test_a_round_id_used_by_another_match_is_refused(client, auth_token):
    match_a = make_match(client, auth_token)
    match_b = make_match(client, auth_token)
    client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_a, "round_id": "shared"}, headers=auth_headers(auth_token))
    response = client.post(
        "/round", json={**ROUND_PAYLOAD, "match_id": match_b, "round_id": "shared"}, headers=auth_headers(auth_token),
    )
    assert response.status_code == 409


def test_create_round_unauthenticated(client, auth_token):
    match_id = make_match(client, auth_token)
    response = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id})
    assert response.status_code == 401


def test_get_round(client, auth_token):
    match_id = make_match(client, auth_token)
    round_id = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id}, headers=auth_headers(auth_token)).json()["round_id"]
    response = client.get(f"/round/{round_id}", headers={"Authorization": f"Bearer {auth_token}"})
    assert response.status_code == 200
    assert response.json()["round_id"] == round_id


def test_get_round_not_found(client, auth_token):
    response = client.get("/round/nonexistent-round-id", headers={"Authorization": f"Bearer {auth_token}"})
    assert response.status_code == 404


def test_get_rounds_by_match(client, auth_token):
    match_id = make_match(client, auth_token)
    client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id, "sequence": 1}, headers=auth_headers(auth_token))
    client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id, "sequence": 2}, headers=auth_headers(auth_token))
    client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id, "sequence": 3}, headers=auth_headers(auth_token))
    response = client.get(f"/round/match/{match_id}", headers={"Authorization": f"Bearer {auth_token}"})
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 3
    assert [r["sequence"] for r in data] == [1, 2, 3]


def test_lock_round(client, auth_token):
    match_id = make_match(client, auth_token)
    round_id = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id}, headers=auth_headers(auth_token)).json()["round_id"]
    response = client.post(f"/round/{round_id}/lock", headers=auth_headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert data["is_locked"] is True
    assert data["locked_by"] == "test-user-id-fixed"
    assert data["locked_at"] is not None


def test_lock_round_already_locked(client, auth_token):
    match_id = make_match(client, auth_token)
    round_id = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id}, headers=auth_headers(auth_token)).json()["round_id"]
    client.post(f"/round/{round_id}/lock", headers=auth_headers(auth_token))
    response = client.post(f"/round/{round_id}/lock", headers=auth_headers(auth_token))
    assert response.status_code == 423


def test_unlock_round(client, auth_token):
    match_id = make_match(client, auth_token)
    round_id = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id}, headers=auth_headers(auth_token)).json()["round_id"]
    client.post(f"/round/{round_id}/lock", headers=auth_headers(auth_token))
    response = client.post(f"/round/{round_id}/unlock", headers=auth_headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert data["is_locked"] is False
    assert data["locked_by"] is None


@pytest.mark.asyncio
async def test_unlock_round_wrong_user(client, auth_token, mongo_client):
    event_id = client.post("/event", json=EVENT_PAYLOAD, headers=auth_headers(auth_token)).json()["event_id"]
    match_id = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=auth_headers(auth_token)).json()["match_id"]
    round_id = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id}, headers=auth_headers(auth_token)).json()["round_id"]
    client.post(f"/round/{round_id}/lock", headers=auth_headers(auth_token))
    collection = await mongo_client.get_collection(DB_NAME, "rounds")
    await collection.update_one({"round_id": round_id}, {"$set": {"locked_by": "another_user"}})
    response = client.post(f"/round/{round_id}/unlock", headers=auth_headers(auth_token))
    assert response.status_code == 403


def test_lock_round_not_found(client, auth_token):
    response = client.post("/round/nonexistent-round-id/lock", headers=auth_headers(auth_token))
    assert response.status_code == 404


def test_unlock_round_not_found(client, auth_token):
    response = client.post("/round/nonexistent-round-id/unlock", headers=auth_headers(auth_token))
    assert response.status_code == 404


def test_create_round_match_not_found(client, auth_token):
    response = client.post("/round", json={**ROUND_PAYLOAD, "match_id": "nonexistent-match"}, headers=auth_headers(auth_token))
    assert response.status_code == 404


def test_create_round_in_finished_match(client, auth_token):
    match_id = make_match(client, auth_token)
    decide(client, auth_token, match_id)
    client.post(f"/match/{match_id}/finish", headers=auth_headers(auth_token))
    response = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id}, headers=auth_headers(auth_token))
    assert response.status_code == 423


@pytest.mark.asyncio
async def test_create_round_in_match_locked_by_other(client, auth_token, mongo_client):
    match_id = make_match(client, auth_token)
    client.post(f"/match/{match_id}/lock", headers=auth_headers(auth_token))
    collection = await mongo_client.get_collection(DB_NAME, "matches")
    await collection.update_one({"match_id": match_id}, {"$set": {"locked_by": "another_user"}})
    response = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id}, headers=auth_headers(auth_token))
    assert response.status_code == 423


def test_create_round_in_locked_match_by_owner(client, auth_token):
    match_id = make_match(client, auth_token)
    client.post(f"/match/{match_id}/lock", headers=auth_headers(auth_token))
    response = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id}, headers=auth_headers(auth_token))
    assert response.status_code == 200


def test_create_round_in_finished_event(client, auth_token):
    event_id = client.post("/event", json=EVENT_PAYLOAD, headers=auth_headers(auth_token)).json()["event_id"]
    match_id = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=auth_headers(auth_token)).json()["match_id"]
    client.post(f"/event/{event_id}/finish", headers=auth_headers(auth_token))
    response = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id}, headers=auth_headers(auth_token))
    assert response.status_code == 423


def test_delete_round(client, auth_token):
    match_id = make_match(client, auth_token)
    round_id = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id}, headers=auth_headers(auth_token)).json()["round_id"]
    response = client.delete(f"/round/{round_id}", headers=auth_headers(auth_token))
    assert response.status_code == 204
    assert client.get(f"/round/{round_id}", headers={"Authorization": f"Bearer {auth_token}"}).status_code == 404


def test_delete_round_not_found(client, auth_token):
    response = client.delete("/round/nonexistent-round-id", headers=auth_headers(auth_token))
    assert response.status_code == 404


def test_delete_round_unauthenticated(client, auth_token):
    match_id = make_match(client, auth_token)
    round_id = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id}, headers=auth_headers(auth_token)).json()["round_id"]
    response = client.delete(f"/round/{round_id}")
    assert response.status_code == 401


def test_create_round_sequence_zero(client, auth_token):
    match_id = make_match(client, auth_token)
    response = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id, "sequence": 0}, headers=auth_headers(auth_token))
    assert response.status_code == 422


def test_create_round_player_id_too_long(client, auth_token):
    match_id = make_match(client, auth_token)
    response = client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id, "player_1_id": "p" * 65}, headers=auth_headers(auth_token))
    assert response.status_code == 422
