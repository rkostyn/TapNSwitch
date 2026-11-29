"""Users as venue accounts: their own floor, events, Checkfront and lane TVs,
plus the admin controls for them."""
import base64
import json
import uuid
from datetime import UTC, datetime

import bcrypt
import pytest
from cryptography.fernet import Fernet

from app.db.mongo import DB_NAME
from app.tests.conftest import _fake_mongo, _fake_redis
from app.tests.test_admin_routes import admin_cookies
from app.tests.test_checkfront_integration import SAMPLE_BOOKING

SECRETS_KEY = Fernet.generate_key().decode()


def _new_account(prefix: str, password: str = "venuepassword") -> dict:
    """A fresh user (venue account) with its own name, so tests never share a floor."""
    name = f"{prefix}-{uuid.uuid4().hex[:8]}"
    doc = {
        "user_id": str(uuid.uuid4()),
        "user_name": name,
        "email": f"{name}@example.com",
        "password_hash": bcrypt.hashpw(password.encode(), bcrypt.gensalt(4)).decode(),
        "created_at": datetime.now(UTC),
        "is_admin": False,
    }
    _fake_mongo._get_or_create(DB_NAME, "users")._docs.append(doc)
    return {"user_id": doc["user_id"], "name": name, "password": password}


def _login(client, account, password=None):
    raw = f"{account['name']}:{password or account['password']}".encode()
    return client.post("/auth/login", json={"credentials": base64.b64encode(raw).decode()})


def _headers(client, account):
    response = _login(client, account)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _event(client, headers, players=("Ann", "Ben", "Cal", "Dee"), **extra):
    body = {"event_name": "Night", "players": list(players), **extra}
    response = client.post("/event", json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture(autouse=True)
def _no_rate_limits():
    """These tests sign in a lot; the per-minute limits are tested elsewhere."""
    for key in [k for k in _fake_redis._counters if k.startswith("rate_limit:")]:
        del _fake_redis._counters[key]


@pytest.fixture
def secrets_key(monkeypatch):
    monkeypatch.setenv("SECRETS_KEY", SECRETS_KEY)


# ---------------------------------------------------------------------------
# Floors and events per account
# ---------------------------------------------------------------------------

def test_each_account_sees_only_its_own_events_and_floor(client):
    baltimore, durham = _new_account("baltimore"), _new_account("durham")
    b, d = _headers(client, baltimore), _headers(client, durham)
    event = _event(client, b)

    assert event["owner"] == baltimore["name"]
    assert event["event_id"] in [e["event_id"] for e in client.get("/event", headers=b).json()]
    assert event["event_id"] not in [e["event_id"] for e in client.get("/event", headers=d).json()]

    # Both floors can use red at once; a group is only placed on its own floor
    assert client.put(f"/event/{event['event_id']}/arenas", json={"arena_ids": ["red"]}, headers=b).status_code == 200
    other = _event(client, d)
    assert client.put(f"/event/{other['event_id']}/arenas", json={"arena_ids": ["red"]}, headers=d).status_code == 200
    assert client.put(f"/event/{event['event_id']}/arenas", json={"arena_ids": ["blue"]}, headers=d).status_code == 404
    durham_board = client.get("/lanes", headers=d).json()
    red = next(a for a in durham_board["arenas"] if a["arena_id"] == "red")
    assert red["group"]["event_id"] == other["event_id"]


# ---------------------------------------------------------------------------
# Admin account controls
# ---------------------------------------------------------------------------

def test_admin_sets_password_and_old_sessions_end(client):
    account = _new_account("pw")
    headers = _headers(client, account)
    response = client.post(f"/admin/users/{account['user_id']}/password",
                           json={"password": "a-new-password"}, cookies=admin_cookies())
    assert response.status_code == 200
    assert _login(client, account).status_code == 401
    assert _login(client, account, "a-new-password").status_code == 200
    assert client.get("/auth/user", headers=headers).status_code == 401


def test_password_must_be_long_enough(client):
    account = _new_account("short")
    response = client.post(f"/admin/users/{account['user_id']}/password",
                           json={"password": "short"}, cookies=admin_cookies())
    assert response.status_code == 422


def test_sign_out_everywhere_ends_every_token(client):
    account = _new_account("signout")
    first, second = _headers(client, account), _headers(client, account)
    assert client.post(f"/admin/users/{account['user_id']}/signout", cookies=admin_cookies()).status_code == 200
    assert client.get("/auth/user", headers=first).status_code == 401
    assert client.post("/auth/refresh", headers=second).status_code == 401
    assert client.get("/auth/user", headers=_headers(client, account)).status_code == 200


def test_disabled_account_cannot_sign_in(client):
    account = _new_account("disabled")
    headers = _headers(client, account)
    flags = f"/admin/users/{account['user_id']}/flags"
    assert client.post(flags, json={"disabled": True}, cookies=admin_cookies()).status_code == 200
    assert _login(client, account).status_code == 401
    assert client.get("/auth/user", headers=headers).status_code == 401
    assert client.post(flags, json={"disabled": False}, cookies=admin_cookies()).status_code == 200
    assert _login(client, account).status_code == 200


def test_admin_cannot_remove_their_own_admin(client):
    response = client.post("/admin/users/admin-user-id-fixed/flags", json={"is_admin": False}, cookies=admin_cookies())
    assert response.status_code == 409


def test_grant_admin(client):
    account = _new_account("promote")
    client.post(f"/admin/users/{account['user_id']}/flags", json={"is_admin": True}, cookies=admin_cookies())
    assert client.get("/auth/user", headers=_headers(client, account)).json()["is_admin"] is True


def test_venue_name_shows_on_the_lane_board(client):
    account = _new_account("named")
    client.post(f"/admin/users/{account['user_id']}/venue",
                json={"venue_name": "Durham Urban Axes"}, cookies=admin_cookies())
    assert client.get("/lanes", headers=_headers(client, account)).json()["venue"] == "Durham Urban Axes"


def test_user_page_shows_controls_but_no_secrets(client, secrets_key):
    account = _new_account("page")
    client.put(f"/admin/users/{account['user_id']}/checkfront", cookies=admin_cookies(),
               json={"api_url": "https://x.checkfront.com/api/3.0", "api_key": "k", "api_secret": "TOPSECRET"})
    page = client.get(f"/admin/users/{account['user_id']}", cookies=admin_cookies())
    assert page.status_code == 200
    assert "Lane TV links" in page.text and "set password" in page.text
    assert "TOPSECRET" not in page.text
    assert "/#/tv/" in page.text


# ---------------------------------------------------------------------------
# Checkfront per account
# ---------------------------------------------------------------------------

def test_checkfront_credentials_are_per_account_and_encrypted(client, secrets_key):
    baltimore, durham = _new_account("cf-balt"), _new_account("cf-durham")
    response = client.put(f"/admin/users/{baltimore['user_id']}/checkfront", cookies=admin_cookies(), json={
        "api_url": "https://baltimore.checkfront.com/api/3.0", "api_key": "key", "api_secret": "secret",
    })
    assert response.status_code == 200
    webhook_key = response.json()["webhook_key"]
    assert webhook_key

    stored = next(d for d in _fake_mongo._get_or_create(DB_NAME, "users")._docs if d["user_id"] == baltimore["user_id"])
    assert stored["checkfront"]["api_secret"] != "secret"
    assert webhook_key not in json.dumps(stored["checkfront"])

    status = client.get("/integrations/checkfront/status", headers=_headers(client, baltimore)).json()
    assert status["configured"] is True and "baltimore" in status["api_url"]
    assert client.get("/integrations/checkfront/status", headers=_headers(client, durham)).json()["configured"] is False
    assert client.post("/integrations/checkfront/sync", headers=_headers(client, durham)).status_code == 503

    # Saving again without a secret keeps it, and keeps the webhook key
    again = client.put(f"/admin/users/{baltimore['user_id']}/checkfront", cookies=admin_cookies(), json={
        "api_url": "https://baltimore.checkfront.com/api/3.0", "api_key": "key2",
    })
    assert again.json()["webhook_key"] is None
    assert client.get("/integrations/checkfront/status", headers=_headers(client, baltimore)).json()["configured"]

    assert client.delete(f"/admin/users/{baltimore['user_id']}/checkfront", cookies=admin_cookies()).status_code == 200
    assert not client.get("/integrations/checkfront/status", headers=_headers(client, baltimore)).json()["configured"]


def test_storing_credentials_needs_a_secrets_key(client, monkeypatch):
    monkeypatch.delenv("SECRETS_KEY", raising=False)
    account = _new_account("nokey")
    response = client.put(f"/admin/users/{account['user_id']}/checkfront", cookies=admin_cookies(),
                          json={"api_url": "https://x.checkfront.com/api/3.0", "api_key": "k", "api_secret": "s"})
    assert response.status_code == 409
    assert "SECRETS_KEY" in response.json()["detail"]


def test_account_webhook_imports_onto_that_account_only(client, secrets_key, monkeypatch):
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", "booking")
    baltimore, durham = _new_account("wh-balt"), _new_account("wh-durham")
    key = client.put(f"/admin/users/{baltimore['user_id']}/checkfront", cookies=admin_cookies(), json={}).json()["webhook_key"]
    url = f"/integrations/checkfront/webhook/{baltimore['user_id']}"

    assert client.post(url, json=SAMPLE_BOOKING, headers={"X-Checkfront-Webhook-Key": "wrong"}).status_code == 401
    assert client.post(f"/integrations/checkfront/webhook/{durham['user_id']}", json=SAMPLE_BOOKING).status_code == 404
    response = client.post(url, json=SAMPLE_BOOKING, headers={"X-Checkfront-Webhook-Key": key})
    assert response.status_code == 200
    event = response.json()
    assert event["owner"] == baltimore["name"]

    params = {"date": event["start_timestamp"][:10]} if event.get("start_timestamp") else {}
    seen = lambda account: [  # noqa: E731
        e["event_id"] for e in client.get("/event", params=params, headers=_headers(client, account)).json()
    ]
    assert event["event_id"] in seen(baltimore)
    assert event["event_id"] not in seen(durham)


def test_environment_credentials_belong_to_the_checkfront_owner(client, monkeypatch):
    account = _new_account("legacy")
    monkeypatch.setenv("CHECKFRONT_API_URL", "https://legacy.checkfront.com/api/3.0")
    monkeypatch.setenv("CHECKFRONT_API_KEY", "key")
    monkeypatch.setenv("CHECKFRONT_API_SECRET", "secret")
    other = _new_account("not-owner")
    monkeypatch.setenv("CHECKFRONT_OWNER", account["name"])
    assert client.get("/integrations/checkfront/status", headers=_headers(client, account)).json()["configured"]
    assert not client.get("/integrations/checkfront/status", headers=_headers(client, other)).json()["configured"]


# ---------------------------------------------------------------------------
# Lane TVs
# ---------------------------------------------------------------------------

def _links(client, headers):
    return {link["lane_id"]: link["lane_uuid"] for link in client.get("/lanes/links", headers=headers).json()}


def test_every_lane_has_a_stable_uuid_per_account(client):
    a, b = _new_account("links-a"), _new_account("links-b")
    ha, hb = _headers(client, a), _headers(client, b)
    links = _links(client, ha)
    assert len(links) == 12 and all(uuid.UUID(v) for v in links.values())
    assert _links(client, ha) == links
    assert set(_links(client, hb).values()).isdisjoint(links.values())


def test_tv_shows_what_its_lanes_ipad_publishes(client):
    a, b = _new_account("tv-a"), _new_account("tv-b")
    ha, hb = _headers(client, a), _headers(client, b)
    red_a, red_b = _links(client, ha)["red-1"], _links(client, hb)["red-1"]

    idle = client.get(f"/tv/{red_a}")
    assert idle.status_code == 200
    assert idle.json()["live"] is None and idle.json()["lane_label"] == "Red · Lane 1"

    snapshot = {"leftName": "Ann", "rightName": "Ben", "match_id": "m1"}
    assert client.put("/tv/lane/red-1", json=snapshot, headers=ha).status_code == 200
    assert client.get(f"/tv/{red_a}").json()["live"]["leftName"] == "Ann"
    assert client.get(f"/tv/{red_b}").json()["live"] is None  # another floor's red lane

    assert client.delete("/tv/lane/red-1", headers=ha).status_code == 204
    assert client.get(f"/tv/{red_a}").json()["live"] is None
    assert client.put("/tv/lane/purple-9", json=snapshot, headers=ha).status_code == 404
    assert client.get(f"/tv/{uuid.uuid4()}").status_code == 404


def test_regenerated_tv_link_retires_the_old_one(client):
    account = _new_account("regen")
    old = _links(client, _headers(client, account))["blue-2"]
    response = client.post(f"/admin/users/{account['user_id']}/lanes/blue-2/regenerate", cookies=admin_cookies())
    assert response.status_code == 200
    new = response.json()["lane_uuid"]
    assert new != old and response.json()["url"].endswith(f"/#/tv/{new}")
    assert client.get(f"/tv/{old}").status_code == 404
    assert client.get(f"/tv/{new}").status_code == 200


async def test_tv_stream_pushes_changes_and_ends_when_the_link_is_regenerated(client, redis_client, monkeypatch):
    from app.routes.display import lane_events

    monkeypatch.setattr("app.routes.display.STREAM_POLL_SECONDS", 0)
    account = _new_account("stream")
    headers = _headers(client, account)
    link = next(item for item in client.get("/lanes/links", headers=headers).json() if item["lane_id"] == "green-1")

    async def never():
        return False

    stream = lane_events(_fake_mongo, redis_client, link, never)
    assert await anext(stream) == "retry: 3000\n\n"
    first = json.loads((await anext(stream))[len("data: "):])
    assert first["lane_id"] == "green-1" and first["live"] is None

    client.put("/tv/lane/green-1", json={"leftName": "Ann"}, headers=headers)
    pushed = json.loads((await anext(stream))[len("data: "):])
    assert pushed["live"] == {"leftName": "Ann"}

    client.post(f"/admin/users/{account['user_id']}/lanes/green-1/regenerate", cookies=admin_cookies())
    assert (await anext(stream)).startswith("event: gone")


def test_tv_stream_route_answers_404_for_unknown_links(client):
    assert client.get(f"/tv/{uuid.uuid4()}/stream").status_code == 404


def test_next_match_on_a_tournament_lane(client):
    account = _new_account("next")
    headers = _headers(client, account)
    event = _event(client, headers, event_type="tournament")
    client.put(f"/event/{event['event_id']}/arenas", json={"arena_ids": ["red"]}, headers=headers)
    matches = client.post(f"/event/{event['event_id']}/swiss/generate", headers=headers).json()
    on_red_2 = [m for m in matches if m["arena_id"] == "red-2"]

    state = client.get("/lanes/red-2/state", headers=headers).json()
    assert state["next"]["match_id"] == on_red_2[0]["match_id"]
    names = {p["player_id"]: p["name"] for p in event["roster"]}
    assert state["next"]["player1"] == names[on_red_2[0]["player_1_id"]]

    # Once that match is opened on a device, the lane's next is the one after it
    client.post(f"/match/{on_red_2[0]['match_id']}/lock", headers=headers)
    assert client.get("/lanes/red-2/state", headers=headers).json()["next"]["match_id"] == on_red_2[1]["match_id"]


def test_everyday_group_shares_its_queue_across_its_lanes(client):
    account = _new_account("shared")
    headers = _headers(client, account)
    event = _event(client, headers)
    client.put(f"/event/{event['event_id']}/arenas", json={"arena_ids": ["white"]}, headers=headers)
    client.post(f"/event/{event['event_id']}/swiss/generate", headers=headers)
    first = client.get("/lanes/white-1/state", headers=headers).json()["next"]
    second = client.get("/lanes/white-2/state", headers=headers).json()["next"]
    assert first and second and first["match_id"] != second["match_id"]
    assert client.get("/lanes/black-1/state", headers=headers).json()["next"] is None


# ---------------------------------------------------------------------------
# Tournament board
# ---------------------------------------------------------------------------

def test_tournament_board_shows_lanes_on_deck_and_live_standings(client):
    account = _new_account("board")
    headers = _headers(client, account)
    event = _event(client, headers, event_type="tournament")
    event_id = event["event_id"]
    client.put(f"/event/{event_id}/arenas", json={"arena_ids": ["blue"]}, headers=headers)
    matches = client.post(f"/event/{event_id}/swiss/generate", headers=headers).json()
    first = next(m for m in matches if m["arena_id"] == "blue-1")
    client.put("/tv/lane/blue-1", json={"match_id": first["match_id"]}, headers=headers)

    board = client.get(f"/event/{event_id}/board")
    assert board.status_code == 200
    data = board.json()
    lanes = {lane["lane_id"]: lane for lane in data["lanes"]}
    assert set(lanes) == {"blue-1", "blue-2"}
    assert lanes["blue-1"]["now"]["match_id"] == first["match_id"]
    assert lanes["blue-1"]["on_deck"]["match_id"] != first["match_id"]
    assert lanes["blue-2"]["now"] is None and lanes["blue-2"]["on_deck"]
    assert data["standings_final"] is False
    assert {row["name"] for row in data["standings"]} == {"Ann", "Ben", "Cal", "Dee"}


def test_tournament_bracket_is_dealt_onto_the_lanes(client):
    account = _new_account("bracket")
    headers = _headers(client, account)
    event = _event(client, headers, players=("Ann", "Ben", "Cal"), event_type="tournament")
    event_id = event["event_id"]
    client.put(f"/event/{event_id}/arenas", json={"arena_ids": ["yellow"]}, headers=headers)
    client.post(f"/event/{event_id}/swiss/generate", headers=headers)
    client.post(f"/event/{event_id}/swiss/scores", headers=headers)
    bracket = client.post(f"/event/{event_id}/bracket/generate", json={}, headers=headers).json()
    playable = [m for m in bracket if not m["is_finished"]]
    assert [m["arena_id"] for m in playable] == ["yellow-1", "yellow-2"][: len(playable)]
