"""Deleting an event or match removes its rounds and throws too."""
import pytest

from app.db.mongo import DB_NAME
from app.tests.conftest import _fake_mongo
from app.tests.helpers import account_headers, admin_sign_in, new_account
from app.tests.test_admin_routes import admin_cookies


def _h(token):
    return {"Authorization": f"Bearer {token}"}


def _docs(collection, **match):
    docs = _fake_mongo._get_or_create(DB_NAME, collection)._docs
    return [d for d in docs if all(d.get(k) == v for k, v in match.items())]


def _event_with_play(client, token):
    """An event with two matches, each with a round and a throw. Only the
    first throw carries the event id, so both cascade paths are exercised."""
    event_id = client.post(
        "/event", json={"event_name": "Cascade", "players": ["a", "b", "c", "d"]}, headers=_h(token)
    ).json()["event_id"]
    match_ids = []
    for seq, (p1, p2) in enumerate([("a", "b"), ("c", "d")], start=1):
        match_id = client.post(
            "/match",
            json={"event_id": event_id, "player_1_id": p1, "player_2_id": p2, "sequence": seq},
            headers=_h(token),
        ).json()["match_id"]
        round_id = client.post(
            "/round",
            json={"match_id": match_id, "player_1_id": p1, "player_2_id": p2, "sequence": 1},
            headers=_h(token),
        ).json()["round_id"]
        body = {"player_id": p1, "round_id": round_id, "match_id": match_id, "points": 3}
        if seq == 1:
            body["event_id"] = event_id  # throws may or may not carry the event id
        assert client.post("/throw/submit", json=body, headers=_h(token)).status_code == 200
        match_ids.append(match_id)
    return event_id, match_ids


def _assert_gone(event_id, match_ids):
    assert _docs("events", event_id=event_id) == []
    assert _docs("matches", event_id=event_id) == []
    for match_id in match_ids:
        assert _docs("rounds", match_id=match_id) == []
        assert _docs("throws", match_id=match_id) == []
    assert _docs("throws", event_id=event_id) == []


def test_delete_event_removes_matches_rounds_and_throws(client, auth_token):
    event_id, match_ids = _event_with_play(client, auth_token)
    other_event, other_matches = _event_with_play(client, auth_token)

    assert client.delete(f"/event/{event_id}", headers=_h(auth_token)).status_code == 204

    _assert_gone(event_id, match_ids)
    assert len(_docs("matches", event_id=other_event)) == 2
    assert all(_docs("rounds", match_id=m) and _docs("throws", match_id=m) for m in other_matches)


def test_delete_event_twice_is_404(client, auth_token):
    event_id, _ = _event_with_play(client, auth_token)
    assert client.delete(f"/event/{event_id}", headers=_h(auth_token)).status_code == 204
    assert client.delete(f"/event/{event_id}", headers=_h(auth_token)).status_code == 404


def test_delete_match_removes_its_rounds_and_throws_only(client, auth_token):
    event_id, (doomed, kept) = _event_with_play(client, auth_token)

    assert client.delete(f"/match/{doomed}", headers=_h(auth_token)).status_code == 204

    assert _docs("matches", match_id=doomed) == []
    assert _docs("rounds", match_id=doomed) == []
    assert _docs("throws", match_id=doomed) == []
    assert _docs("matches", match_id=kept)
    assert _docs("rounds", match_id=kept) and _docs("throws", match_id=kept)
    assert _docs("events", event_id=event_id)
    assert client.delete(f"/match/{doomed}", headers=_h(auth_token)).status_code == 404


@pytest.mark.parametrize("collection", ["events", "matches"])
def test_admin_delete_cascades(client, auth_token, collection):
    event_id, match_ids = _event_with_play(client, auth_token)
    if collection == "events":
        response = client.delete(f"/admin/events/{event_id}", cookies=admin_cookies())
        assert response.status_code == 204
        _assert_gone(event_id, match_ids)
    else:
        response = client.delete(f"/admin/matches/{match_ids[0]}", cookies=admin_cookies())
        assert response.status_code == 204
        assert _docs("rounds", match_id=match_ids[0]) == []
        assert _docs("throws", match_id=match_ids[0]) == []
        assert _docs("rounds", match_id=match_ids[1])


def test_admin_delete_unknown_event_is_404(client):
    response = client.delete("/admin/events/no-such-event", cookies=admin_cookies())
    assert response.status_code == 404
    assert response.json() == {"detail": "Document not found"}


def _match_outside_any_event(client, headers):
    """A Casual Match with a Round and a Throw; returns its id."""
    pair = {"player_1_id": "a", "player_2_id": "b", "sequence": 1}
    match_id = client.post("/match", json=pair, headers=headers).json()["match_id"]
    round_id = client.post("/round", json={**pair, "match_id": match_id}, headers=headers).json()["round_id"]
    throw = {"player_id": "a", "round_id": round_id, "match_id": match_id, "points": 3}
    assert client.post("/throw/submit", json=throw, headers=headers).status_code == 200
    return match_id


def test_deleting_a_user_removes_everything_they_own(client):
    leaving, staying = new_account("leaving"), new_account("staying")
    theirs, others = account_headers(client, leaving), account_headers(client, staying)
    token = theirs["Authorization"].removeprefix("Bearer ")
    first, second = _event_with_play(client, token), _event_with_play(client, token)
    casual = _match_outside_any_event(client, theirs)
    kept_event, kept_matches = _event_with_play(client, others["Authorization"].removeprefix("Bearer "))
    kept_casual = _match_outside_any_event(client, others)

    assert client.delete(f"/admin/users/{leaving['user_id']}", cookies=admin_cookies()).status_code == 204

    _assert_gone(*first)
    _assert_gone(*second)
    for collection in ("matches", "rounds", "throws"):
        assert _docs(collection, match_id=casual) == []
    assert client.get(f"/event/{kept_event}", headers=others).status_code == 200
    for match_id in (*kept_matches, kept_casual):
        assert client.get(f"/match/{match_id}", headers=others).status_code == 200
        assert _docs("rounds", match_id=match_id) and _docs("throws", match_id=match_id)


def test_deleting_an_unknown_user_is_404(client):
    response = client.delete("/admin/users/no-such-user", cookies=admin_cookies())
    assert response.status_code == 404


def test_an_admin_cannot_delete_their_own_user(client):
    admin = new_account("self-delete", is_admin=True)
    app_session, admin_session = account_headers(client, admin), admin_sign_in(client, admin)
    event_id, match_ids = _event_with_play(client, app_session["Authorization"].removeprefix("Bearer "))

    response = client.delete(f"/admin/users/{admin['user_id']}", cookies=admin_session)

    assert response.status_code == 409
    assert response.json()["detail"] == "You cannot delete your own User"
    # Both sessions still work, and the Event and its Matches are still there
    assert client.get("/admin/", cookies=admin_session, follow_redirects=False).status_code == 200
    assert client.get(f"/event/{event_id}", headers=app_session).status_code == 200
    for match_id in match_ids:
        assert client.get(f"/match/{match_id}", headers=app_session).status_code == 200


def test_an_admin_can_delete_another_admin(client):
    admin, other = new_account("admin", is_admin=True), new_account("other-admin", is_admin=True)
    response = client.delete(f"/admin/users/{other['user_id']}", cookies=admin_sign_in(client, admin))
    assert response.status_code == 204


# ---------------------------------------------------------------------------
# A delete that fails part way
# ---------------------------------------------------------------------------

class _DatabaseDown(Exception):
    pass


@pytest.fixture
def failing(monkeypatch):
    """``failing("throws")``: from then on, bulk deletes from that collection fail.
    Returns a function that puts it right again."""
    def fail(collection):
        docs = _fake_mongo._get_or_create(DB_NAME, collection)

        async def refuse(filter_query):
            raise _DatabaseDown()

        monkeypatch.setattr(docs, "delete_many", refuse)
        return lambda: monkeypatch.delattr(docs, "delete_many")
    return fail


@pytest.mark.parametrize("collection", ["matches", "rounds", "throws"])
def test_a_user_delete_that_failed_part_way_can_be_run_again(client, failing, collection):
    leaving = new_account("half-gone")
    theirs = account_headers(client, leaving)
    event = _event_with_play(client, theirs["Authorization"].removeprefix("Bearer "))
    casual = _match_outside_any_event(client, theirs)
    url = f"/admin/users/{leaving['user_id']}"

    put_right = failing(collection)
    with pytest.raises(_DatabaseDown):
        client.delete(url, cookies=admin_cookies())
    put_right()

    assert client.delete(url, cookies=admin_cookies()).status_code == 204
    _assert_gone(*event)
    for name in ("matches", "rounds", "throws"):
        assert _docs(name, match_id=casual) == []


@pytest.mark.parametrize("collection", ["rounds", "throws"])
def test_nothing_is_scored_in_an_event_whose_delete_failed_and_it_can_be_run_again(
    client, auth_token, failing, collection,
):
    event_id, match_ids = _event_with_play(client, auth_token)
    put_right = failing(collection)
    with pytest.raises(_DatabaseDown):
        client.delete(f"/event/{event_id}", headers=_h(auth_token))
    put_right()

    pair = {"player_1_id": "a", "player_2_id": "b", "sequence": 2}
    match = client.post("/match", json={**pair, "event_id": event_id}, headers=_h(auth_token))
    round_ = client.post("/round", json={**pair, "match_id": match_ids[0]}, headers=_h(auth_token))
    throw = {"player_id": "a", "round_id": "any-round", "match_id": match_ids[0], "points": 3}
    thrown = client.post("/throw/submit", json=throw, headers=_h(auth_token))
    assert [r.status_code for r in (match, round_, thrown)] == [423, 423, 423]

    assert client.delete(f"/event/{event_id}", headers=_h(auth_token)).status_code == 204
    _assert_gone(event_id, match_ids)


@pytest.mark.parametrize("collection", ["rounds", "throws"])
def test_nothing_is_scored_in_a_match_whose_delete_failed_and_it_can_be_run_again(
    client, auth_token, failing, collection,
):
    match_id = _match_outside_any_event(client, _h(auth_token))
    put_right = failing(collection)
    with pytest.raises(_DatabaseDown):
        client.delete(f"/match/{match_id}", headers=_h(auth_token))
    put_right()

    pair = {"player_1_id": "a", "player_2_id": "b", "sequence": 2}
    round_ = client.post("/round", json={**pair, "match_id": match_id}, headers=_h(auth_token))
    throw = {"player_id": "a", "round_id": "any-round", "match_id": match_id, "points": 3}
    thrown = client.post("/throw/submit", json=throw, headers=_h(auth_token))
    assert [r.status_code for r in (round_, thrown)] == [423, 423]

    assert client.delete(f"/match/{match_id}", headers=_h(auth_token)).status_code == 204
    for name in ("matches", "rounds", "throws"):
        assert _docs(name, match_id=match_id) == []
