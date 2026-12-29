"""Users as venue accounts: their own floor, events, Checkfront and lane TVs,
plus the admin controls for them."""
import asyncio
import json
import uuid
from datetime import timedelta

import pytest

from app.db.mongo import DB_NAME
from app.repositories.user_repository import UserRepository
from app.routes.admin import _delete_user
from app.services.lane_status import snapshot_key
from app.services.lanes import ARENA_LOCK_KEY
from app.tests.checkfront_samples import SAMPLE_BOOKING
from app.tests.conftest import _fake_mongo, _fake_redis
from app.tests.helpers import SECRETS_KEY, account_headers, admin_cookies, login, new_account, tv_snapshot

pytestmark = pytest.mark.usefixtures("no_rate_limits")


def _event(client, headers, players=("Ann", "Ben", "Cal", "Dee"), **extra):
    body = {"event_name": "Night", "players": list(players), **extra}
    response = client.post("/event", json=body, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def secrets_key(monkeypatch):
    monkeypatch.setenv("SECRETS_KEY", SECRETS_KEY)


# ---------------------------------------------------------------------------
# Floors and events per account
# ---------------------------------------------------------------------------

def test_each_account_sees_only_its_own_events_and_floor(client):
    baltimore, durham = new_account("baltimore"), new_account("durham")
    b, d = account_headers(client, baltimore), account_headers(client, durham)
    event = _event(client, b)

    assert event["owner"] == baltimore["user_id"]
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
    account = new_account("pw")
    headers = account_headers(client, account)
    response = client.post(f"/admin/users/{account['user_id']}/password",
                           json={"password": "a-new-password"}, cookies=admin_cookies())
    assert response.status_code == 200
    assert login(client, account).status_code == 401
    assert login(client, account, "a-new-password").status_code == 200
    assert client.get("/auth/user", headers=headers).status_code == 401


def test_password_must_be_long_enough(client):
    account = new_account("short")
    response = client.post(f"/admin/users/{account['user_id']}/password",
                           json={"password": "short"}, cookies=admin_cookies())
    assert response.status_code == 422


def test_sign_out_everywhere_ends_every_token(client):
    account = new_account("signout")
    first, second = account_headers(client, account), account_headers(client, account)
    assert client.post(f"/admin/users/{account['user_id']}/signout", cookies=admin_cookies()).status_code == 200
    assert client.get("/auth/user", headers=first).status_code == 401
    assert client.post("/auth/refresh", headers=second).status_code == 401
    assert client.get("/auth/user", headers=account_headers(client, account)).status_code == 200


def test_disabled_account_cannot_sign_in(client):
    account = new_account("disabled")
    headers = account_headers(client, account)
    flags = f"/admin/users/{account['user_id']}/flags"
    assert client.post(flags, json={"disabled": True}, cookies=admin_cookies()).status_code == 200
    assert login(client, account).status_code == 401
    assert client.get("/auth/user", headers=headers).status_code == 401
    assert client.post(flags, json={"disabled": False}, cookies=admin_cookies()).status_code == 200
    assert login(client, account).status_code == 200


def test_admin_cannot_remove_their_own_admin(client):
    response = client.post("/admin/users/admin-user-id-fixed/flags", json={"is_admin": False}, cookies=admin_cookies())
    assert response.status_code == 409


def test_grant_admin(client):
    account = new_account("promote")
    client.post(f"/admin/users/{account['user_id']}/flags", json={"is_admin": True}, cookies=admin_cookies())
    assert client.get("/auth/user", headers=account_headers(client, account)).json()["is_admin"] is True


def test_venue_name_shows_on_the_lane_board(client):
    account = new_account("named")
    client.post(f"/admin/users/{account['user_id']}/venue",
                json={"venue_name": "Durham Urban Axes"}, cookies=admin_cookies())
    assert client.get("/lanes", headers=account_headers(client, account)).json()["venue"] == "Durham Urban Axes"


def test_user_page_shows_controls_but_no_secrets(client, secrets_key):
    account = new_account("page")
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
    baltimore, durham = new_account("cf-balt"), new_account("cf-durham")
    response = client.put(f"/admin/users/{baltimore['user_id']}/checkfront", cookies=admin_cookies(), json={
        "api_url": "https://baltimore.checkfront.com/api/3.0", "api_key": "key", "api_secret": "secret",
    })
    assert response.status_code == 200
    webhook_key = response.json()["webhook_key"]
    assert webhook_key

    stored = next(d for d in _fake_mongo._get_or_create(DB_NAME, "users")._docs if d["user_id"] == baltimore["user_id"])
    assert stored["checkfront"]["api_secret"] != "secret"
    assert webhook_key not in json.dumps(stored["checkfront"])

    status = client.get("/integrations/checkfront/status", headers=account_headers(client, baltimore)).json()
    assert status["configured"] is True and "baltimore" in status["api_url"]
    assert client.get("/integrations/checkfront/status", headers=account_headers(client, durham)).json()["configured"] is False
    assert client.post("/integrations/checkfront/sync", headers=account_headers(client, durham)).status_code == 503

    # Saving again without a secret keeps it, and keeps the webhook key
    again = client.put(f"/admin/users/{baltimore['user_id']}/checkfront", cookies=admin_cookies(), json={
        "api_url": "https://baltimore.checkfront.com/api/3.0", "api_key": "key2",
    })
    assert again.json()["webhook_key"] is None
    assert client.get("/integrations/checkfront/status", headers=account_headers(client, baltimore)).json()["configured"]

    assert client.delete(f"/admin/users/{baltimore['user_id']}/checkfront", cookies=admin_cookies()).status_code == 200
    assert not client.get("/integrations/checkfront/status", headers=account_headers(client, baltimore)).json()["configured"]


def test_storing_credentials_needs_a_secrets_key(client, monkeypatch):
    monkeypatch.delenv("SECRETS_KEY", raising=False)
    account = new_account("nokey")
    response = client.put(f"/admin/users/{account['user_id']}/checkfront", cookies=admin_cookies(),
                          json={"api_url": "https://x.checkfront.com/api/3.0", "api_key": "k", "api_secret": "s"})
    assert response.status_code == 409
    assert "SECRETS_KEY" in response.json()["detail"]


def test_account_webhook_imports_onto_that_account_only(client, secrets_key, monkeypatch):
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", "booking")
    baltimore, durham = new_account("wh-balt"), new_account("wh-durham")
    key = client.put(f"/admin/users/{baltimore['user_id']}/checkfront", cookies=admin_cookies(), json={}).json()["webhook_key"]
    url = f"/integrations/checkfront/webhook/{baltimore['user_id']}"

    assert client.post(url, json=SAMPLE_BOOKING, headers={"X-Checkfront-Webhook-Key": "wrong"}).status_code == 401
    assert client.post(f"/integrations/checkfront/webhook/{durham['user_id']}", json=SAMPLE_BOOKING).status_code == 404
    response = client.post(url, json=SAMPLE_BOOKING, headers={"X-Checkfront-Webhook-Key": key})
    assert response.status_code == 200
    event = response.json()
    assert event["owner"] == baltimore["user_id"]

    params = {"date": event["start_timestamp"][:10]} if event.get("start_timestamp") else {}
    seen = lambda account: [  # noqa: E731
        e["event_id"] for e in client.get("/event", params=params, headers=account_headers(client, account)).json()
    ]
    assert event["event_id"] in seen(baltimore)
    assert event["event_id"] not in seen(durham)


@pytest.mark.parametrize("group_mode", ["booking", "session"])
def test_booking_event_takes_the_owners_default_ruleset(client, secrets_key, monkeypatch, group_mode):
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", group_mode)
    account = new_account(f"wh-urban-{group_mode}")
    headers = account_headers(client, account)
    client.put("/account", json={"default_ruleset": "urban"}, headers=headers)
    key = client.put(f"/admin/users/{account['user_id']}/checkfront", cookies=admin_cookies(), json={}).json()["webhook_key"]

    response = client.post(f"/integrations/checkfront/webhook/{account['user_id']}", json=SAMPLE_BOOKING,
                           headers={"X-Checkfront-Webhook-Key": key})
    assert response.status_code == 200, response.text
    assert response.json()["ruleset"] == "urban"


@pytest.mark.parametrize("group_mode", ["booking", "session"])
@pytest.mark.parametrize("removed", ["already", "still under way"])
def test_a_booking_arriving_while_its_user_is_deleted_leaves_no_event(
    client, secrets_key, monkeypatch, redis_client, group_mode, removed,
):
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", group_mode)
    account = new_account("wh-leaving")
    user_id = account["user_id"]
    key = client.put(f"/admin/users/{user_id}/checkfront", cookies=admin_cookies(), json={}).json()["webhook_key"]
    events = _fake_mongo._get_or_create(DB_NAME, "events")
    insert = events.insert_one

    async def insert_after_the_delete_looked_for_events(doc):
        if removed == "already":
            assert await _delete_user(_fake_mongo, redis_client, user_id)
        else:
            await UserRepository(_fake_mongo).update_fields(user_id, {"disabled": True})
        return await insert(doc)

    monkeypatch.setattr(events, "insert_one", insert_after_the_delete_looked_for_events)
    response = client.post(f"/integrations/checkfront/webhook/{user_id}", json=SAMPLE_BOOKING,
                           headers={"X-Checkfront-Webhook-Key": key})

    assert response.status_code == 202, response.text
    assert [doc for doc in events._docs if doc["owner"] == user_id] == []


def test_environment_credentials_connect_no_venue(client, monkeypatch):
    account = new_account("env-creds")
    monkeypatch.setenv("CHECKFRONT_OWNER", account["name"])
    monkeypatch.setenv("CHECKFRONT_API_URL", "https://env.checkfront.com/api/3.0")
    monkeypatch.setenv("CHECKFRONT_API_KEY", "key")
    monkeypatch.setenv("CHECKFRONT_API_SECRET", "secret")
    monkeypatch.setenv("CHECKFRONT_WEBHOOK_SECRET", "test-secret")
    auth = account_headers(client, account)

    for path in ("/integrations/checkfront/status", "/integrations/booking/status", "/account/checkfront"):
        assert client.get(path, headers=auth).json()["configured"] is False, path
    assert client.post("/integrations/booking/sync", headers=auth).status_code == 503
    webhook = client.post(f"/integrations/checkfront/webhook/{account['user_id']}", json=SAMPLE_BOOKING,
                          headers={"X-Checkfront-Webhook-Key": "test-secret"})
    assert webhook.status_code == 404


def test_settings_do_not_mention_environment_credentials(client, secrets_key):
    auth = account_headers(client, new_account("no-env"))
    client.put("/account/checkfront", headers=auth, json={
        "api_url": "https://x.checkfront.com/api/3.0", "api_key": "key", "api_secret": "secret",
    })
    for path in ("/account/checkfront", "/account/booking"):
        settings = client.get(path, headers=auth).json()
        assert settings["configured"] is True, path
        assert "from_env" not in settings, path


# ---------------------------------------------------------------------------
# Lane TVs
# ---------------------------------------------------------------------------

def _links(client, headers):
    floor = client.get("/floor", headers=headers).json()
    return {lane["lane_id"]: lane["lane_uuid"] for arena in floor["arenas"] for lane in arena["lanes"]}


def test_every_lane_has_a_stable_uuid_per_account(client):
    a, b = new_account("links-a"), new_account("links-b")
    ha, hb = account_headers(client, a), account_headers(client, b)
    links = _links(client, ha)
    assert len(links) == 12 and all(uuid.UUID(v) for v in links.values())
    assert _links(client, ha) == links
    assert set(_links(client, hb).values()).isdisjoint(links.values())


def test_tv_shows_what_its_lanes_ipad_publishes(client):
    a, b = new_account("tv-a"), new_account("tv-b")
    ha, hb = account_headers(client, a), account_headers(client, b)
    red_a, red_b = _links(client, ha)["red-1"], _links(client, hb)["red-1"]

    idle = client.get(f"/tv/{red_a}")
    assert idle.status_code == 200
    assert idle.json()["live"] is None and idle.json()["lane_label"] == "Red · Lane 1"

    snapshot = tv_snapshot("m1")
    assert client.put("/tv/lane/red-1", json=snapshot, headers=ha).status_code == 200
    assert client.get(f"/tv/{red_a}").json()["live"]["leftName"] == "Ann"
    assert client.get(f"/tv/{red_b}").json()["live"] is None  # another floor's red lane

    assert client.delete("/tv/lane/red-1", headers=ha).status_code == 204
    assert client.get(f"/tv/{red_a}").json()["live"] is None
    assert client.put("/tv/lane/purple-9", json=snapshot, headers=ha).status_code == 404
    assert client.get(f"/tv/{uuid.uuid4()}").status_code == 404


def test_regenerated_tv_link_retires_the_old_one(client):
    account = new_account("regen")
    old = _links(client, account_headers(client, account))["blue-2"]
    response = client.post(f"/admin/users/{account['user_id']}/lanes/blue-2/regenerate", cookies=admin_cookies())
    assert response.status_code == 200
    new = response.json()["lane_uuid"]
    assert new != old and response.json()["url"].endswith(f"/#/tv/{new}")
    assert client.get(f"/tv/{old}").status_code == 404
    assert client.get(f"/tv/{new}").status_code == 200


async def test_tv_stream_pushes_changes_and_ends_when_the_link_is_regenerated(client, redis_client, monkeypatch):
    from app.routes.display import lane_events

    monkeypatch.setattr("app.routes.display.STREAM_POLL_SECONDS", 0)
    monkeypatch.setattr("app.routes.display.RESOLVE_RETRY_SECONDS", (0, 0, 0))
    account = new_account("stream")
    headers = account_headers(client, account)
    link = {"lane_uuid": _links(client, headers)["green-1"], "lane_id": "green-1", "owner": account["user_id"]}

    async def never():
        return False

    stream = lane_events(_fake_mongo, redis_client, link, never)
    assert await anext(stream) == "retry: 3000\n\n"
    first = json.loads((await anext(stream))[len("data: "):])
    assert first["lane_id"] == "green-1" and first["live"] is None

    client.put("/tv/lane/green-1", json=tv_snapshot(), headers=headers)
    pushed = json.loads((await anext(stream))[len("data: "):])
    assert pushed["live"]["leftName"] == "Ann" and pushed["live"]["scored_at"]

    client.post(f"/admin/users/{account['user_id']}/lanes/green-1/regenerate", cookies=admin_cookies())
    assert (await anext(stream)).startswith("event: gone")


async def test_tv_stream_rides_out_a_momentary_failed_lookup(client, redis_client, monkeypatch):
    from app.routes.display import lane_events

    monkeypatch.setattr("app.routes.display.STREAM_POLL_SECONDS", 0)
    monkeypatch.setattr("app.routes.display.RESOLVE_RETRY_SECONDS", (0.05, 0.05, 0.05))
    account = new_account("stream-blip")
    headers = account_headers(client, account)
    link = {"lane_uuid": _links(client, headers)["green-1"], "lane_id": "green-1", "owner": account["user_id"]}

    async def never():
        return False

    stream = lane_events(_fake_mongo, redis_client, link, never)
    await anext(stream), await anext(stream)  # retry hint, first state

    # The link is missing for a lookup, then back before the stream retries
    links = await _fake_mongo.get_collection(DB_NAME, "lane_links")
    doc = await links.find_one({"lane_uuid": link["lane_uuid"]}, {"_id": 0})
    await links.delete_one({"lane_uuid": link["lane_uuid"]})
    client.put("/tv/lane/green-1", json=tv_snapshot(), headers=headers)
    pending = asyncio.create_task(anext(stream))
    await asyncio.sleep(0.01)
    await links.insert_one(doc)

    event = await pending
    assert event.startswith("data: ") and json.loads(event[len("data: "):])["live"]["leftName"] == "Ann"


def _slow_mongo(monkeypatch):
    """Every fake Mongo write hands control back to the event loop, as real I/O
    does, so a TV can look its link up while a Floor edit is half done."""
    from app.tests.fakes import FakeCollection

    for name in ("insert_one", "insert_many", "update_one", "delete_one", "delete_many"):
        original = getattr(FakeCollection, name)

        async def slow(self, *args, _original=original, **kwargs):
            await asyncio.sleep(0)
            return await _original(self, *args, **kwargs)

        monkeypatch.setattr(FakeCollection, name, slow)


async def test_editing_the_floor_keeps_every_kept_lanes_tv_link(client, monkeypatch):
    from app.services.floors import resolve_lane, update_arena

    account = new_account("floor-edit")
    links = _links(client, account_headers(client, account))
    _slow_mongo(monkeypatch)

    lost: set[str] = set()
    editing = asyncio.create_task(update_arena(_fake_mongo, account["user_id"], "red", "Ruby", None))
    while not editing.done():
        for lane_id, lane_uuid in links.items():
            if not await resolve_lane(_fake_mongo, lane_uuid):
                lost.add(lane_id)
        await asyncio.sleep(0)
    await editing

    assert lost == set()
    assert _links(client, account_headers(client, account)) == links


def test_tv_stream_route_answers_404_for_unknown_links(client):
    assert client.get(f"/tv/{uuid.uuid4()}/stream").status_code == 404


def _round_robin(client, headers, event_id):
    """A full schedule up front, so each lane has a queue (swiss pairs a round at a time)."""
    config = {"swiss_matches_per_player": 2, "swiss_rounds_per_match": 2, "pairing_style": "round_robin"}
    assert client.put(f"/event/{event_id}/swiss-config", json=config, headers=headers).status_code == 200


def test_next_match_on_a_tournament_lane(client):
    account = new_account("next")
    headers = account_headers(client, account)
    event = _event(client, headers, event_type="tournament")
    _round_robin(client, headers, event["event_id"])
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
    account = new_account("shared")
    headers = account_headers(client, account)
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
    account = new_account("board")
    headers = account_headers(client, account)
    event = _event(client, headers, event_type="tournament")
    event_id = event["event_id"]
    _round_robin(client, headers, event_id)
    client.put(f"/event/{event_id}/arenas", json={"arena_ids": ["blue"]}, headers=headers)
    matches = client.post(f"/event/{event_id}/swiss/generate", headers=headers).json()
    first = next(m for m in matches if m["arena_id"] == "blue-1")
    client.put("/tv/lane/blue-1", json=tv_snapshot(first["match_id"]), headers=headers)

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


@pytest.fixture
def two_lanes(client):
    """An Event on Blue with a Match open and published on each Lane:
    (user, headers, event_id, {lane_id: match_id})."""
    account = new_account("now")
    headers = account_headers(client, account)
    event_id = _event(client, headers, arena_ids=["blue"])["event_id"]
    matches = client.post(f"/event/{event_id}/swiss/generate", headers=headers).json()
    opened = {}
    for lane in ("blue-1", "blue-2"):
        opened[lane] = next(m["match_id"] for m in matches if m["arena_id"] == lane)
        assert client.post(f"/match/{opened[lane]}/lock", headers=headers).status_code == 200
        assert client.put(f"/tv/lane/{lane}", json=tv_snapshot(opened[lane]), headers=headers).status_code == 200
    return account, headers, event_id, opened


def _now(client, event_id):
    board = client.get(f"/event/{event_id}/board").json()
    return {lane["lane_id"]: lane["now"] and lane["now"]["match_id"] for lane in board["lanes"]}


def test_the_board_and_the_lane_tv_drop_an_idle_match_together(client, two_lanes):
    account, headers, event_id, opened = two_lanes
    assert _now(client, event_id) == opened

    key = snapshot_key(account["user_id"], "blue-1")
    stored = json.loads(_fake_redis._store[key])
    _fake_redis._store[key] = json.dumps({**stored, "scored_at": stored["scored_at"] - 90 * 60})

    # Still open on its Client, but without a score for longer than the timeout
    assert client.get("/lanes/blue-1/state", headers=headers).json()["live"] is None
    assert _now(client, event_id) == {"blue-1": None, "blue-2": opened["blue-2"]}

    scored = tv_snapshot(opened["blue-1"], leftScores=[{"value": 5, "drop": False}] + [None] * 4)
    client.put("/tv/lane/blue-1", json=scored, headers=headers)
    assert _now(client, event_id) == opened


def test_an_open_match_with_nothing_published_is_now_until_the_timeout(client, two_lanes):
    _, headers, event_id, opened = two_lanes
    client.delete("/tv/lane/blue-1", headers=headers)
    assert _now(client, event_id) == opened

    stored = next(d for d in _fake_mongo._get_or_create(DB_NAME, "matches")._docs if d["match_id"] == opened["blue-1"])
    stored["locked_at"] -= timedelta(minutes=90)
    assert _now(client, event_id)["blue-1"] is None
    client.put("/account", json={"tv_idle_minutes": 0}, headers=headers)  # never times out
    assert _now(client, event_id) == opened


def test_a_match_is_now_only_on_the_lane_it_was_dealt_to(client, two_lanes):
    _, headers, event_id, opened = two_lanes
    # A stale Client publishes the Match dealt to blue-1 on blue-2 as well
    client.put("/tv/lane/blue-2", json=tv_snapshot(opened["blue-1"]), headers=headers)
    assert _now(client, event_id) == opened

    client.post(f"/match/{opened['blue-2']}/unlock", headers=headers)
    assert _now(client, event_id) == {"blue-1": opened["blue-1"], "blue-2": None}


def test_tournament_bracket_is_dealt_onto_the_lanes(client):
    account = new_account("bracket")
    headers = account_headers(client, account)
    event = _event(client, headers, players=("Ann", "Ben", "Cal"), event_type="tournament")
    event_id = event["event_id"]
    client.put(f"/event/{event_id}/arenas", json={"arena_ids": ["yellow"]}, headers=headers)
    client.post(f"/event/{event_id}/swiss/generate", headers=headers)
    go_ahead = {"params": {"force": True}, "headers": headers}  # with every Match unfinished
    client.post(f"/event/{event_id}/swiss/scores", **go_ahead)
    bracket = client.post(f"/event/{event_id}/bracket/generate", json={}, **go_ahead).json()
    playable = [m for m in bracket if not m["is_finished"]]
    assert playable and all(m["arena_id"] in {"yellow-1", "yellow-2"} for m in playable)


# ---------------------------------------------------------------------------
# Events are locked to their account
# ---------------------------------------------------------------------------

def test_another_account_cannot_see_or_change_an_event(client):
    owner, other = new_account("lock-owner"), new_account("lock-other")
    mine, theirs = account_headers(client, owner), account_headers(client, other)
    event = _event(client, mine)
    event_id = event["event_id"]
    match = client.post(f"/event/{event_id}/swiss/generate", headers=mine).json()[0]
    round_ = client.post("/round", json={k: match[k] for k in ("match_id", "player_1_id", "player_2_id")} | {"sequence": 1},
                         headers=mine).json()
    throw = {"player_id": match["player_1_id"], "round_id": round_["round_id"], "match_id": match["match_id"],
             "event_id": event_id, "points": 3}
    throw_id = client.post("/throw/submit", json=throw, headers=mine).json()["throw_id"]
    player = event["roster"][0]["player_id"]

    attempts = [
        client.get(f"/event/{event_id}", headers=theirs),
        client.get(f"/event/{event_id}/standings", headers=theirs),
        client.post(f"/event/{event_id}/player", json={"player_name": "Zed"}, headers=theirs),
        client.patch(f"/event/{event_id}/player/{player}", json={"player_name": "Zed"}, headers=theirs),
        client.post(f"/event/{event_id}/finish", headers=theirs),
        client.delete(f"/event/{event_id}", headers=theirs),
        client.get(f"/match/event/{event_id}", headers=theirs),
        client.get(f"/match/{match['match_id']}", headers=theirs),
        client.post(f"/match/{match['match_id']}/lock", headers=theirs),
        client.post(f"/match/{match['match_id']}/finish", headers=theirs),
        client.post("/match", json={"event_id": event_id, "player_1_id": "a", "player_2_id": "b", "sequence": 9}, headers=theirs),
        client.get(f"/round/match/{match['match_id']}", headers=theirs),
        client.get(f"/round/{round_['round_id']}", headers=theirs),
        client.post("/round", json={k: match[k] for k in ("match_id", "player_1_id", "player_2_id")} | {"sequence": 2},
                    headers=theirs),
        client.post("/throw/submit", json=throw, headers=theirs),
        client.get("/throw/search", params={"event_id": event_id}, headers=theirs),
        client.get("/throw/search", params={"match_id": match["match_id"]}, headers=theirs),
        client.get(f"/throw/{throw_id}", headers=theirs),
        client.delete(f"/throw/{throw_id}", headers=theirs),
        client.put(f"/event/{event_id}/arenas", json={"arena_ids": ["red"]}, headers=theirs),
    ]
    assert [r.status_code for r in attempts] == [404] * len(attempts)
    # Nothing changed, and the owner still sees it all
    assert client.get(f"/event/{event_id}", headers=mine).json()["players"] == event["players"]
    assert client.get(f"/throw/{throw_id}", headers=mine).status_code == 200
    assert len(client.get("/throw/search", params={"event_id": event_id}, headers=mine).json()) == 1
    # Private reads need a token; the board stays public
    assert client.get(f"/event/{event_id}").status_code in (401, 403)
    assert client.get(f"/event/{event_id}/board").status_code == 200


def test_a_throw_cannot_be_filed_under_another_event(client):
    owner, other = new_account("file-owner"), new_account("file-other")
    mine, theirs = account_headers(client, owner), account_headers(client, other)
    their_event = _event(client, theirs)
    match = client.post(f"/event/{_event(client, mine)['event_id']}/swiss/generate", headers=mine).json()[0]
    round_id = client.post("/round", json={k: match[k] for k in ("match_id", "player_1_id", "player_2_id")} | {"sequence": 1},
                           headers=mine).json()["round_id"]
    throw = {"player_id": match["player_1_id"], "round_id": round_id, "match_id": match["match_id"],
             "event_id": their_event["event_id"], "points": 5}
    throw_id = client.post("/throw/submit", json=throw, headers=mine).json()["throw_id"]
    assert client.get(f"/throw/{throw_id}", headers=mine).json()["event_id"] == match["event_id"]


def test_a_match_outside_any_event_belongs_to_its_creator(client):
    owner, other = new_account("solo-owner"), new_account("solo-other")
    body = {"player_1_id": "a", "player_2_id": "b", "sequence": 1}
    match_id = client.post("/match", json=body, headers=account_headers(client, owner)).json()["match_id"]
    assert client.get(f"/match/{match_id}", headers=account_headers(client, owner)).status_code == 200
    assert client.get(f"/match/{match_id}", headers=account_headers(client, other)).status_code == 404


# ---------------------------------------------------------------------------
# Users are ids: renaming keeps sessions, events and lanes
# ---------------------------------------------------------------------------

def test_renaming_a_user_keeps_sessions_events_and_lanes(client):
    account = new_account("rename")
    headers = account_headers(client, account)
    event = _event(client, headers)
    links = _links(client, headers)

    new_name = f"renamed-{uuid.uuid4().hex[:6]}"
    response = client.patch(f"/admin/users/{account['user_id']}", json={"user_name": new_name}, cookies=admin_cookies())
    assert response.status_code == 200

    assert client.get("/auth/user", headers=headers).json()["user_name"] == new_name
    assert event["event_id"] in [e["event_id"] for e in client.get("/event", headers=headers).json()]
    assert _links(client, headers) == links
    assert login(client, {**account, "name": new_name}).status_code == 200


def test_renaming_to_a_taken_name_is_refused(client):
    first, second = new_account("taken-a"), new_account("taken-b")
    response = client.patch(f"/admin/users/{second['user_id']}", json={"user_name": first["name"]}, cookies=admin_cookies())
    assert response.status_code == 409


async def test_startup_moves_owners_from_names_to_ids(monkeypatch):
    from app.bootstrap.migrate_owners import migrate_owners
    from app.tests.fakes import FakeMongoClient

    mongo = FakeMongoClient()
    users = await mongo.get_collection(DB_NAME, "users")
    await users.insert_one({"user_id": "id-b", "user_name": "baltimore"})
    await users.insert_one({"user_id": "id-d", "user_name": "durham"})
    # Imports are created_by "checkfront", which must not be taken for this User
    await users.insert_one({"user_id": "id-c", "user_name": "checkfront"})
    events = await mongo.get_collection(DB_NAME, "events")
    for doc in (
        {"event_id": "manual", "created_by": "durham", "source": "manual"},
        {"event_id": "imported", "created_by": "checkfront", "source": "checkfront"},
        {"event_id": "named", "owner": "baltimore", "created_by": "x"},
        {"event_id": "done", "owner": "id-d", "created_by": "x"},
        {"event_id": "orphan", "created_by": "nobody", "source": "manual"},
    ):
        await events.insert_one(doc)
    links = await mongo.get_collection(DB_NAME, "lane_links")
    await links.insert_one({"lane_uuid": "u1", "owner": "baltimore", "lane_id": "red-1"})
    monkeypatch.setenv("CHECKFRONT_OWNER", "baltimore")

    await migrate_owners(mongo)
    await migrate_owners(mongo)  # idempotent

    owners = {d["event_id"]: d.get("owner") for d in events._docs}
    assert owners == {"manual": "id-d", "imported": None, "named": "id-b", "done": "id-d", "orphan": None}
    assert links._docs[0]["owner"] == "id-b"


# ---------------------------------------------------------------------------
# Each account edits its own floor
# ---------------------------------------------------------------------------

def test_an_account_adds_and_removes_arenas_and_lanes(client):
    account, other = new_account("floor"), new_account("floor-other")
    headers = account_headers(client, account)

    floor = client.post("/floor/arenas", json={"name": "Axe Pit", "color": "#fde047", "lanes": 3}, headers=headers).json()
    pit = next(a for a in floor["arenas"] if a["name"] == "Axe Pit")
    assert pit["arena_id"] == "axe-pit" and pit["text_color"] == "#111827"
    assert [lane["lane_id"] for lane in pit["lanes"]] == ["axe-pit-1", "axe-pit-2", "axe-pit-3"]
    assert all(uuid.UUID(lane["lane_uuid"]) for lane in pit["lanes"])

    floor = client.delete("/floor/lanes/axe-pit-2", headers=headers).json()
    pit = next(a for a in floor["arenas"] if a["arena_id"] == "axe-pit")
    assert [(lane["lane_id"], lane["label"]) for lane in pit["lanes"]] == [("axe-pit-1", "Lane 1"), ("axe-pit-3", "Lane 2")]
    floor = client.post("/floor/arenas/axe-pit/lanes", headers=headers).json()
    assert [lane["lane_id"] for lane in next(a for a in floor["arenas"] if a["arena_id"] == "axe-pit")["lanes"]] == [
        "axe-pit-1", "axe-pit-3", "axe-pit-2",
    ]

    renamed = client.patch("/floor/arenas/axe-pit", json={"name": "The Pit", "color": "#111111"}, headers=headers).json()
    pit = next(a for a in renamed["arenas"] if a["arena_id"] == "axe-pit")
    assert (pit["name"], pit["text_color"]) == ("The Pit", "#ffffff")

    # The new lanes work for TVs and the lane board; another account's floor is untouched
    assert client.put("/tv/lane/axe-pit-1", json=tv_snapshot(), headers=headers).status_code == 200
    assert "axe-pit" in [a["arena_id"] for a in client.get("/lanes", headers=headers).json()["arenas"]]
    assert "axe-pit" not in [a["arena_id"] for a in client.get("/floor", headers=account_headers(client, other)).json()["arenas"]]

    removed_uuid = _links(client, headers)["axe-pit-1"]
    assert client.delete("/floor/arenas/axe-pit", headers=headers).status_code == 200
    assert client.get(f"/tv/{removed_uuid}").status_code == 404
    assert client.put("/tv/lane/axe-pit-1", json=tv_snapshot(), headers=headers).status_code == 404


def test_arenas_in_use_cannot_be_removed(client):
    account = new_account("in-use")
    headers = account_headers(client, account)
    event = _event(client, headers)
    client.put(f"/event/{event['event_id']}/arenas", json={"arena_ids": ["green"]}, headers=headers)
    assert client.delete("/floor/arenas/green", headers=headers).status_code == 409
    assert client.delete("/floor/lanes/green-1", headers=headers).status_code == 409
    assert client.post("/floor/arenas/green/lanes", headers=headers).status_code == 409
    client.post(f"/event/{event['event_id']}/finish", headers=headers)
    assert client.delete("/floor/lanes/green-1", headers=headers).status_code == 200
    assert client.delete("/floor/lanes/green-2", headers=headers).status_code == 409  # last lane
    assert client.delete("/floor/lanes/nope-1", headers=headers).status_code == 404


def test_floor_edits_and_tv_links_from_the_app(client):
    account = new_account("regen-app")
    headers = account_headers(client, account)
    old = _links(client, headers)["red-1"]
    client.post("/floor/lanes/red-1/regenerate", headers=headers)
    assert _links(client, headers)["red-1"] != old
    assert client.get(f"/tv/{old}").status_code == 404


# ---------------------------------------------------------------------------
# Matches follow their group onto its lanes
# ---------------------------------------------------------------------------

async def test_an_event_that_cannot_be_put_on_its_arenas_is_not_kept(client, monkeypatch):
    account = new_account("create-busy")
    headers = account_headers(client, account)
    monkeypatch.setattr("app.services.lanes.ARENA_LOCK_WAIT_SECONDS", 0)
    await _fake_redis.acquire_lock(f"{ARENA_LOCK_KEY}:{account['user_id']}", 10)

    body = {"event_name": "Night", "players": ["Ann", "Ben"], "arena_ids": ["red"]}
    assert client.post("/event", json=body, headers=headers).status_code == 409
    assert client.get("/event", headers=headers).json() == []


def _lanes(client, headers, event_id):
    """Each Match's Lane, in the order the Matches were made."""
    matches = client.get(f"/match/event/{event_id}", headers=headers).json()
    return {m["match_id"]: m["arena_id"] for m in sorted(matches, key=lambda m: m["sequence"])}


def test_changing_an_events_arenas_deals_its_waiting_matches_again(client):
    account = new_account("deal")
    headers = account_headers(client, account)
    event_id = _event(client, headers)["event_id"]
    matches = client.post(f"/event/{event_id}/swiss/generate", headers=headers).json()
    assert all(m["arena_id"] is None for m in matches)  # not on a color yet

    client.put(f"/event/{event_id}/arenas", json={"arena_ids": ["red"]}, headers=headers)
    dealt = _lanes(client, headers, event_id)
    assert list(dealt.values()) == ["red-1", "red-2"] * 3

    # A Match being thrown keeps its Lane and counts in its Lane Queue
    thrown, *waiting = dealt
    client.post(f"/match/{thrown}/lock", headers=headers)
    client.put(f"/event/{event_id}/arenas", json={"arena_ids": ["red", "blue"]}, headers=headers)
    after = _lanes(client, headers, event_id)
    assert after[thrown] == "red-1"
    assert [after[m] for m in waiting] == ["red-2", "blue-1", "blue-2", "red-1", "red-2"]

    # And next-up on each lane is exactly its own queue
    state = client.get("/lanes/blue-2/state", headers=headers).json()
    assert state["next"]["match_id"] == waiting[2]


# ---------------------------------------------------------------------------
# Lane TV timeout
# ---------------------------------------------------------------------------

def test_score_time_only_moves_when_the_score_changes():
    from app.services.lane_status import live_or_idle, stamp_snapshot

    first = stamp_snapshot({"leftScores": [3], "leftName": "Ann"}, None, now=1000)
    renamed = stamp_snapshot({"leftScores": [3], "leftName": "Annie"}, first, now=2000)
    scored = stamp_snapshot({"leftScores": [3, 5], "leftName": "Annie"}, renamed, now=3000)
    assert (first["scored_at"], renamed["scored_at"], scored["scored_at"]) == (1000, 1000, 3000)

    assert live_or_idle(scored, 60, now=3000 + 59 * 60)["leftName"] == "Annie"
    assert "score_sig" not in live_or_idle(scored, 60, now=3000)
    assert live_or_idle(scored, 60, now=3000 + 61 * 60) is None
    assert live_or_idle(scored, 0, now=3000 + 10**6) is not None  # 0: never times out


def test_tv_falls_back_to_waiting_after_the_accounts_timeout(client, redis_client):
    account = new_account("idle")
    headers = account_headers(client, account)
    link = _links(client, headers)["black-1"]
    assert client.get("/account", headers=headers).json()["tv_idle_minutes"] == 60

    client.put("/tv/lane/black-1", json=tv_snapshot(), headers=headers)
    assert client.get(f"/tv/{link}").json()["live"] is not None

    # Last score 90 minutes ago
    key = snapshot_key(account["user_id"], "black-1")
    stored = json.loads(_fake_redis._store[key])
    _fake_redis._store[key] = json.dumps({**stored, "scored_at": stored["scored_at"] - 90 * 60})
    assert client.get(f"/tv/{link}").json()["live"] is None

    settings = client.put("/account", json={"tv_idle_minutes": 120}, headers=headers).json()
    assert settings["tv_idle_minutes"] == 120
    assert client.get(f"/tv/{link}").json()["live"] is not None
    assert client.put("/account", json={"tv_idle_minutes": -1}, headers=headers).status_code == 422


def test_account_sets_its_venue_name(client):
    account = new_account("own-venue")
    headers = account_headers(client, account)
    client.put("/account", json={"venue_name": "Durham Urban Axes"}, headers=headers)
    assert client.get("/floor", headers=headers).json()["venue_name"] == "Durham Urban Axes"
    client.put("/account", json={"venue_name": ""}, headers=headers)
    assert client.get("/account", headers=headers).json()["venue_name"] == ""


def test_public_screens_never_show_the_sign_in_name_or_user_id(client):
    account = new_account("private")
    headers = account_headers(client, account)
    event = _event(client, headers, arena_ids=["red"])
    matches = client.post(f"/event/{event['event_id']}/swiss/generate", headers=headers).json()
    on_red_1 = next(m for m in matches if m["arena_id"] == "red-1")
    # Without a Client id the Lock is held under the user id
    client.post(f"/match/{on_red_1['match_id']}/lock", headers=headers)
    client.put("/tv/lane/red-1", json=tv_snapshot(on_red_1["match_id"]), headers=headers)

    tv = client.get(f"/tv/{_links(client, headers)['red-1']}")
    board = client.get(f"/event/{event['event_id']}/board")

    assert tv.json()["venue"] is None
    for shown in (tv, board):
        assert shown.status_code == 200
        assert on_red_1["match_id"] in shown.text  # Match and Player ids stay, by decision
        assert account["name"] not in shown.text and account["user_id"] not in shown.text
    # Signed-in screens still say whose Floor it is
    assert client.get("/lanes", headers=headers).json()["venue"] == account["name"]

    client.put("/account", json={"venue_name": "Durham Urban Axes"}, headers=headers)
    assert client.get(f"/tv/{_links(client, headers)['red-1']}").json()["venue"] == "Durham Urban Axes"


def test_account_default_ruleset_is_iatf_until_set(client):
    account, other = new_account("ruleset"), new_account("ruleset-other")
    headers = account_headers(client, account)
    assert client.get("/account", headers=headers).json()["default_ruleset"] == "iatf"

    settings = client.put("/account", json={"default_ruleset": "urban"}, headers=headers).json()
    assert settings["default_ruleset"] == "urban"
    # Every Client signed in to the User reads the same default
    assert client.get("/account", headers=account_headers(client, account)).json()["default_ruleset"] == "urban"
    assert client.get("/account", headers=account_headers(client, other)).json()["default_ruleset"] == "iatf"
    # Other settings leave it alone
    client.put("/account", json={"tv_idle_minutes": 30}, headers=headers)
    assert client.get("/account", headers=headers).json()["default_ruleset"] == "urban"
    assert client.put("/account", json={"default_ruleset": "darts"}, headers=headers).status_code == 422


@pytest.mark.parametrize("stored", [{}, {"default_ruleset": None}, {"default_ruleset": "darts"}],
                         ids=["missing", "null", "unknown"])
def test_a_missing_or_unknown_stored_default_ruleset_reads_as_iatf(client, stored):
    account = new_account("ruleset-stored")
    users = _fake_mongo._get_or_create(DB_NAME, "users")
    next(d for d in users._docs if d["user_id"] == account["user_id"]).update(stored)
    auth = account_headers(client, account)

    assert client.get("/account", headers=auth).json()["default_ruleset"] == "iatf"
    assert _event(client, auth)["ruleset"] == "iatf"


def test_changing_the_default_ruleset_keeps_existing_events_and_matches(client):
    account = new_account("ruleset-keep")
    headers = account_headers(client, account)
    event = _event(client, headers, ruleset="iatf")
    match = client.post("/match", json={"player_1_id": "Ann", "player_2_id": "Ben", "sequence": 1, "ruleset": "iatf"},
                        headers=headers)
    assert match.status_code == 200, match.text

    client.put("/account", json={"default_ruleset": "urban"}, headers=headers)
    assert client.get(f"/event/{event['event_id']}", headers=headers).json()["ruleset"] == "iatf"
    assert client.get(f"/match/{match.json()['match_id']}", headers=headers).json()["ruleset"] == "iatf"


# ---------------------------------------------------------------------------
# Checkfront from the app's Settings
# ---------------------------------------------------------------------------

def test_an_account_manages_its_own_checkfront_from_settings(client, secrets_key):
    account, other = new_account("cf-self"), new_account("cf-self-other")
    headers = account_headers(client, account)

    empty = client.get("/account/checkfront", headers=headers).json()
    assert empty["configured"] is False
    assert empty["webhook_path"] == f"/integrations/checkfront/webhook/{account['user_id']}"
    assert client.post("/account/checkfront/test", headers=headers).status_code == 409

    saved = client.put("/account/checkfront", headers=headers, json={
        "api_url": "https://self.checkfront.com/api/3.0", "api_key": "key", "api_secret": "SECRET",
        "player_field_keys": "thrower_1, thrower_2",
    })
    assert saved.status_code == 200
    body = saved.json()
    assert body["configured"] and body["has_secret"] and body["webhook_key"]
    assert body["player_field_keys"] == "thrower_1, thrower_2"
    assert "SECRET" not in saved.text

    shown = client.get("/account/checkfront", headers=headers)
    assert "SECRET" not in shown.text and body["webhook_key"] not in shown.text
    assert shown.json()["api_url"] == "https://self.checkfront.com/api/3.0"
    assert client.get("/integrations/checkfront/status", headers=headers).json()["configured"]
    assert not client.get("/account/checkfront", headers=account_headers(client, other)).json()["configured"]

    # Saving again without a secret keeps it; a new webhook key on request
    again = client.put("/account/checkfront", headers=headers, json={
        "api_url": "https://self.checkfront.com/api/3.0", "api_key": "key", "new_webhook_key": True,
    }).json()
    assert again["has_secret"] and again["webhook_key"] and again["webhook_key"] != body["webhook_key"]

    assert client.put("/account/checkfront", headers=headers, json={"api_url": "http://plain"}).status_code == 409
    cleared = client.delete("/account/checkfront", headers=headers).json()
    assert cleared["configured"] is False


def test_checkfront_connection_test_reports_bookings(client, secrets_key, monkeypatch):
    account = new_account("cf-test")
    headers = account_headers(client, account)
    client.put("/account/checkfront", headers=headers, json={
        "api_url": "https://t.checkfront.com/api/3.0", "api_key": "k", "api_secret": "s",
    })

    async def two_bookings(self, *, start_date="today", status_id=None):
        return [{}, {}]

    monkeypatch.setattr("app.integrations.checkfront.client.CheckfrontApiClient.list_bookings", two_bookings)
    assert client.post("/account/checkfront/test", headers=headers).json() == {"ok": True, "bookings_today": 2}


# ---------------------------------------------------------------------------
# Putting a new event on lanes as it is created
# ---------------------------------------------------------------------------

def test_an_event_can_be_put_on_arenas_when_created(client):
    account = new_account("create-on")
    headers = account_headers(client, account)
    event = _event(client, headers, arena_ids=["red", "Blue"])
    assert event["arena_ids"] == ["red", "blue"]
    board = client.get("/lanes", headers=headers).json()
    assert {a["arena_id"] for a in board["arenas"] if a["group"]} == {"red", "blue"}
    # Its matches are dealt onto those lanes as soon as they're made
    matches = client.post(f"/event/{event['event_id']}/swiss/generate", headers=headers).json()
    assert {m["arena_id"] for m in matches} == {"red-1", "red-2", "blue-1", "blue-2"}


def test_a_taken_arena_refuses_the_new_event(client):
    account = new_account("create-taken")
    headers = account_headers(client, account)
    first = _event(client, headers, arena_ids=["green"])
    response = client.post("/event", json={"event_name": "Second", "players": ["A", "B"], "arena_ids": ["green"]},
                           headers=headers)
    assert response.status_code == 409
    assert response.json()["detail"]["event_name"] == first["event_name"]
    names = [e["event_name"] for e in client.get("/event", headers=headers).json()]
    assert names.count("Second") == 0  # nothing half-made left behind
    bad = client.post("/event", json={"event_name": "Third", "players": ["A", "B"], "arena_ids": ["purple"]},
                      headers=headers)
    assert bad.status_code == 400
    assert "Third" not in [e["event_name"] for e in client.get("/event", headers=headers).json()]


def test_an_account_changes_its_own_password(client):
    account = new_account("own-pw")
    this_device, other_device = account_headers(client, account), account_headers(client, account)

    wrong = client.put("/account/password", json={"current_password": "nope", "new_password": "a-better-one"},
                       headers=this_device)
    assert wrong.status_code == 403
    short = client.put("/account/password", json={"current_password": account["password"], "new_password": "short"},
                       headers=this_device)
    assert short.status_code == 422

    changed = client.put("/account/password", json={"current_password": account["password"], "new_password": "a-better-one"},
                         headers=this_device)
    assert changed.status_code == 200
    fresh = {"Authorization": f"Bearer {changed.json()['access_token']}"}
    assert client.get("/account", headers=fresh).status_code == 200
    assert client.get("/account", headers=other_device).status_code == 401  # signed out elsewhere
    assert login(client, account).status_code == 401
    assert login(client, account, "a-better-one").status_code == 200
