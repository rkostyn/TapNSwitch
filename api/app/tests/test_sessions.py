"""Taking away a User's or an Admin's access ends their sessions at once."""
import pytest

from app.tests.conftest import _fake_redis
from app.tests.helpers import account_headers, admin_sign_in, new_account
from app.tests.test_admin_routes import admin_cookies


@pytest.fixture(autouse=True)
def _no_rate_limits():
    """These tests sign in a lot; the per-minute limits are tested elsewhere."""
    for key in [k for k in _fake_redis._counters if k.startswith("rate_limit:")]:
        del _fake_redis._counters[key]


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
