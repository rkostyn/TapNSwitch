"""Taking away a User's or an Admin's access ends their sessions at once."""
import bcrypt
import pytest

from app.db.mongo import DB_NAME
from app.dependencies import create_access_token, revoke_user_tokens, sign_out_epoch
from app.routes.auth import TOKEN_TTL_SECONDS
from app.tests.conftest import _fake_mongo, _fake_redis
from app.tests.helpers import account_headers, admin_sign_in, headers, login, new_account
from app.tests.test_admin_routes import admin_cookies


@pytest.fixture(autouse=True)
def _no_rate_limits():
    """These tests sign in a lot; the per-minute limits are tested elsewhere."""
    for key in [k for k in _fake_redis._counters if k.startswith("rate_limit:")]:
        del _fake_redis._counters[key]


@pytest.fixture
def clock(redis_client):
    """Moves the token store's time forward; put back afterwards."""
    before = redis_client._skipped
    yield redis_client
    redis_client._skipped = before


def _admin_panel(client, cookies):
    """Status of an admin page and of an admin JSON endpoint for that session."""
    page = client.get("/admin/", cookies=cookies, follow_redirects=False)
    api = client.patch("/admin/events/no-such-event", json={"is_finished": True}, cookies=cookies)
    return page.status_code, api.status_code


SIGNED_IN = (200, 404)
SIGNED_OUT = (302, 401)


def _set_flags(client, account, **flags):
    response = client.post(f"/admin/users/{account['user_id']}/flags", json=flags, cookies=admin_cookies())
    assert response.status_code == 200, response.text


def _sign_out_everywhere(client, account):
    response = client.post(f"/admin/users/{account['user_id']}/signout", cookies=admin_cookies())
    assert response.status_code == 200, response.text


def _delete_user(client, account):
    response = client.delete(f"/admin/users/{account['user_id']}", cookies=admin_cookies())
    assert response.status_code == 204, response.text


@pytest.mark.parametrize("end_access", [
    pytest.param(lambda client, admin: _set_flags(client, admin, is_admin=False), id="demoted"),
    pytest.param(lambda client, admin: _set_flags(client, admin, disabled=True), id="disabled"),
    pytest.param(_delete_user, id="deleted"),
    pytest.param(_sign_out_everywhere, id="signed-out-everywhere"),
])
def test_admin_session_ends_on_the_next_request(client, end_access):
    admin = new_account("admin", is_admin=True)
    session = admin_sign_in(client, admin)
    assert _admin_panel(client, session) == SIGNED_IN

    end_access(client, admin)

    assert _admin_panel(client, session) == SIGNED_OUT


@pytest.mark.parametrize("taken,given", [
    ({"is_admin": False}, {"is_admin": True}),
    ({"disabled": True}, {"disabled": False}),
])
def test_giving_access_back_does_not_revive_an_old_admin_session(client, taken, given):
    admin = new_account("restored", is_admin=True)
    session = admin_sign_in(client, admin)

    _set_flags(client, admin, **taken)
    _set_flags(client, admin, **given)

    assert _admin_panel(client, session) == SIGNED_OUT
    assert _admin_panel(client, admin_sign_in(client, admin)) == SIGNED_IN


def test_making_a_user_an_admin_keeps_their_clients_signed_in(client):
    account = new_account("promoted")
    app_session = account_headers(client, account)
    _set_flags(client, account, is_admin=True)
    assert client.get("/auth/user", headers=app_session).status_code == 200


# ---------------------------------------------------------------------------
# A refresh replaces the token it was asked with
# ---------------------------------------------------------------------------

def _refresh(client, session):
    response = client.post("/auth/refresh", headers=session)
    assert response.status_code == 200, response.text
    return headers(response.json()["access_token"])


def _status(client, session):
    return client.get("/auth/user", headers=session).status_code


def test_a_refreshed_token_stops_working_after_a_minute(client, clock):
    old = account_headers(client, new_account("refresh"))
    new = _refresh(client, old)

    clock.advance(55)
    assert _status(client, old) == 200
    clock.advance(6)
    assert _status(client, old) == 401
    assert _status(client, new) == 200


def test_refreshing_again_with_the_old_token_does_not_keep_it_alive(client, clock):
    old = account_headers(client, new_account("again"))
    _refresh(client, old)

    clock.advance(50)
    retried = _refresh(client, old)  # the first reply was lost on the way
    clock.advance(11)
    assert _status(client, old) == 401
    assert _status(client, retried) == 200


def test_refreshing_a_token_about_to_expire_does_not_lengthen_it(client, clock):
    old = account_headers(client, new_account("late"))
    clock.advance(TOKEN_TTL_SECONDS - 10)
    _refresh(client, old)
    clock.advance(11)
    assert _status(client, old) == 401


def test_a_refresh_leaves_other_clients_signed_in(client, clock):
    account = new_account("two-ipads")
    ipad_one, ipad_two = account_headers(client, account), account_headers(client, account)
    _refresh(client, ipad_one)
    clock.advance(61)
    assert _status(client, ipad_one) == 401
    assert _status(client, ipad_two) == 200


def test_a_refresh_racing_sign_out_everywhere_does_not_escape_it(client, redis_client, monkeypatch):
    account = new_account("race")
    old = account_headers(client, account)
    read = redis_client.get

    async def signed_out_after_the_check(key):
        # The User is signed out everywhere once the old token has been let through
        value = await read(key)
        if key.startswith("auth:epoch:"):
            monkeypatch.setattr(redis_client, "get", read)
            await revoke_user_tokens(account["user_id"], redis_client)
        return value

    monkeypatch.setattr(redis_client, "get", signed_out_after_the_check)
    new = _refresh(client, old)
    assert _status(client, new) == 401


# ---------------------------------------------------------------------------
# Removing a User
# ---------------------------------------------------------------------------

def test_a_deleted_users_tokens_are_refused(client):  # glossary-ok: a User, not a Player
    account = new_account("gone")
    ipad_one, ipad_two = account_headers(client, account), account_headers(client, account)

    _delete_user(client, account)

    for session in (ipad_one, ipad_two):
        assert _status(client, session) == 401
        assert client.get("/event", headers=session).status_code == 401
        assert client.post("/auth/refresh", headers=session).status_code == 401


async def test_a_token_naming_a_user_who_does_not_exist_is_refused(client, redis_client):
    token = await create_access_token("no-such-user-id", 0, redis_client=redis_client)
    assert client.get("/event", headers=headers(token)).status_code == 401


async def test_a_disabled_users_token_is_refused_whenever_it_was_made(client, redis_client):
    # A sign-in that was under way while the User was being disabled
    account = new_account("late-sign-in")
    _set_flags(client, account, disabled=True)
    token = await create_access_token(
        account["user_id"], await sign_out_epoch(account["user_id"], redis_client), redis_client=redis_client,
    )
    assert client.get("/event", headers=headers(token)).status_code == 401


# ---------------------------------------------------------------------------
# Access taken away while a sign-in or a password change is under way
# ---------------------------------------------------------------------------

@pytest.fixture
def after_password_check(monkeypatch):
    """``after_password_check(user, reset=True)``: just after that User's
    password next passes its check, every session of theirs is ended and, with
    ``reset``, their password is reset."""
    def arrange(user, reset=True):
        check = bcrypt.checkpw

        def checkpw(password, password_hash):
            matched = check(password, password_hash)
            monkeypatch.setattr(bcrypt, "checkpw", check)
            if reset:
                users = _fake_mongo._get_or_create(DB_NAME, "users")._docs
                stored = next(doc for doc in users if doc["user_id"] == user["user_id"])
                stored["password_hash"] = bcrypt.hashpw(b"reset-by-an-admin", bcrypt.gensalt(4)).decode()
            epoch = f"auth:epoch:{user['user_id']}"
            _fake_redis._counters[epoch] = _fake_redis._counters.get(epoch, 0) + 1
            return matched

        monkeypatch.setattr(bcrypt, "checkpw", checkpw)
    return arrange


def test_a_sign_in_racing_a_password_reset_does_not_escape_it(client, after_password_check):
    account = new_account("race-app")
    after_password_check(account)
    session = account_headers(client, account)
    assert _status(client, session) == 401


def test_an_admin_sign_in_racing_a_password_reset_does_not_escape_it(client, after_password_check):
    admin = new_account("race-admin", is_admin=True)
    after_password_check(admin)
    session = admin_sign_in(client, admin)
    assert _admin_panel(client, session) == SIGNED_OUT


def _change_password(client, account, session):
    body = {"current_password": account["password"], "new_password": "chosen-by-the-user"}
    return client.put("/account/password", json=body, headers=session)


def test_a_password_change_racing_a_password_reset_does_not_escape_it(client, after_password_check):
    account = new_account("race-change")
    session = account_headers(client, account)
    after_password_check(account)

    assert _change_password(client, account, session).status_code == 403

    assert _status(client, session) == 401
    assert login(client, account, "chosen-by-the-user").status_code == 401
    assert login(client, account, "reset-by-an-admin").status_code == 200


def test_a_password_change_racing_sign_out_everywhere_does_not_escape_it(client, after_password_check):
    account = new_account("race-signout")
    session = account_headers(client, account)
    after_password_check(account, reset=False)

    changed = _change_password(client, account, session)

    assert changed.status_code == 200
    assert _status(client, headers(changed.json()["access_token"])) == 401
