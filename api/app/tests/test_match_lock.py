"""Every route that changes a Match, its Rounds or its Throws is refused (423)
for a Client while another Client holds the Match's Lock."""
from app.tests.helpers import decide

EVENT_PAYLOAD = {"event_name": "Lock Event", "players": ["Alice", "Bob"]}
MATCH_PAYLOAD = {"player_1_id": "player_1", "player_2_id": "player_2", "sequence": 1}
ROUND_PAYLOAD = {"player_1_id": "player_1", "player_2_id": "player_2", "sequence": 1}


def as_client(token, client_id):
    return {"Authorization": f"Bearer {token}", "X-Client-ID": client_id}


def make_match(client, token):
    headers = as_client(token, "ipad-one")
    event_id = client.post("/event", json=EVENT_PAYLOAD, headers=headers).json()["event_id"]
    return client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=headers).json()["match_id"]


def make_round(client, token, match_id):
    return client.post(
        "/round", json={**ROUND_PAYLOAD, "match_id": match_id}, headers=as_client(token, "ipad-one"),
    ).json()["round_id"]


def make_throw(client, token, match_id, round_id):
    payload = {"player_id": "player_1", "round_id": round_id, "match_id": match_id, "points": 3}
    return client.post("/throw/submit", json=payload, headers=as_client(token, "ipad-one")).json()["throw_id"]


def lock(client, token, match_id, client_id="ipad-one"):
    response = client.post(f"/match/{match_id}/lock", headers=as_client(token, client_id))
    assert response.status_code == 200


def test_throw_delete_is_refused_for_a_client_without_the_lock(client, auth_token):
    match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    throw_id = make_throw(client, auth_token, match_id, round_id)
    lock(client, auth_token, match_id)

    refused = client.delete(f"/throw/{throw_id}", headers=as_client(auth_token, "ipad-two"))
    assert refused.status_code == 423
    allowed = client.delete(f"/throw/{throw_id}", headers=as_client(auth_token, "ipad-one"))
    assert allowed.status_code == 204


def test_throw_edit_is_refused_for_a_client_without_the_lock(client, auth_token):
    match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    throw_id = make_throw(client, auth_token, match_id, round_id)
    lock(client, auth_token, match_id)
    edit = {"points": 5}

    refused = client.put(f"/throw/{throw_id}", json=edit, headers=as_client(auth_token, "ipad-two"))
    assert refused.status_code == 423
    allowed = client.put(f"/throw/{throw_id}", json=edit, headers=as_client(auth_token, "ipad-one"))
    assert allowed.status_code == 200


def test_round_delete_is_refused_for_a_client_without_the_lock(client, auth_token):
    match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    lock(client, auth_token, match_id)

    refused = client.delete(f"/round/{round_id}", headers=as_client(auth_token, "ipad-two"))
    assert refused.status_code == 423
    allowed = client.delete(f"/round/{round_id}", headers=as_client(auth_token, "ipad-one"))
    assert allowed.status_code == 204


def test_match_finish_is_refused_for_a_client_without_the_lock(client, auth_token):
    match_id = make_match(client, auth_token)
    decide(client, auth_token, match_id)
    lock(client, auth_token, match_id)

    refused = client.post(f"/match/{match_id}/finish", headers=as_client(auth_token, "ipad-two"))
    assert refused.status_code == 423
    allowed = client.post(f"/match/{match_id}/finish", headers=as_client(auth_token, "ipad-one"))
    assert allowed.status_code == 200
    assert allowed.json()["is_finished"] is True


def test_match_rounds_update_is_refused_for_a_client_without_the_lock(client, auth_token):
    match_id = make_match(client, auth_token)
    lock(client, auth_token, match_id)
    body = {"rounds_per_match": 3}

    refused = client.patch(f"/match/{match_id}/rounds", json=body, headers=as_client(auth_token, "ipad-two"))
    assert refused.status_code == 423
    allowed = client.patch(f"/match/{match_id}/rounds", json=body, headers=as_client(auth_token, "ipad-one"))
    assert allowed.status_code == 200
    assert allowed.json()["rounds_per_match"] == 3


def test_match_delete_is_refused_for_a_client_without_the_lock(client, auth_token):
    match_id = make_match(client, auth_token)
    lock(client, auth_token, match_id)

    refused = client.delete(f"/match/{match_id}", headers=as_client(auth_token, "ipad-two"))
    assert refused.status_code == 423
    allowed = client.delete(f"/match/{match_id}", headers=as_client(auth_token, "ipad-one"))
    assert allowed.status_code == 204


def finished_match(client, token):
    match_id = make_match(client, token)
    decide(client, token, match_id)
    lock(client, token, match_id)
    assert client.post(f"/match/{match_id}/finish", headers=as_client(token, "ipad-one")).status_code == 200
    return match_id


def test_match_reopen_is_refused_for_a_client_without_the_lock(client, auth_token):
    match_id = finished_match(client, auth_token)

    refused = client.post(f"/match/{match_id}/reopen", headers=as_client(auth_token, "ipad-two"))
    assert refused.status_code == 423
    allowed = client.post(f"/match/{match_id}/reopen", headers=as_client(auth_token, "ipad-one"))
    assert allowed.status_code == 200
    assert allowed.json()["is_finished"] is False


def test_reopen_takes_the_lock_for_the_calling_client(client, auth_token):
    match_id = finished_match(client, auth_token)
    client.post(f"/match/{match_id}/unlock", headers=as_client(auth_token, "ipad-one"))

    reopened = client.post(f"/match/{match_id}/reopen", headers=as_client(auth_token, "ipad-two"))
    assert reopened.status_code == 200
    assert reopened.json()["is_locked"] is True
    assert reopened.json()["locked_by"] == "ipad-two"
    other = client.post(f"/match/{match_id}/finish", headers=as_client(auth_token, "ipad-one"))
    assert other.status_code == 423


def test_take_over_moves_the_right_to_change_the_match(client, auth_token):
    match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    throw_id = make_throw(client, auth_token, match_id, round_id)
    lock(client, auth_token, match_id)

    taken = client.post(f"/match/{match_id}/lock?force=true", headers=as_client(auth_token, "ipad-two"))
    assert taken.status_code == 200
    assert client.delete(f"/throw/{throw_id}", headers=as_client(auth_token, "ipad-one")).status_code == 423
    assert client.delete(f"/throw/{throw_id}", headers=as_client(auth_token, "ipad-two")).status_code == 204
