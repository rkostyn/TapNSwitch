import pytest

from app.db.mongo import DB_NAME
from app.services.tournament import GHOST_PLAYER_ID
from app.tests.conftest import _fake_mongo
from app.tests.helpers import headers, open_match, throw_round

EVENT_PAYLOAD = {"event_name": "Test Event", "players": ["Alice", "Bob"]}
MATCH_PAYLOAD = {"player_1_id": "player_1", "player_2_id": "player_2", "sequence": 1}
ROUND_PAYLOAD = {"player_1_id": "player_1", "player_2_id": "player_2", "sequence": 1}
THROW_PAYLOAD = {
    "player_id": "player_1",
    "points": 5,
    "clutch_called": False,
    "is_drop": False,
}


def make_match(client, auth_token):
    event_id = client.post("/event", json=EVENT_PAYLOAD, headers=headers(auth_token)).json()["event_id"]
    match_id = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id}, headers=headers(auth_token)).json()["match_id"]
    return event_id, match_id


def make_round(client, auth_token, match_id):
    return client.post("/round", json={**ROUND_PAYLOAD, "match_id": match_id}, headers=headers(auth_token)).json()["round_id"]


def make_throw_payload(match_id, round_id):
    return {**THROW_PAYLOAD, "match_id": match_id, "round_id": round_id}


def test_submit_throw(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    response = client.post("/throw/submit", json=make_throw_payload(match_id, round_id), headers=headers(auth_token))
    assert response.status_code == 200
    assert response.json()["throw_id"]


@pytest.mark.parametrize("field, value", [("venue_id", "old-venue"), ("is_premier", True)])
def test_a_throw_stored_with_a_field_no_longer_used_still_loads_without_it(client, auth_token, field, value):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    auth = headers(auth_token)
    throw_id = client.post("/throw/submit", json=make_throw_payload(match_id, round_id), headers=auth).json()["throw_id"]
    stored = next(d for d in _fake_mongo._get_or_create(DB_NAME, "throws")._docs if d["throw_id"] == throw_id)
    stored[field] = value

    one = client.get(f"/throw/{throw_id}", headers=auth)
    found = client.get("/throw/search", params={"round_id": round_id}, headers=auth)

    assert (one.status_code, found.status_code) == (200, 200)
    assert one.json()["points"] == THROW_PAYLOAD["points"]
    assert found.json() == [one.json()]
    assert field not in one.json()


def test_submit_throw_unauthenticated(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    response = client.post("/throw/submit", json=make_throw_payload(match_id, round_id))
    assert response.status_code == 401


def test_submit_throw_match_not_found(client, auth_token):
    response = client.post("/throw/submit", json=make_throw_payload("nonexistent-match", "nonexistent-round"), headers=headers(auth_token))
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# A Throw belongs to its Match's Rounds and Players
# ---------------------------------------------------------------------------

def test_a_throw_into_another_matchs_round_is_refused(client, auth_token):
    _, match_id = make_match(client, auth_token)
    _, other_id = make_match(client, auth_token)
    other_round = make_round(client, auth_token, other_id)

    response = client.post("/throw/submit", json=make_throw_payload(match_id, other_round), headers=headers(auth_token))

    assert response.status_code == 409
    assert "Round" in response.json()["detail"]
    assert match_throws(client, auth_token, match_id) == match_throws(client, auth_token, other_id) == []


def test_a_throw_into_a_round_that_does_not_exist_is_refused(client, auth_token):
    _, match_id = make_match(client, auth_token)
    response = client.post("/throw/submit", json=make_throw_payload(match_id, "no-such-round"), headers=headers(auth_token))
    assert response.status_code == 409


def test_a_throw_by_someone_not_in_the_match_is_refused(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    for stranger in ("player_3", GHOST_PLAYER_ID):
        body = {**make_throw_payload(match_id, round_id), "player_id": stranger}
        response = client.post("/throw/submit", json=body, headers=headers(auth_token))
        assert response.status_code == 422
        assert "Players" in response.json()["detail"]
    assert match_throws(client, auth_token, match_id) == []


def test_the_ghost_throws_in_its_ghost_match(client, auth_token):
    match = client.post("/match", json={**MATCH_PAYLOAD, "player_2_id": GHOST_PLAYER_ID}, headers=headers(auth_token)).json()
    round_id = throw_round(client, auth_token, match, 1, [5], [0])
    assert [(t["player_id"], t["round_id"]) for t in match_throws(client, auth_token, match["match_id"])] == [
        ("player_1", round_id), (GHOST_PLAYER_ID, round_id),
    ]


def finished_one_round_match(client, auth_token, axes_1, axes_2, ruleset="iatf", **event_options):
    """A one-Round Match in a new Event, thrown as ``axes_1`` v ``axes_2``,
    finished, and open again for editing its scores."""
    event = {**EVENT_PAYLOAD, "ruleset": ruleset, **event_options}
    event_id = client.post("/event", json=event, headers=headers(auth_token)).json()["event_id"]
    match = client.post("/match", json={**MATCH_PAYLOAD, "event_id": event_id, "rounds_per_match": 1},
                        headers=headers(auth_token)).json()
    round_id = throw_round(client, auth_token, match, 1, axes_1, axes_2)
    finished = client.post(f"/match/{match['match_id']}/finish", headers=headers(auth_token))
    assert finished.status_code == 200, finished.text
    open_match(client, auth_token, match["match_id"])
    return match["match_id"], round_id


def winner(client, auth_token, match_id):
    return client.get(f"/match/{match_id}", headers=headers(auth_token)).json()["winner_id"]


def test_submit_throw_to_finished_match_allowed(client, auth_token):
    # Coaches can adjust scoring after a match is finished: here the axes
    # left unthrown when the Round went out of reach
    match_id, round_id = finished_one_round_match(client, auth_token, [5, 5, 5], [0, 0, 0], out_of_reach=True)
    response = client.post("/throw/submit", json={**make_throw_payload(match_id, round_id), "player_id": "player_2", "points": 0},
                           headers=headers(auth_token))
    assert response.status_code == 200


def test_finished_match_winner_recomputed_on_edit(client, auth_token):
    match_id, _ = finished_one_round_match(client, auth_token, [5, 0, 0, 0, 0], [1, 0, 0, 0, 0])
    assert winner(client, auth_token, match_id) == "player_1"

    # A post-finish correction flips the round — winner updates automatically
    p2_zero = next(t for t in match_throws(client, auth_token, match_id) if t["player_id"] == "player_2" and t["points"] == 0)
    assert edit_points(client, auth_token, p2_zero["throw_id"], 5).status_code == 200
    assert winner(client, auth_token, match_id) == "player_2"


def test_delete_throw_recomputes_finished_winner(client, auth_token):
    match_id, _ = finished_one_round_match(client, auth_token, [5, 1, 0, 0, 0], [3, 0, 0, 0, 0])
    assert winner(client, auth_token, match_id) == "player_1"

    winning_throw = next(t for t in match_throws(client, auth_token, match_id) if t["points"] == 5)
    client.delete(f"/throw/{winning_throw['throw_id']}", headers=headers(auth_token))
    assert winner(client, auth_token, match_id) == "player_2"


def test_submit_throw_to_locked_match_by_owner(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    client.post(f"/match/{match_id}/lock", headers=headers(auth_token))
    response = client.post("/throw/submit", json=make_throw_payload(match_id, round_id), headers=headers(auth_token))
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_submit_throw_to_match_locked_by_other(client, auth_token, mongo_client):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    client.post(f"/match/{match_id}/lock", headers=headers(auth_token))
    collection = await mongo_client.get_collection(DB_NAME, "matches")
    await collection.update_one({"match_id": match_id}, {"$set": {"locked_by": "another_user"}})
    response = client.post("/throw/submit", json=make_throw_payload(match_id, round_id), headers=headers(auth_token))
    assert response.status_code == 423


def test_submit_throw_to_finished_event(client, auth_token):
    event_id, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    client.post(f"/event/{event_id}/finish", headers=headers(auth_token))
    response = client.post("/throw/submit", json=make_throw_payload(match_id, round_id), headers=headers(auth_token))
    assert response.status_code == 423


def test_get_throw_by_id(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    throw_id = client.post("/throw/submit", json=make_throw_payload(match_id, round_id), headers=headers(auth_token)).json()["throw_id"]
    response = client.get(f"/throw/{throw_id}", headers=headers(auth_token))
    assert response.status_code == 200
    assert response.json()["throw_id"] == throw_id


def test_search_throws_by_player(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    player_id = "player_2"
    for who in ("player_1", player_id):
        payload = {**make_throw_payload(match_id, round_id), "player_id": who}
        client.post("/throw/submit", json=payload, headers=headers(auth_token))
    response = client.get("/throw/search", params={"match_id": match_id, "player_id": player_id}, headers=headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert [t["player_id"] for t in data] == [player_id]


def test_search_throws_by_match(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    client.post("/throw/submit", json=make_throw_payload(match_id, round_id), headers=headers(auth_token))
    response = client.get("/throw/search", params={"match_id": match_id}, headers=headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert len(data) >= 1
    assert all(t["match_id"] == match_id for t in data)


def test_search_throws_with_no_match_finds_none(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    client.post("/throw/submit", json=make_throw_payload(match_id, round_id), headers=headers(auth_token))
    params = {"match_id": match_id, "player_id": "player-that-never-threw"}
    response = client.get("/throw/search", params=params, headers=headers(auth_token))
    assert (response.status_code, response.json()) == (200, [])


def test_search_throws_needs_a_match_round_or_event(client, auth_token):
    response = client.get("/throw/search", params={"player_id": "player-that-never-threw"}, headers=headers(auth_token))
    assert response.status_code == 400


def test_get_throw_not_found(client, auth_token):
    response = client.get("/throw/nonexistent-throw-id", headers=headers(auth_token))
    assert response.status_code == 404


def test_delete_throw(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    throw_id = client.post("/throw/submit", json=make_throw_payload(match_id, round_id), headers=headers(auth_token)).json()["throw_id"]
    response = client.delete(f"/throw/{throw_id}", headers=headers(auth_token))
    assert response.status_code == 204
    assert client.get(f"/throw/{throw_id}", headers=headers(auth_token)).status_code == 404


def test_delete_throw_not_found(client, auth_token):
    response = client.delete("/throw/nonexistent-throw-id", headers=headers(auth_token))
    assert response.status_code == 404


def test_delete_throw_unauthenticated(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    throw_id = client.post("/throw/submit", json=make_throw_payload(match_id, round_id), headers=headers(auth_token)).json()["throw_id"]
    response = client.delete(f"/throw/{throw_id}")
    assert response.status_code == 401


def test_submit_throw_negative_points(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    response = client.post(
        "/throw/submit",
        json={**make_throw_payload(match_id, round_id), "points": -1},
        headers=headers(auth_token),
    )
    assert response.status_code == 422


def test_submit_throw_player_id_too_long(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    response = client.post(
        "/throw/submit",
        json={**make_throw_payload(match_id, round_id), "player_id": "p" * 65},
        headers=headers(auth_token),
    )
    assert response.status_code == 422


def test_submit_throw_keeps_the_client_minted_throw_id(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    payload = {**make_throw_payload(match_id, round_id), "throw_id": "client-minted-id"}
    response = client.post("/throw/submit", json=payload, headers=headers(auth_token))
    assert response.status_code == 200
    assert response.json()["throw_id"] == "client-minted-id"


def test_a_retried_submit_stores_one_throw(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    payload = {**make_throw_payload(match_id, round_id), "throw_id": "retried-id"}
    first = client.post("/throw/submit", json=payload, headers=headers(auth_token))
    second = client.post("/throw/submit", json=payload, headers=headers(auth_token))
    assert first.json() == second.json() == {"throw_id": "retried-id"}
    throws = client.get(f"/throw/search?match_id={match_id}", headers=headers(auth_token)).json()
    assert [t["throw_id"] for t in throws] == ["retried-id"]


def test_a_throw_id_already_used_in_another_match_is_refused(client, auth_token):
    _, match_a = make_match(client, auth_token)
    _, match_b = make_match(client, auth_token)
    payload_a = {**make_throw_payload(match_a, make_round(client, auth_token, match_a)), "throw_id": "shared-id"}
    payload_b = {**make_throw_payload(match_b, make_round(client, auth_token, match_b)), "throw_id": "shared-id"}
    assert client.post("/throw/submit", json=payload_a, headers=headers(auth_token)).status_code == 200
    assert client.post("/throw/submit", json=payload_b, headers=headers(auth_token)).status_code == 409


def test_submit_throw_without_a_throw_id_gets_one(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    response = client.post("/throw/submit", json=make_throw_payload(match_id, round_id), headers=headers(auth_token))
    assert response.json()["throw_id"]


def test_submit_throw_ignores_client_timestamp(client, auth_token):
    _, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    payload = {**make_throw_payload(match_id, round_id), "timestamp": "2000-01-01T00:00:00"}
    throw_id = client.post("/throw/submit", json=payload, headers=headers(auth_token)).json()["throw_id"]
    throw = client.get(f"/throw/{throw_id}", headers=headers(auth_token)).json()
    assert not throw["timestamp"].startswith("2000-")


# ---------------------------------------------------------------------------
# A Throw's points must be valid for its Match's Ruleset
# ---------------------------------------------------------------------------

def make_casual_match(client, auth_token, ruleset):
    match_id = client.post("/match", json={**MATCH_PAYLOAD, "ruleset": ruleset}, headers=headers(auth_token)).json()["match_id"]
    return match_id, make_round(client, auth_token, match_id)


def submit_points(client, auth_token, match_id, round_id, points, clutch=False, drop=False):
    if clutch:
        # A Clutch is called on a Player's last axe of a Round: throw the axes before it
        thrown = client.get("/throw/search", params={"round_id": round_id, "player_id": THROW_PAYLOAD["player_id"]},
                            headers=headers(auth_token)).json()
        for _ in range(len(thrown), 4):
            submit_points(client, auth_token, match_id, round_id, 0)
    return client.post(
        "/throw/submit",
        json={**make_throw_payload(match_id, round_id), "points": points, "clutch_called": clutch, "is_drop": drop},
        headers=headers(auth_token),
    )


@pytest.mark.parametrize("points", [2, 4, 6])
def test_iatf_rejects_scores_it_has_no_button_for(client, auth_token, points):
    match_id, round_id = make_casual_match(client, auth_token, "iatf")
    response = submit_points(client, auth_token, match_id, round_id, points)
    assert response.status_code == 422
    assert "IATF" in response.json()["detail"]


def test_iatf_rejects_a_7_without_a_called_clutch(client, auth_token):
    match_id, round_id = make_casual_match(client, auth_token, "iatf")
    response = submit_points(client, auth_token, match_id, round_id, 7)
    assert response.status_code == 422
    assert "Clutch" in response.json()["detail"]


@pytest.mark.parametrize("points", [0, 7])
def test_iatf_accepts_a_called_clutch_scoring_0_or_7(client, auth_token, points):
    match_id, round_id = make_casual_match(client, auth_token, "iatf")
    assert submit_points(client, auth_token, match_id, round_id, points, clutch=True).status_code == 200


@pytest.mark.parametrize("points", [1, 3, 5])
def test_iatf_rejects_a_called_clutch_scoring_a_normal_score(client, auth_token, points):
    match_id, round_id = make_casual_match(client, auth_token, "iatf")
    response = submit_points(client, auth_token, match_id, round_id, points, clutch=True)
    assert response.status_code == 422
    assert "Clutch" in response.json()["detail"]


@pytest.mark.parametrize("points", [0, 1, 2, 3, 4, 5])
def test_urban_accepts_0_to_5(client, auth_token, points):
    match_id, round_id = make_casual_match(client, auth_token, "urban")
    assert submit_points(client, auth_token, match_id, round_id, points).status_code == 200


@pytest.mark.parametrize("points", [0, 6, 7])
def test_urban_accepts_a_called_clutch_scoring_0_6_or_7(client, auth_token, points):
    match_id, round_id = make_casual_match(client, auth_token, "urban")
    assert submit_points(client, auth_token, match_id, round_id, points, clutch=True).status_code == 200


def test_urban_rejects_a_called_clutch_scoring_3(client, auth_token):
    match_id, round_id = make_casual_match(client, auth_token, "urban")
    response = submit_points(client, auth_token, match_id, round_id, 3, clutch=True)
    assert response.status_code == 422
    assert "Urban" in response.json()["detail"]


def test_urban_rejects_a_6_without_a_called_clutch(client, auth_token):
    match_id, round_id = make_casual_match(client, auth_token, "urban")
    assert submit_points(client, auth_token, match_id, round_id, 6).status_code == 422


def test_urban_rejects_a_drop(client, auth_token):
    match_id, round_id = make_casual_match(client, auth_token, "urban")
    response = submit_points(client, auth_token, match_id, round_id, 0, drop=True)
    assert response.status_code == 422
    assert "Drop" in response.json()["detail"]


@pytest.mark.parametrize("clutch", [False, True])
def test_iatf_accepts_a_drop_scoring_0(client, auth_token, clutch):
    # The IATF pad keeps Drop in Clutch mode, so a dropped Clutch is a called Clutch scoring 0
    match_id, round_id = make_casual_match(client, auth_token, "iatf")
    assert submit_points(client, auth_token, match_id, round_id, 0, clutch=clutch, drop=True).status_code == 200


def test_an_edit_to_a_finished_match_is_checked_against_its_ruleset(client, auth_token):
    match_id, _ = finished_one_round_match(client, auth_token, [4, 0, 0, 0, 0], [0, 0, 0, 0, 0], ruleset="urban")
    last_axe = match_throws(client, auth_token, match_id)[-1]["throw_id"]
    assert edit_points(client, auth_token, last_axe, 3, clutch=True).status_code == 422
    assert edit_points(client, auth_token, last_axe, 2).status_code == 200


@pytest.mark.asyncio
async def test_a_match_stored_without_a_ruleset_is_checked_as_iatf(client, auth_token, mongo_client):
    match_id, round_id = make_casual_match(client, auth_token, "urban")
    collection = await mongo_client.get_collection(DB_NAME, "matches")
    await collection.update_one({"match_id": match_id}, {"$unset": {"ruleset": ""}})
    assert "ruleset" not in await collection.find_one({"match_id": match_id})
    assert submit_points(client, auth_token, match_id, round_id, 2).status_code == 422
    assert submit_points(client, auth_token, match_id, round_id, 0, drop=True).status_code == 200
    assert submit_points(client, auth_token, match_id, round_id, 6, clutch=True).status_code == 422
    assert submit_points(client, auth_token, match_id, round_id, 7, clutch=True).status_code == 200


def test_iatf_rejects_a_drop_that_scores(client, auth_token):
    match_id, round_id = make_casual_match(client, auth_token, "iatf")
    response = submit_points(client, auth_token, match_id, round_id, 1, drop=True)
    assert response.status_code == 422
    assert "Drop" in response.json()["detail"]


# ---------------------------------------------------------------------------
# Editing a Throw: PUT /throw/{throw_id} replaces its score in one write
# ---------------------------------------------------------------------------

def edit_points(client, auth_token, throw_id, points, clutch=False, drop=False):
    return client.put(
        f"/throw/{throw_id}",
        json={"points": points, "clutch_called": clutch, "is_drop": drop},
        headers=headers(auth_token),
    )


def match_throws(client, auth_token, match_id):
    return client.get(f"/throw/search?match_id={match_id}", headers=headers(auth_token)).json()


def test_an_edit_replaces_the_score_and_keeps_the_throw(client, auth_token):
    match_id, round_id = make_casual_match(client, auth_token, "iatf")
    original = submit_points(client, auth_token, match_id, round_id, 3).json()["throw_id"]

    response = edit_points(client, auth_token, original, 5)

    assert response.status_code == 200
    assert response.json()["throw_id"] == original
    [stored] = match_throws(client, auth_token, match_id)
    assert (stored["throw_id"], stored["points"], stored["round_id"]) == (original, 5, round_id)


def test_an_edit_can_call_a_clutch_on_a_players_last_axe(client, auth_token):
    # The Round is full: the edited Throw is not counted as a sixth axe
    match_id, round_id = make_casual_match(client, auth_token, "iatf")
    ids = [submit_points(client, auth_token, match_id, round_id, 1).json()["throw_id"] for _ in range(5)]

    assert edit_points(client, auth_token, ids[-1], 7, clutch=True).status_code == 200
    stored = {t["throw_id"]: t for t in match_throws(client, auth_token, match_id)}[ids[-1]]
    assert (stored["points"], stored["clutch_called"]) == (7, True)


def test_an_edit_cannot_turn_an_earlier_axe_into_a_clutch(client, auth_token):
    match_id, round_id = make_casual_match(client, auth_token, "iatf")
    ids = [submit_points(client, auth_token, match_id, round_id, 1).json()["throw_id"] for _ in range(5)]

    response = edit_points(client, auth_token, ids[1], 7, clutch=True)

    assert response.status_code == 422
    assert "last axe" in response.json()["detail"]


def test_an_edit_keeps_the_throws_place_in_the_match(client, auth_token):
    match_id, round_id = make_casual_match(client, auth_token, "iatf")
    first = submit_points(client, auth_token, match_id, round_id, 1).json()["throw_id"]
    before = client.get(f"/throw/{first}", headers=headers(auth_token)).json()["timestamp"]
    submit_points(client, auth_token, match_id, round_id, 3)

    edit_points(client, auth_token, first, 5)

    assert client.get(f"/throw/{first}", headers=headers(auth_token)).json()["timestamp"] == before


def test_an_edit_is_checked_against_the_ruleset_like_a_submit(client, auth_token):
    match_id, round_id = make_casual_match(client, auth_token, "iatf")
    throw_id = submit_points(client, auth_token, match_id, round_id, 3).json()["throw_id"]

    assert edit_points(client, auth_token, throw_id, 4).status_code == 422
    assert edit_points(client, auth_token, throw_id, 7).status_code == 422
    assert match_throws(client, auth_token, match_id)[0]["points"] == 3


def test_editing_an_unknown_throw_is_not_found(client, auth_token):
    assert edit_points(client, auth_token, "no-such-throw", 3).status_code == 404


def test_an_edit_after_finish_recomputes_the_winner(client, auth_token):
    match_id, _ = finished_one_round_match(client, auth_token, [5, 0, 0, 0, 0], [3, 0, 0, 0, 0])
    assert winner(client, auth_token, match_id) == "player_1"

    first = next(t for t in match_throws(client, auth_token, match_id) if t["points"] == 5)
    edit_points(client, auth_token, first["throw_id"], 1)

    assert winner(client, auth_token, match_id) == "player_2"


def test_an_edit_in_a_finished_event_is_refused(client, auth_token):
    event_id, match_id = make_match(client, auth_token)
    round_id = make_round(client, auth_token, match_id)
    throw_id = client.post("/throw/submit", json=make_throw_payload(match_id, round_id), headers=headers(auth_token)).json()["throw_id"]
    client.post(f"/event/{event_id}/finish", headers=headers(auth_token))

    assert edit_points(client, auth_token, throw_id, 3).status_code == 423
