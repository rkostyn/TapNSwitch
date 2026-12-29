"""
Tests for the admin routes.

Admin sessions use a cookie with secure=True, so TestClient (http://) won't
automatically store/replay them.  Instead we seed known tokens directly into
the shared FakeRedisClient and pass them explicitly via `cookies=`.
"""
import base64
import hashlib

import pytest
from pymongo.errors import DuplicateKeyError

from app.tests.conftest import ADMIN_PASSWORD, ADMIN_USERNAME, _fake_redis, seed_admin_session
from app.tests.fakes import FakeCollection
from app.tests.helpers import admin_cookies, admin_sign_in, headers, login, post_admin_sign_in

_LOGOUT_TOKEN = "test-admin-logout-token-fixed"
seed_admin_session(_LOGOUT_TOKEN)


def b64(s: str) -> str:
    return base64.b64encode(s.encode()).decode()


# ---------------------------------------------------------------------------
# Login page
# ---------------------------------------------------------------------------

def test_get_login_page(client):
    response = client.get("/admin/login")
    assert response.status_code == 200
    assert b"login" in response.content.lower()


# ---------------------------------------------------------------------------
# POST /admin/login — error cases (returns 200 with error template)
# ---------------------------------------------------------------------------

def test_post_login_invalid_base64(client):
    response = client.post("/admin/login", data={"credentials": "!!!not-base64!!!"})
    assert response.status_code == 200
    assert b"invalid" in response.content.lower()


def test_post_login_no_colon_in_decoded(client):
    # Valid base64 but no colon separator
    response = client.post("/admin/login", data={"credentials": b64("usernameonly")})
    assert response.status_code == 200
    assert b"invalid" in response.content.lower()


def test_post_login_wrong_password(client):
    response = client.post("/admin/login", data={"credentials": b64(f"{ADMIN_USERNAME}:wrongpassword")})
    assert response.status_code == 200
    assert b"invalid" in response.content.lower()


def test_post_login_non_admin_user(client):
    # "testuser" is pre-seeded in conftest with is_admin=False
    response = client.post("/admin/login", data={"credentials": b64("testuser:testpassword")})
    assert response.status_code == 200
    assert b"invalid" in response.content.lower()


def test_post_login_unknown_user(client):
    response = client.post("/admin/login", data={"credentials": b64("nobody:somepassword")})
    assert response.status_code == 200
    assert b"invalid" in response.content.lower()


# ---------------------------------------------------------------------------
# POST /admin/login — success (check redirect + Set-Cookie header)
# ---------------------------------------------------------------------------

def test_post_login_admin_success(client):
    response = client.post(
        "/admin/login",
        data={"credentials": b64(f"{ADMIN_USERNAME}:{ADMIN_PASSWORD}")},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"].endswith("/admin/")
    assert "admin_session" in response.headers.get("set-cookie", "")


# ---------------------------------------------------------------------------
# GET /admin/ — index
# ---------------------------------------------------------------------------

def test_get_admin_index_unauthenticated(client):
    response = client.get("/admin/", follow_redirects=False)
    assert response.status_code == 302
    assert "login" in response.headers["location"]


def test_get_admin_index_authenticated(client):
    response = client.get("/admin/", cookies=admin_cookies())
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# GET /admin/logout
# ---------------------------------------------------------------------------

def test_get_admin_logout_clears_session(client):
    # Use the dedicated logout token so the main ADMIN_TOKEN is unaffected
    response = client.get(
        "/admin/logout",
        cookies={"admin_session": _LOGOUT_TOKEN},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert "login" in response.headers["location"]
    # The token should now be gone from Redis
    h = hashlib.sha256(_LOGOUT_TOKEN.encode()).hexdigest()
    assert f"auth:admin_token:{h}" not in _fake_redis._store


# ---------------------------------------------------------------------------
# PATCH /admin/{collection}/{doc_id}
# ---------------------------------------------------------------------------

def test_patch_admin_doc_unauthenticated(client, auth_token):
    event_id = client.post("/event", json={"event_name": "Test Event", "players": ["Alice", "Bob"]}, headers=headers(auth_token)).json()["event_id"]
    response = client.patch(f"/admin/events/{event_id}", json={"is_finished": True})
    assert response.status_code == 401


def test_patch_admin_doc_that_a_unique_index_refuses_is_409(client, auth_token, monkeypatch):
    event_id = client.post("/event", json={"event_name": "Reopened", "players": ["Alice", "Bob"]}, headers=headers(auth_token)).json()["event_id"]

    async def refused(self, *args, **kwargs):
        raise DuplicateKeyError("another Event is on that Arena")

    monkeypatch.setattr(FakeCollection, "update_one", refused)
    response = client.patch(f"/admin/events/{event_id}", json={"is_finished": False}, cookies=admin_cookies())
    assert response.status_code == 409


def test_patch_admin_doc_unknown_collection(client):
    response = client.patch("/admin/foobar/some-id", json={"field": "val"}, cookies=admin_cookies())
    assert response.status_code == 404
    assert "unknown collection" in response.json()["detail"].lower()


def test_patch_admin_doc_not_found(client):
    response = client.patch("/admin/events/nonexistent-doc-id", json={"is_finished": True}, cookies=admin_cookies())
    assert response.status_code == 404
    assert "not found" in response.json()["detail"].lower()


def test_patch_admin_doc_empty_body_after_denylist_strip(client, auth_token):
    event_id = client.post("/event", json={"event_name": "Test Event", "players": ["Alice", "Bob"]}, headers=headers(auth_token)).json()["event_id"]
    # Send only denylist fields — should result in 400 after stripping
    response = client.patch(
        f"/admin/events/{event_id}",
        json={"password_hash": "x", "is_admin": True, "_id": "y"},
        cookies=admin_cookies(),
    )
    assert response.status_code == 400


def test_patch_admin_doc_non_allowlisted_field_rejected(client, auth_token):
    event_id = client.post("/event", json={"event_name": "Test Event", "players": ["Alice", "Bob"]}, headers=headers(auth_token)).json()["event_id"]
    # event_id is not in the allowlist for events — should be filtered, leaving empty body → 400
    response = client.patch(
        f"/admin/events/{event_id}",
        json={"event_id": "new-fake-id"},
        cookies=admin_cookies(),
    )
    assert response.status_code == 400


def test_patch_admin_doc_cannot_change_an_events_ruleset(client, auth_token):
    event_id = client.post(
        "/event", json={"event_name": "Test Event", "players": ["Alice", "Bob"], "ruleset": "urban"},
        headers=headers(auth_token),
    ).json()["event_id"]
    response = client.patch(f"/admin/events/{event_id}", json={"ruleset": "iatf"}, cookies=admin_cookies())
    assert response.status_code == 400
    event = client.get(f"/event/{event_id}", headers=headers(auth_token)).json()
    assert event["ruleset"] == "urban"


def test_patch_admin_doc_mixed_strips_non_allowlisted(client, auth_token):
    event_id = client.post("/event", json={"event_name": "Test Event", "players": ["Alice", "Bob"]}, headers=headers(auth_token)).json()["event_id"]
    # is_finished is allowed; event_id is not — only is_finished should be applied
    response = client.patch(
        f"/admin/events/{event_id}",
        json={"is_finished": True, "event_id": "fake-id"},
        cookies=admin_cookies(),
    )
    assert response.status_code == 200
    data = client.get(f"/event/{event_id}", headers=headers(auth_token)).json()
    assert data["is_finished"] is True
    assert data["event_id"] == event_id  # unchanged


def test_patch_admin_doc_success(client, auth_token):
    event_id = client.post("/event", json={"event_name": "Test Event", "players": ["Alice", "Bob"]}, headers=headers(auth_token)).json()["event_id"]
    response = client.patch(
        f"/admin/events/{event_id}",
        json={"is_finished": True},
        cookies=admin_cookies(),
    )
    assert response.status_code == 200
    assert response.json()["updated"] == 1
    # Verify change persisted
    assert client.get(f"/event/{event_id}", headers=headers(auth_token)).json()["is_finished"] is True


def test_patch_admin_doc_strips_id_field(client, auth_token):
    event_id = client.post("/event", json={"event_name": "Test Event", "players": ["Alice", "Bob"]}, headers=headers(auth_token)).json()["event_id"]
    # event_id is the collection's id field — should be stripped, rest applied
    response = client.patch(
        f"/admin/events/{event_id}",
        json={"event_id": "fake-id", "is_finished": True},
        cookies=admin_cookies(),
    )
    assert response.status_code == 200
    # event_id must remain unchanged
    data = client.get(f"/event/{event_id}", headers=headers(auth_token)).json()
    assert data["event_id"] == event_id
    assert data["is_finished"] is True


# ---------------------------------------------------------------------------
# DELETE /admin/{collection}/{doc_id}
# ---------------------------------------------------------------------------

def test_delete_admin_doc_unauthenticated(client, auth_token):
    event_id = client.post("/event", json={"event_name": "Test Event", "players": ["Alice", "Bob"]}, headers=headers(auth_token)).json()["event_id"]
    response = client.delete(f"/admin/events/{event_id}")
    assert response.status_code == 401


def test_delete_admin_doc_unknown_collection(client):
    response = client.delete("/admin/foobar/some-id", cookies=admin_cookies())
    assert response.status_code == 404
    assert "unknown collection" in response.json()["detail"].lower()


def test_delete_admin_doc_not_found(client):
    response = client.delete("/admin/events/nonexistent-doc-id", cookies=admin_cookies())
    assert response.status_code == 404


def test_delete_admin_doc_success(client, auth_token):
    event_id = client.post("/event", json={"event_name": "Test Event", "players": ["Alice", "Bob"]}, headers=headers(auth_token)).json()["event_id"]
    response = client.delete(f"/admin/events/{event_id}", cookies=admin_cookies())
    assert response.status_code == 204
    assert client.get(f"/event/{event_id}", headers=headers(auth_token)).status_code == 404


# ---------------------------------------------------------------------------
# GET /admin/{collection}/{doc_id} — detail page
# ---------------------------------------------------------------------------

def test_get_admin_detail_unauthenticated(client, auth_token):
    event_id = client.post("/event", json={"event_name": "Test Event", "players": ["Alice", "Bob"]}, headers=headers(auth_token)).json()["event_id"]
    response = client.get(f"/admin/events/{event_id}", follow_redirects=False)
    assert response.status_code == 302
    assert "login" in response.headers["location"]


def test_get_admin_detail_unknown_collection(client):
    response = client.get("/admin/foobar/some-id", cookies=admin_cookies())
    assert response.status_code == 404


def test_get_admin_detail_not_found(client):
    response = client.get("/admin/events/nonexistent-doc-id", cookies=admin_cookies())
    assert response.status_code == 404


def test_get_admin_detail_success(client, auth_token):
    event_id = client.post("/event", json={"event_name": "Test Event", "players": ["Alice", "Bob"]}, headers=headers(auth_token)).json()["event_id"]
    response = client.get(f"/admin/events/{event_id}", cookies=admin_cookies())
    assert response.status_code == 200
    assert event_id.encode() in response.content


def test_get_admin_detail_user_excludes_password_hash(client):
    # The admin detail for users must not expose password_hash
    response = client.get("/admin/users/test-user-id-fixed", cookies=admin_cookies())
    assert response.status_code == 200
    assert b"password_hash" not in response.content


# ---------------------------------------------------------------------------
# GET /admin/users/create
# ---------------------------------------------------------------------------

def test_get_create_user_unauthenticated(client):
    response = client.get("/admin/users/create", follow_redirects=False)
    assert response.status_code == 302
    assert "login" in response.headers["location"]


def test_get_create_user_authenticated(client):
    response = client.get("/admin/users/create", cookies=admin_cookies())
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# POST /admin/users/create
# ---------------------------------------------------------------------------

def test_post_create_user_unauthenticated(client):
    response = client.post(
        "/admin/users/create",
        data={"user_name": "newuser", "email": "new@example.com", "password": "secret123"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert "login" in response.headers["location"]


def test_post_create_user_success_redirects(client, no_rate_limits):
    response = client.post(
        "/admin/users/create",
        data={"user_name": "created_user_1", "email": "created1@example.com", "password": "secret123"},
        cookies=admin_cookies(),
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"].endswith("/admin/")
    created = {"name": "created_user_1", "password": "secret123"}
    assert login(client, created).status_code == 200
    # Not an Admin, so the panel refuses them
    assert "admin_session" not in post_admin_sign_in(client, created).cookies


def test_post_create_user_generated_password(client):
    # Omitting password triggers auto-generation; page shows it instead of redirecting
    response = client.post(
        "/admin/users/create",
        data={"user_name": "created_user_2", "email": "created2@example.com"},
        cookies=admin_cookies(),
    )
    assert response.status_code == 200
    assert b"created_user_2" in response.content


def test_post_create_user_as_admin_flag(client, no_rate_limits):
    response = client.post(
        "/admin/users/create",
        data={"user_name": "admin_created", "email": "admincreated@example.com", "password": "secret123", "is_admin": "true"},
        cookies=admin_cookies(),
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert admin_sign_in(client, {"name": "admin_created", "password": "secret123"})


@pytest.mark.parametrize("second", [
    {"user_name": "dup_admin_user", "email": "dupadmin2@example.com"},
    {"user_name": "dup_admin_user2", "email": "dupadmin@example.com"},
], ids=["user name", "email"])
def test_post_create_user_duplicate_shows_error(client, second):
    # Seed the first creation
    client.post(
        "/admin/users/create",
        data={"user_name": "dup_admin_user", "email": "dupadmin@example.com", "password": "secret123"},
        cookies=admin_cookies(),
    )
    # A second User with the same user name or email should render an error on the form page
    response = client.post(
        "/admin/users/create",
        data={**second, "password": "secret123"},
        cookies=admin_cookies(),
    )
    assert response.status_code == 200
    assert b"already exists" in response.content.lower()


# ---------------------------------------------------------------------------
# GET /admin/events/create
# ---------------------------------------------------------------------------

def test_get_create_event_unauthenticated(client):
    response = client.get("/admin/events/create", follow_redirects=False)
    assert response.status_code == 302
    assert "login" in response.headers["location"]


def test_get_create_event_authenticated(client):
    response = client.get("/admin/events/create", cookies=admin_cookies())
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# POST /admin/events/create
# ---------------------------------------------------------------------------

def test_post_create_event_unauthenticated(client):
    response = client.post(
        "/admin/events/create",
        data={"event_name": "Test Event", "players": "Alice, Bob"},
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert "login" in response.headers["location"]


def test_post_create_event_success_redirects(client):
    response = client.post(
        "/admin/events/create",
        data={"event_name": "Test Event", "players": "Alice, Bob"},
        cookies=admin_cookies(),
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"].endswith("/admin/")


def test_post_create_event_with_timestamp(client):
    response = client.post(
        "/admin/events/create",
        data={"event_name": "Test Event", "players": "Alice, Bob", "start_timestamp": "2026-06-01T10:00"},
        cookies=admin_cookies(),
        follow_redirects=False,
    )
    assert response.status_code == 302


def test_post_create_event_invalid_timestamp(client):
    response = client.post(
        "/admin/events/create",
        data={"event_name": "Test Event", "players": "Alice, Bob", "start_timestamp": "not-a-date"},
        cookies=admin_cookies(),
    )
    assert response.status_code == 200
    assert b"invalid" in response.content.lower()


# ---------------------------------------------------------------------------
# POST /admin/create/event  (JSON API used by modal)
# ---------------------------------------------------------------------------

def test_admin_create_event_json_unauthenticated(client):
    response = client.post("/admin/create/event", json={"event_name": "Test Event", "players": ["Alice", "Bob"]})
    assert response.status_code == 401


def test_admin_create_event_json_success(client):
    response = client.post("/admin/create/event", json={"event_name": "Test Event", "players": ["Alice", "Bob"]}, cookies=admin_cookies())
    assert response.status_code == 200
    assert "event_id" in response.json()


# ---------------------------------------------------------------------------
# POST /admin/create/match  (JSON API)
# ---------------------------------------------------------------------------

def test_admin_create_match_json_unauthenticated(client):
    response = client.post(
        "/admin/create/match",
        json={"player_1_id": "p1", "player_2_id": "p2", "sequence": 1},
    )
    assert response.status_code == 401


def test_admin_create_match_json_success(client):
    response = client.post(
        "/admin/create/match",
        json={"player_1_id": "p1", "player_2_id": "p2", "sequence": 1},
        cookies=admin_cookies(),
    )
    assert response.status_code == 200
    assert "match_id" in response.json()


def test_admin_create_match_in_an_event_gets_the_events_ruleset(client, auth_token):
    event_id = client.post(
        "/event", json={"event_name": "Test Event", "players": ["Alice", "Bob"], "ruleset": "urban"},
        headers=headers(auth_token),
    ).json()["event_id"]
    response = client.post(
        "/admin/create/match",
        json={"event_id": event_id, "player_1_id": "p1", "player_2_id": "p2", "sequence": 1, "ruleset": "iatf"},
        cookies=admin_cookies(),
    )
    assert response.status_code == 200
    match = client.get(f"/match/{response.json()['match_id']}", headers=headers(auth_token)).json()
    assert match["ruleset"] == "urban"


# ---------------------------------------------------------------------------
# POST /admin/create/round  (JSON API)
# ---------------------------------------------------------------------------

def test_admin_create_round_json_unauthenticated(client, auth_token):
    match_id = client.post(
        "/match",
        json={"player_1_id": "p1", "player_2_id": "p2", "sequence": 1},
        headers=headers(auth_token),
    ).json()["match_id"]
    response = client.post(
        "/admin/create/round",
        json={"match_id": match_id, "player_1_id": "p1", "player_2_id": "p2", "sequence": 1},
    )
    assert response.status_code == 401


def test_admin_create_round_json_success(client, auth_token):
    match_id = client.post(
        "/match",
        json={"player_1_id": "p1", "player_2_id": "p2", "sequence": 1},
        headers=headers(auth_token),
    ).json()["match_id"]
    response = client.post(
        "/admin/create/round",
        json={"match_id": match_id, "player_1_id": "p1", "player_2_id": "p2", "sequence": 1},
        cookies=admin_cookies(),
    )
    assert response.status_code == 200
    assert "round_id" in response.json()


# ---------------------------------------------------------------------------
# POST /admin/create/throw  (JSON API)
# ---------------------------------------------------------------------------

def _make_match_and_round(client, auth_token):
    match_id = client.post(
        "/match",
        json={"player_1_id": "p1", "player_2_id": "p2", "sequence": 1},
        headers=headers(auth_token),
    ).json()["match_id"]
    round_id = client.post(
        "/round",
        json={"match_id": match_id, "player_1_id": "p1", "player_2_id": "p2", "sequence": 1},
        headers=headers(auth_token),
    ).json()["round_id"]
    return match_id, round_id


def test_admin_create_throw_json_unauthenticated(client, auth_token):
    match_id, round_id = _make_match_and_round(client, auth_token)
    response = client.post(
        "/admin/create/throw",
        json={"match_id": match_id, "round_id": round_id, "player_id": "p1", "points": 3},
    )
    assert response.status_code == 401


def test_admin_create_throw_json_success(client, auth_token):
    match_id, round_id = _make_match_and_round(client, auth_token)
    response = client.post(
        "/admin/create/throw",
        json={"match_id": match_id, "round_id": round_id, "player_id": "p1", "points": 3},
        cookies=admin_cookies(),
    )
    assert response.status_code == 200
    assert "throw_id" in response.json()


def test_admin_create_throw_rejects_a_score_invalid_for_the_ruleset(client, auth_token):
    match_id, round_id = _make_match_and_round(client, auth_token)
    response = client.post(
        "/admin/create/throw",
        json={"match_id": match_id, "round_id": round_id, "player_id": "p1", "points": 2},
        cookies=admin_cookies(),
    )
    assert response.status_code == 422
    assert "IATF" in response.json()["detail"]


# ---------------------------------------------------------------------------
# Players belong to an Event, so the panel has no players collection
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("method", ["PATCH", "DELETE"])
def test_admin_players_is_not_a_collection(client, method):
    response = client.request(method, "/admin/players/some-player-id", json={"player_name": "Alice"}, cookies=admin_cookies())
    assert response.status_code == 404
    assert response.json() == {"detail": "Unknown collection"}


def test_admin_players_has_no_detail_page(client):
    response = client.get("/admin/players/some-player-id", cookies=admin_cookies())
    assert response.status_code == 404
    assert "Unknown collection: players" in response.text


def test_admin_cannot_create_a_player_outside_an_event(client):
    response = client.post("/admin/create/player", json={"player_name": "Alice"}, cookies=admin_cookies())
    assert response.status_code in (404, 405)


def test_admin_index_does_not_list_or_create_players(client):
    page = client.get("/admin/", cookies=admin_cookies()).text
    assert "/admin/players/" not in page
    assert "New Player" not in page
    assert "No players found" not in page


def test_admin_detail_pages_do_not_link_to_player_pages(client, auth_token):
    match_id, round_id = _make_match_and_round(client, auth_token)
    throw_id = client.post(
        "/admin/create/throw",
        json={"match_id": match_id, "round_id": round_id, "player_id": "p1", "points": 3},
        cookies=admin_cookies(),
    ).json()["throw_id"]
    for path in (f"matches/{match_id}", f"rounds/{round_id}", f"throws/{throw_id}"):
        response = client.get(f"/admin/{path}", cookies=admin_cookies())
        assert response.status_code == 200
        assert "p1" in response.text
        assert "/admin/players/" not in response.text


# ---------------------------------------------------------------------------
# Auth dependencies and body validation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["event", "match", "round", "throw"])
def test_admin_create_json_unauthenticated_beats_validation(client, path):
    response = client.post(f"/admin/create/{path}", json={"nonsense": True})
    assert response.status_code == 401
    assert response.json() == {"detail": "Unauthorized"}


@pytest.mark.parametrize("path", ["event", "match", "round", "throw"])
def test_admin_create_json_invalid_body_is_422(client, path):
    response = client.post(f"/admin/create/{path}", json={"nonsense": True}, cookies=admin_cookies())
    assert response.status_code == 422


def test_admin_html_redirects_are_independent_responses(client):
    first = client.get("/admin/", follow_redirects=False)
    second = client.get("/admin/users/create", follow_redirects=False)
    for response in (first, second):
        assert response.status_code == 302
        assert response.headers["location"] == "/admin/login"
        assert "set-cookie" not in response.headers
