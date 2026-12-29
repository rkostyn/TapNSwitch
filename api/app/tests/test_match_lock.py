"""Every route that changes a Match, its Rounds or its Throws is refused (423)
for a Client while another Client holds the Match's Lock. The refusal names
the holder (``detail.locked_by``), so a Client can tell it lost the Match
from any other 423."""
from app.tests.helpers import (
    as_client,
    decide,
    finished_match,
    generate,
    headers,
    lock,
    new_match,
    new_round,
    new_throw,
    win,
)


def test_throw_delete_is_refused_for_a_client_without_the_lock(client, auth_token):
    match_id = new_match(client, auth_token)
    round_id = new_round(client, auth_token, match_id)
    throw_id = new_throw(client, auth_token, match_id, round_id)
    lock(client, auth_token, match_id)

    refused = client.delete(f"/throw/{throw_id}", headers=as_client(auth_token, "ipad-two"))
    assert refused.status_code == 423
    assert refused.json()["detail"]["locked_by"] == "ipad-one"
    allowed = client.delete(f"/throw/{throw_id}", headers=as_client(auth_token, "ipad-one"))
    assert allowed.status_code == 204


def test_throw_edit_is_refused_for_a_client_without_the_lock(client, auth_token):
    match_id = new_match(client, auth_token)
    round_id = new_round(client, auth_token, match_id)
    throw_id = new_throw(client, auth_token, match_id, round_id)
    lock(client, auth_token, match_id)
    edit = {"points": 5}

    refused = client.put(f"/throw/{throw_id}", json=edit, headers=as_client(auth_token, "ipad-two"))
    assert refused.status_code == 423
    allowed = client.put(f"/throw/{throw_id}", json=edit, headers=as_client(auth_token, "ipad-one"))
    assert allowed.status_code == 200


def test_round_delete_is_refused_for_a_client_without_the_lock(client, auth_token):
    match_id = new_match(client, auth_token)
    round_id = new_round(client, auth_token, match_id)
    lock(client, auth_token, match_id)

    refused = client.delete(f"/round/{round_id}", headers=as_client(auth_token, "ipad-two"))
    assert refused.status_code == 423
    allowed = client.delete(f"/round/{round_id}", headers=as_client(auth_token, "ipad-one"))
    assert allowed.status_code == 204


def test_match_finish_is_refused_for_a_client_without_the_lock(client, auth_token):
    match_id = new_match(client, auth_token)
    decide(client, auth_token, match_id)
    lock(client, auth_token, match_id)

    refused = client.post(f"/match/{match_id}/finish", headers=as_client(auth_token, "ipad-two"))
    assert refused.status_code == 423
    allowed = client.post(f"/match/{match_id}/finish", headers=as_client(auth_token, "ipad-one"))
    assert allowed.status_code == 200
    assert allowed.json()["is_finished"] is True


def test_match_rounds_update_is_refused_for_a_client_without_the_lock(client, auth_token):
    match_id = new_match(client, auth_token)
    lock(client, auth_token, match_id)
    body = {"rounds_per_match": 3}

    refused = client.patch(f"/match/{match_id}/rounds", json=body, headers=as_client(auth_token, "ipad-two"))
    assert refused.status_code == 423
    allowed = client.patch(f"/match/{match_id}/rounds", json=body, headers=as_client(auth_token, "ipad-one"))
    assert allowed.status_code == 200
    assert allowed.json()["rounds_per_match"] == 3


def test_match_delete_is_refused_for_a_client_without_the_lock(client, auth_token):
    match_id = new_match(client, auth_token)
    lock(client, auth_token, match_id)

    refused = client.delete(f"/match/{match_id}", headers=as_client(auth_token, "ipad-two"))
    assert refused.status_code == 423
    allowed = client.delete(f"/match/{match_id}", headers=as_client(auth_token, "ipad-one"))
    assert allowed.status_code == 204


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


def test_a_match_of_a_closed_event_is_not_reopened(client, auth_token):
    event_id = client.post("/event", json={"event_name": "Closed", "players": ["Ana", "Ben"]}, headers=headers(auth_token)).json()["event_id"]
    match = generate(client, auth_token, event_id)[0]
    win(client, auth_token, match, match["player_1_id"])
    assert client.post(f"/event/{event_id}/finish", headers=headers(auth_token)).status_code == 200

    refused = client.post(f"/match/{match['match_id']}/reopen", headers=headers(auth_token))

    assert (refused.status_code, refused.json()["detail"]) == (423, "Event is finished")


def test_take_over_moves_the_right_to_change_the_match(client, auth_token):
    match_id = new_match(client, auth_token)
    round_id = new_round(client, auth_token, match_id)
    throw_id = new_throw(client, auth_token, match_id, round_id)
    lock(client, auth_token, match_id)

    taken = client.post(f"/match/{match_id}/lock?force=true", headers=as_client(auth_token, "ipad-two"))
    assert taken.status_code == 200
    assert client.delete(f"/throw/{throw_id}", headers=as_client(auth_token, "ipad-one")).status_code == 423
    assert client.delete(f"/throw/{throw_id}", headers=as_client(auth_token, "ipad-two")).status_code == 204


# --- A finished Match changes only under its Lock -------------------------------

def released_finished_match(client, token):
    """A finished Match no Client holds, and one of its Throws: (match_id, throw)."""
    match_id = finished_match(client, token)
    throws = client.get("/throw/search", params={"match_id": match_id}, headers=as_client(token, "ipad-one")).json()
    assert client.post(f"/match/{match_id}/unlock", headers=as_client(token, "ipad-one")).status_code == 200
    return match_id, throws[0]


def test_a_retried_submit_into_a_finished_match_needs_its_lock(client, auth_token):
    match_id, throw = released_finished_match(client, auth_token)
    body = {k: throw[k] for k in ("throw_id", "player_id", "round_id", "match_id", "points")}

    refused = client.post("/throw/submit", json=body, headers=as_client(auth_token, "ipad-one"))
    assert refused.status_code == 423
    lock(client, auth_token, match_id)
    allowed = client.post("/throw/submit", json=body, headers=as_client(auth_token, "ipad-one"))
    assert allowed.status_code == 200


def test_editing_a_throw_of_a_finished_match_needs_its_lock(client, auth_token):
    match_id, throw = released_finished_match(client, auth_token)
    url = f"/throw/{throw['throw_id']}"

    assert client.put(url, json={"points": 5}, headers=as_client(auth_token, "ipad-one")).status_code == 423
    lock(client, auth_token, match_id)
    assert client.put(url, json={"points": 5}, headers=as_client(auth_token, "ipad-one")).status_code == 200


def test_deleting_a_throw_or_round_of_a_finished_match_needs_its_lock(client, auth_token):
    match_id, throw = released_finished_match(client, auth_token)

    assert client.delete(f"/throw/{throw['throw_id']}", headers=as_client(auth_token, "ipad-one")).status_code == 423
    assert client.delete(f"/round/{throw['round_id']}", headers=as_client(auth_token, "ipad-one")).status_code == 423
    lock(client, auth_token, match_id)
    assert client.delete(f"/throw/{throw['throw_id']}", headers=as_client(auth_token, "ipad-one")).status_code == 204


def test_a_stale_save_from_a_client_that_lost_the_match_never_lands(client, auth_token):
    # ipad-one's edit is still queued when ipad-two takes the Match over,
    # finishes with it and lets it go
    match_id, throw = released_finished_match(client, auth_token)
    lock(client, auth_token, match_id, client_id="ipad-two")
    client.post(f"/match/{match_id}/unlock", headers=as_client(auth_token, "ipad-two"))

    stale = client.put(f"/throw/{throw['throw_id']}", json={"points": 0}, headers=as_client(auth_token, "ipad-one"))

    assert stale.status_code == 423
    assert stale.json()["detail"]["locked_by"] is None
    stored = client.get(f"/throw/{throw['throw_id']}", headers=as_client(auth_token, "ipad-two")).json()
    assert stored["points"] == throw["points"]
