"""Invites: an Admin creates one in the admin panel, and it lets one person create a User."""
import asyncio
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.db.mongo import DB_NAME
from app.main import app
from app.repositories import invite_repository
from app.repositories.invite_repository import InviteRepository
from app.repositories.user_repository import UserRepository
from app.tests.conftest import _fake_mongo, _fake_redis
from app.tests.helpers import account_headers, admin_sign_in, new_account

REFUSAL = "This Invite is not valid: it has expired or was already used. Ask for a new Invite."


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    """Registering is limited to 5 a minute; each test starts in a new minute."""
    _fake_redis.advance(61)


@pytest.fixture
def admin(client):
    return admin_sign_in(client, new_account("invite-admin", is_admin=True))


def create_invite(client, admin) -> str:
    """The Invite link's token, as the admin panel shows it."""
    page = client.post("/admin/invites/create", cookies=admin)
    assert page.status_code == 200, page.text
    return re.search(r"/#/invite/([\w-]+)", page.text).group(1)


def register(client, invite, name, **fields):
    body = {"username": name, "password": "longenough123", "email": f"{name}@example.com", "invite": invite}
    return client.post("/auth/register", json={**body, **fields})


def test_an_invite_creates_a_user_who_can_sign_in(client, admin):
    response = register(client, create_invite(client, admin), "invited-one")

    assert response.status_code == 200, response.text
    assert response.json()["username"] == "invited-one"
    auth = account_headers(client, {"name": "invited-one", "password": "longenough123"})
    user = client.get("/auth/user", headers=auth).json()
    assert (user["user_name"], user["email"]) == ("invited-one", "invited-one@example.com")
    assert user["created_at"]
    assert user["is_admin"] is False


def test_an_invite_works_once(client, admin):
    invite = create_invite(client, admin)
    assert register(client, invite, "first-use").status_code == 200

    again = register(client, invite, "second-use")

    assert (again.status_code, again.json()["detail"]) == (400, REFUSAL)


def test_an_unknown_invite_is_refused(client):
    response = register(client, "no-such-invite", "never-invited")
    assert (response.status_code, response.json()["detail"]) == (400, REFUSAL)


@pytest.mark.parametrize(("age", "status"), [
    (timedelta(days=6, hours=23), 200),
    (timedelta(days=7, seconds=1), 400),
])
def test_an_invite_expires_after_seven_days(client, admin, monkeypatch, age, status):
    invite = create_invite(client, admin)
    later = datetime.now(UTC) + age
    monkeypatch.setattr(invite_repository, "_now", lambda: later)

    response = register(client, invite, f"after-{age.days}-days")

    assert response.status_code == status
    if status == 400:
        assert response.json()["detail"] == REFUSAL


@pytest.mark.parametrize("fields", [
    {"username": "testuser"},                    # taken
    {"email": "test-user@example.com"},          # taken
    {"password": "short"},
    {"username": "has:colon"},                   # sign-in splits the name off at the first colon
])
def test_a_failed_registration_leaves_the_invite_usable(client, admin, fields):
    invite = create_invite(client, admin)
    name = f"retry-{hashlib.md5(str(fields).encode()).hexdigest()[:8]}"
    assert register(client, invite, name, **fields).status_code in (400, 422)

    assert register(client, invite, name).status_code == 200


@pytest.mark.parametrize("lose_access", [
    lambda client, admin, user: client.post(f"/admin/users/{user}/flags", json={"is_admin": False}, cookies=admin),
    lambda client, admin, user: client.post(f"/admin/users/{user}/flags", json={"disabled": True}, cookies=admin),
    lambda client, admin, user: client.delete(f"/admin/users/{user}", cookies=admin),
], ids=["demoted", "disabled", "deleted"])
def test_an_invite_stops_working_when_its_creator_loses_admin_access(client, admin, lose_access):
    creator = new_account("invite-creator", is_admin=True)
    invite = create_invite(client, admin_sign_in(client, creator))
    others_invite = create_invite(client, admin)
    assert lose_access(client, admin, creator["user_id"]).is_success
    name = f"guest-of-{creator['name']}"

    response = register(client, invite, name)

    assert (response.status_code, response.json()["detail"]) == (400, REFUSAL)
    # The name is still free, so no User was created; another Admin's Invite still works
    assert register(client, others_invite, name).status_code == 200


def test_spaces_around_a_username_are_dropped(client, admin):
    response = register(client, create_invite(client, admin), "spaced-name", username=" spaced-name ")
    assert response.json()["username"] == "spaced-name"


def test_two_registrations_at_once_create_one_user(client, admin, monkeypatch):
    invite = create_invite(client, admin)
    create_user = UserRepository.create_user

    async def slow_create_user(self, user_create):
        await asyncio.sleep(0.1)
        return await create_user(self, user_create)

    monkeypatch.setattr(UserRepository, "create_user", slow_create_user)
    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(lambda name: register(client, invite, name), ["racer-one", "racer-two"]))

    assert sorted(r.status_code for r in replies) == [200, 400]


@pytest.mark.mongo
async def test_an_invite_claimed_twice_at_once_goes_to_one_of_them(real_mongo):
    repo = InviteRepository(real_mongo)
    invite = await repo.create("an-admin-id")

    claims = await asyncio.gather(repo.claim(invite), repo.claim(invite))

    assert len([c for c in claims if c]) == 1


def test_the_link_is_shown_once_and_never_stored(client, admin):
    invite = create_invite(client, admin)

    for path in ("/admin/", "/admin/invites/create"):
        assert invite not in client.get(path, cookies=admin).text
    stored = _fake_mongo._get_or_create(DB_NAME, "invites")._docs
    assert stored and invite not in json.dumps(stored, default=str)


def test_the_page_with_the_link_is_not_cached(client, admin):
    response = client.post("/admin/invites/create", cookies=admin)
    assert response.headers["Cache-Control"] == "no-store"


def test_the_link_opens_the_app(client, admin, monkeypatch):
    monkeypatch.setenv("APP_URL", "https://scores.test/")
    assert "https://scores.test/#/invite/" in client.post("/admin/invites/create", cookies=admin).text


def test_only_an_admin_can_create_an_invite(client):
    for cookies in ({}, {"admin_session": "bogus"}):
        response = client.post("/admin/invites/create", cookies=cookies, follow_redirects=False)
        assert (response.status_code, response.headers["location"]) == (302, "/admin/login")


def test_startup_drops_the_tokens_invites_replaced(client):
    old = _fake_mongo._get_or_create(DB_NAME, "registration_tokens")
    old._docs.append({"token": "plain-text"})

    with (
        patch("app.main.MongoClient", return_value=_fake_mongo),
        patch("app.main.RedisClient", return_value=_fake_redis),
        TestClient(app),
    ):
        pass

    assert old._docs == []
