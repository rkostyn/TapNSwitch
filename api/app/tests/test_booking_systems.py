"""A venue types its booking system. Checkfront and TripWorks import; other names are kept."""
import httpx
import pytest
from cryptography.fernet import Fernet

from app.db.mongo import DB_NAME
from app.integrations.tripworks.manifest import manifest_order_to_booking
from app.tests.conftest import _fake_mongo
from app.tests.fakes import _matches_filter
from app.tests.helpers import account_headers, admin_cookies, new_account

pytestmark = pytest.mark.usefixtures("no_rate_limits")


@pytest.fixture
def secrets_key(monkeypatch):
    monkeypatch.setenv("SECRETS_KEY", Fernet.generate_key().decode())


ORDER = {
    "id": "order-1",
    "confirmation_code": "TW-48213",
    "experience_name": "Red Arena",
    "status": "booked",
    "guest_count": 2,
    "start_time": "2026-12-01T18:00:00-05:00",
    "customer": {"first_name": "Maria", "last_name": "Gonzalez"},
    "bookings": [
        {"id": "b1", "guest_name": "Maria Gonzalez", "custom_field_values": []},
        {
            "id": "b2",
            "guest_name": None,
            "custom_field_values": [{"field_slug": "thrower", "field_title": "Thrower", "value": "Luis Gonzalez"}],
        },
    ],
}


def test_manifest_row_becomes_a_group_named_for_the_guests():
    booking = manifest_order_to_booking(ORDER, ["thrower"])
    assert booking is not None
    assert booking.player_names == ["Maria Gonzalez", "Luis Gonzalez"]
    assert booking.code == "TW-48213"
    assert booking.item_skus == ["Red Arena"]
    assert booking.status == "PAID"
    assert manifest_order_to_booking({**ORDER, "status": "cancelled"}) is None


def test_a_venue_types_tripworks_and_imports_todays_manifest(client, secrets_key, monkeypatch):
    durham = new_account("durham")
    headers = account_headers(client, durham)

    saved = client.put("/account/booking", headers=headers, json={
        "system_name": "tripworks",
        "api_url": "https://urbanaxesdurham.tripworks.com",
        "api_secret": "tw_secret_key",
        "player_field_keys": "thrower",
    })
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["system"] == "tripworks"
    assert body["system_name"] == "TripWorks"
    assert body["configured"] is True
    assert "tw_secret_key" not in saved.text

    stored = next(doc for doc in _fake_mongo._get_or_create(DB_NAME, "users")._docs if doc["user_id"] == durham["user_id"])
    assert stored["booking"]["api_secret"] != "tw_secret_key"
    assert "checkfront" not in stored

    status = client.get("/integrations/booking/status", headers=headers).json()
    assert status["configured"] is True
    assert status["system"] == "tripworks"
    assert client.get("/integrations/checkfront/status", headers=headers).json()["configured"] is False

    from app.integrations.tripworks.client import TripworksApiClient

    async def fake_manifest(self, *, on_date):
        assert on_date
        return [ORDER]

    monkeypatch.setattr(TripworksApiClient, "list_manifest", fake_manifest)
    monkeypatch.setattr(
        "app.services.checkfront_events._configured_statuses",
        lambda: {"CONF"},
    )
    synced = client.post("/integrations/booking/sync", headers=headers)
    assert synced.status_code == 200, synced.text
    assert synced.json()["synced"] == 1
    event = synced.json()["events"][0]
    assert event["source"] == "tripworks"
    assert event["booking_system"] == "TripWorks"
    assert event["owner"] == durham["user_id"]
    assert event["players"] == ["Maria Gonzalez", "Luis Gonzalez"]
    assert event["checkfront_booking_code"] == "TW-48213"

    active = client.get("/event/checkfront/active", headers=headers, params={"date": "2026-12-01"}).json()
    assert event["event_id"] in [row["event_id"] for row in active]
    other = account_headers(client, new_account("elsewhere"))
    hidden = client.get("/event/checkfront/active", headers=other, params={"date": "2026-12-01"}).json()
    assert event["event_id"] not in [row["event_id"] for row in hidden]


def test_any_named_booking_system_imports_its_list(client, secrets_key, monkeypatch):
    venue = new_account("other-system")
    headers = account_headers(client, venue)
    saved = client.put("/account/booking", headers=headers, json={
        "system_name": "FareHarbor",
        "api_url": "https://api.fareharbor.example/bookings",
        "api_key": "key",
        "api_secret": "secret",
    })
    assert saved.status_code == 200, saved.text
    assert saved.json()["system"] == "other"
    assert saved.json()["system_name"] == "FareHarbor"
    assert saved.json()["supported"] is True
    assert "api_secret" not in saved.json()
    stored = next(doc for doc in _fake_mongo._get_or_create(DB_NAME, "users")._docs if doc["user_id"] == venue["user_id"])
    assert stored["booking"]["api_secret"] != "secret"

    from datetime import datetime, timedelta

    from app.integrations.booking_feed import BookingFeedClient
    from app.settings import get_settings

    today = datetime.now(get_settings().venue_tz).replace(hour=18, minute=0, second=0, microsecond=0)
    yesterday = today - timedelta(days=1)

    async def fake_list(self):
        return [
            {
                "id": "fh-1",
                "code": "FH-100",
                "customer_name": "Avery Lane",
                "guests": ["Avery Lane", "Blair Lane"],
                "item": "Yellow Lane",
                "start_time": today.isoformat(),
            },
            {
                "id": "fh-old",
                "code": "FH-OLD",
                "customer_name": "Casey Lane",
                "start_time": yesterday.isoformat(),
            },
            {"id": "fh-nodate", "code": "FH-NONE", "customer_name": "Drew Lane"},
        ]

    monkeypatch.setattr(BookingFeedClient, "list_bookings", fake_list)
    synced = client.post("/integrations/booking/sync", headers=headers)
    assert synced.status_code == 200, synced.text
    assert synced.json()["synced"] == 1
    assert synced.json()["skipped"] == 2
    event = synced.json()["events"][0]
    assert event["source"] == "booking"
    assert event["booking_system"] == "FareHarbor"
    assert event["players"] == ["Avery Lane", "Blair Lane"]
    assert event["checkfront_booking_code"] == "FH-100"
    counted = client.post("/account/booking/test", headers=headers)
    assert counted.status_code == 200, counted.text
    assert counted.json()["bookings_today"] == 1

    cleared = client.delete("/account/booking", headers=headers)
    assert cleared.status_code == 200
    assert cleared.json()["configured"] is False


def test_typing_checkfront_still_connects_checkfront(client, secrets_key):
    venue = new_account("typed-checkfront")
    headers = account_headers(client, venue)
    saved = client.put("/account/booking", headers=headers, json={
        "system_name": "Checkfront",
        "api_url": "https://venue.checkfront.com/api/3.0",
        "api_key": "key",
        "api_secret": "secret",
    })
    assert saved.status_code == 200, saved.text
    assert saved.json()["system"] == "checkfront"
    assert saved.json()["webhook_key"]
    assert client.get("/integrations/checkfront/status", headers=headers).json()["configured"] is True
    assert client.get("/integrations/booking/status", headers=headers).json()["system_name"] == "Checkfront"


def test_a_new_url_does_not_keep_the_old_secret(client, secrets_key):
    venue = new_account("switch-secret")
    headers = account_headers(client, venue)

    def stored():
        return next(
            doc for doc in _fake_mongo._get_or_create(DB_NAME, "users")._docs
            if doc["user_id"] == venue["user_id"]
        )["booking"]

    first = client.put("/account/booking", headers=headers, json={
        "system_name": "TripWorks",
        "api_url": "https://urbanaxesdurham.tripworks.com",
        "api_secret": "tw_secret_key",
    })
    assert first.status_code == 200, first.text
    kept = stored()["api_secret"]

    same = client.put("/account/booking", headers=headers, json={
        "system_name": "TripWorks",
        "api_url": "https://urbanaxesdurham.tripworks.com",
    })
    assert same.status_code == 200, same.text
    assert stored()["api_secret"] == kept

    switched = client.put("/account/booking", headers=headers, json={
        "system_name": "MyBooker",
        "api_url": "https://api.mybooker.example/bookings",
        "api_key": "new-key",
    })
    assert switched.status_code == 200, switched.text
    assert "api_secret" not in stored()
    assert switched.json()["has_api_key"] is True


def test_only_tripworks_drops_a_trailing_rest_path(client, secrets_key):
    venue = new_account("rest-path")
    headers = account_headers(client, venue)

    def stored_url():
        doc = next(
            doc for doc in _fake_mongo._get_or_create(DB_NAME, "users")._docs
            if doc["user_id"] == venue["user_id"]
        )
        return doc["booking"]["api_url"]

    other = client.put("/account/booking", headers=headers, json={
        "system_name": "MyBooker",
        "api_url": "https://api.example.com/v1/rest",
        "api_key": "key",
    })
    assert other.status_code == 200, other.text
    assert stored_url() == "https://api.example.com/v1/rest"

    tripworks = client.put("/account/booking", headers=headers, json={
        "system_name": "TripWorks",
        "api_url": "https://urbanaxesdurham.tripworks.com/rest",
        "api_secret": "tw_secret_key",
    })
    assert tripworks.status_code == 200, tripworks.text
    assert stored_url() == "https://urbanaxesdurham.tripworks.com"


def test_sync_reports_the_booking_system_status_as_502(client, secrets_key, monkeypatch):
    venue = new_account("upstream-down")
    headers = account_headers(client, venue)
    saved = client.put("/account/booking", headers=headers, json={
        "system_name": "TripWorks",
        "api_url": "https://urbanaxesdurham.tripworks.com",
        "api_secret": "tw_secret_key",
    })
    assert saved.status_code == 200, saved.text

    from app.integrations.tripworks.client import TripworksApiClient, TripworksApiError

    async def down(self, *, on_date):
        raise TripworksApiError("TripWorks is down", status_code=503)

    monkeypatch.setattr(TripworksApiClient, "list_manifest", down)
    synced = client.post("/integrations/booking/sync", headers=headers)
    assert synced.status_code == 502
    assert "503" in synced.text
    assert "TripWorks is down" in synced.text


def test_booking_filter_matches_tripworks_events():
    assert _matches_filter(
        {"source": "tripworks", "is_finished": False},
        {"source": {"$in": ["checkfront", "tripworks", "booking"]}, "is_finished": False},
    )


# ---------------------------------------------------------------------------
# API keys are write-only and encrypted
# ---------------------------------------------------------------------------

def _user_doc(account):
    return next(
        doc for doc in _fake_mongo._get_or_create(DB_NAME, "users")._docs
        if doc["user_id"] == account["user_id"]
    )


SYSTEMS = [
    ("Checkfront", "https://venue.checkfront.com/api/3.0"),
    ("TripWorks", "https://venue.tripworks.com"),
    ("MyBooker", "https://api.mybooker.example/bookings"),
]


@pytest.mark.parametrize(("system", "url"), SYSTEMS)
def test_an_api_key_is_encrypted_and_never_sent_back(client, secrets_key, system, url):
    venue = new_account(f"write-only-{system}")
    headers = account_headers(client, venue)
    assert not client.get("/account/booking", headers=headers).json().get("has_api_key")

    saved = client.put("/account/booking", headers=headers, json={
        "system_name": system, "api_url": url, "api_key": "PLAINKEY", "api_secret": "PLAINSECRET",
    })
    assert saved.status_code == 200, saved.text
    pages = [saved, client.get("/account/booking", headers=headers)]
    if system == "Checkfront":
        pages.append(client.get("/account/checkfront", headers=headers))
    for page in pages:
        assert page.json()["has_api_key"] is True
        assert "api_key" not in page.json()
        assert "PLAINKEY" not in page.text and "PLAINSECRET" not in page.text
    doc = _user_doc(venue)
    assert "PLAINKEY" not in str(doc) and "PLAINSECRET" not in str(doc)

    page = client.get(f"/admin/users/{venue['user_id']}", cookies=admin_cookies())
    assert page.status_code == 200
    assert "PLAINKEY" not in page.text
    # Not even the encrypted values belong on the page
    assert "gAAAA" not in page.text


@pytest.fixture
def sent_credentials(monkeypatch):
    """The key and secret each connection test would send to the booking system."""
    from app.integrations.booking_feed import BookingFeedClient
    from app.integrations.checkfront.client import CheckfrontApiClient

    sent = []

    async def checkfront(self, *, start_date="today", status_id=None):
        sent.append(self._auth)
        return []

    async def feed(self):
        sent.append((self._api_key, self._api_secret))
        return []

    monkeypatch.setattr(CheckfrontApiClient, "list_bookings", checkfront)
    monkeypatch.setattr(BookingFeedClient, "list_bookings", feed)
    return sent


@pytest.mark.parametrize(("system", "url"), [SYSTEMS[0], SYSTEMS[2]])
def test_a_blank_api_key_keeps_the_stored_one_and_a_new_one_replaces_it(
    client, secrets_key, sent_credentials, system, url,
):
    headers = account_headers(client, new_account(f"rotate-{system}"))

    def save(**fields):
        response = client.put("/account/booking", headers=headers, json={"system_name": system, "api_url": url, **fields})
        assert response.status_code == 200, response.text
        assert client.post("/account/booking/test", headers=headers).status_code == 200

    save(api_key="old-key", api_secret="secret")
    save(player_field_keys="thrower")
    save(api_key="new-key")
    assert sent_credentials == [("old-key", "secret"), ("old-key", "secret"), ("new-key", "secret")]


def test_a_new_checkfront_url_does_not_keep_the_old_credentials(client, secrets_key):
    headers = account_headers(client, new_account("switch-checkfront"))
    first = client.put("/account/booking", headers=headers, json={
        "system_name": "Checkfront", "api_url": "https://venue.checkfront.com/api/3.0",
        "api_key": "key", "api_secret": "secret",
    }).json()
    assert first["configured"] is True
    moved = client.put("/account/booking", headers=headers, json={
        "system_name": "Checkfront", "api_url": "https://elsewhere.example/api/3.0",
    }).json()
    assert (moved["has_api_key"], moved["has_secret"], moved["configured"]) == (False, False, False)
    # The webhook key is how Checkfront calls us, so it isn't tied to the URL
    assert moved["has_webhook_key"] is True


@pytest.mark.parametrize(("system", "url"), [SYSTEMS[0], SYSTEMS[2]])
def test_a_plain_text_key_from_before_still_works_and_is_encrypted_on_save(
    client, secrets_key, sent_credentials, system, url,
):
    from app.secrets_box import encrypt

    venue = new_account(f"legacy-{system}")
    headers = account_headers(client, venue)
    credentials = {"api_url": url, "api_key": "LEGACYKEY", "api_secret": encrypt("secret")}
    if system == "Checkfront":
        _user_doc(venue)["checkfront"] = credentials
    else:
        _user_doc(venue)["booking"] = {"system": "other", "system_name": system, **credentials}

    shown = client.get("/account/booking", headers=headers)
    assert shown.json()["has_api_key"] is True and shown.json()["unreadable"] is False
    assert "LEGACYKEY" not in shown.text
    assert client.post("/account/booking/test", headers=headers).status_code == 200

    saved = client.put("/account/booking", headers=headers, json={"system_name": system, "api_url": url})
    assert saved.status_code == 200, saved.text
    assert "LEGACYKEY" not in str(_user_doc(venue))
    assert client.post("/account/booking/test", headers=headers).status_code == 200
    assert sent_credentials == [("LEGACYKEY", "secret")] * 2


@pytest.mark.parametrize(("system", "url"), [SYSTEMS[0], SYSTEMS[2]])
def test_an_api_key_the_server_can_no_longer_decrypt_is_reported(client, secrets_key, monkeypatch, system, url):
    headers = account_headers(client, new_account(f"unreadable-{system}"))
    client.put("/account/booking", headers=headers, json={"system_name": system, "api_url": url, "api_key": "key"})
    monkeypatch.setenv("SECRETS_KEY", Fernet.generate_key().decode())
    shown = client.get("/account/booking", headers=headers).json()
    assert shown["unreadable"] is True
    assert shown["has_api_key"] is False
    assert shown["configured"] is False


def test_a_webhook_key_the_server_can_no_longer_decrypt_is_reported(client, secrets_key, monkeypatch):
    venue = new_account("unreadable-webhook")
    headers = account_headers(client, venue)
    save = _saver(client, venue, "/account/booking")

    def shown():
        pages = [client.get(path, headers=headers).json() for path in ("/account/booking", "/account/checkfront")]
        return [(p["unreadable"], p["unreadable_credentials"], p["has_webhook_key"]) for p in pages]

    def admin_page():
        return client.get(f"/admin/users/{venue['user_id']}", cookies=admin_cookies()).text

    save(system_name="Checkfront", api_url=SYSTEMS[0][1], api_key="key", api_secret="secret")
    assert shown() == [(False, [], True)] * 2
    assert "cannot be decrypted" not in admin_page()

    monkeypatch.setenv("SECRETS_KEY", Fernet.generate_key().decode())
    assert shown() == [(True, ["api_key", "api_secret", "webhook_key"], False)] * 2
    assert "The stored API key and API secret cannot be decrypted" in admin_page()

    # With the key and secret put right, only the webhook key is left to replace
    save(system_name="Checkfront", api_key="key", api_secret="secret")
    assert shown() == [(True, ["webhook_key"], False)] * 2
    assert "The stored webhook key cannot be decrypted" in admin_page()
    assert "The stored API" not in admin_page()

    save(system_name="Checkfront", new_webhook_key=True)
    assert shown() == [(False, [], True)] * 2
    assert "cannot be decrypted" not in admin_page()


# ---------------------------------------------------------------------------
# A save changes only the fields it sends
# ---------------------------------------------------------------------------

def _saver(client, venue, route):
    """Saves fields for ``venue`` through one of the routes that store credentials."""
    if route.startswith("/admin"):
        url, auth = route.format(user_id=venue["user_id"]), {"cookies": admin_cookies()}
    else:
        url, auth = route, {"headers": account_headers(client, venue)}

    def save(**fields):
        response = client.put(url, json=fields, **auth)
        assert response.status_code == 200, response.text
        return response.json()

    return save


BOOKING_ROUTES = ["/account/booking", "/admin/users/{user_id}/booking"]
CHECKFRONT_ROUTES = ["/account/checkfront", "/admin/users/{user_id}/checkfront"]


@pytest.mark.parametrize("route", CHECKFRONT_ROUTES + BOOKING_ROUTES)
def test_a_checkfront_save_with_only_a_new_webhook_key_keeps_everything_else(
    client, secrets_key, sent_credentials, route,
):
    venue = new_account(f"partial-{route}")
    headers = account_headers(client, venue)
    save = _saver(client, venue, route)
    system = {"system_name": "Checkfront"} if route in BOOKING_ROUTES else {}
    first = save(
        **system, api_url="https://venue.checkfront.com/api/3.0", api_key="key", api_secret="secret",
        player_field_keys="thrower_1, thrower_2",
    )
    second = save(**system, new_webhook_key=True)
    assert second["webhook_key"] and second["webhook_key"] != first["webhook_key"]

    shown = client.get("/account/booking", headers=headers).json()
    assert shown["configured"] is True
    assert shown["api_url"] == "https://venue.checkfront.com/api/3.0"
    assert shown["player_field_keys"] == "thrower_1, thrower_2"
    assert client.post("/account/booking/test", headers=headers).status_code == 200
    assert sent_credentials == [("key", "secret")]


@pytest.mark.parametrize("route", BOOKING_ROUTES)
def test_a_save_without_the_url_keeps_it_for_another_booking_system(client, secrets_key, sent_credentials, route):
    venue = new_account(f"partial-other-{route}")
    headers = account_headers(client, venue)
    save = _saver(client, venue, route)
    save(system_name="MyBooker", api_url="https://api.mybooker.example/bookings",
         api_key="key", api_secret="secret", player_field_keys="thrower")
    save(system_name="MyBooker", api_key="new-key")

    shown = client.get("/account/booking", headers=headers).json()
    assert shown["api_url"] == "https://api.mybooker.example/bookings"
    assert shown["player_field_keys"] == "thrower"
    assert client.post("/account/booking/test", headers=headers).status_code == 200
    assert sent_credentials == [("new-key", "secret")]


def test_a_save_without_the_url_keeps_it_for_tripworks(client, secrets_key):
    save = _saver(client, new_account("partial-tripworks"), "/account/booking")
    save(system_name="TripWorks", api_url="https://venue.tripworks.com", api_secret="token")
    kept = save(system_name="TripWorks", player_field_keys="thrower")
    assert (kept["api_url"], kept["configured"]) == ("https://venue.tripworks.com", True)


@pytest.mark.parametrize(("system", "url"), SYSTEMS)
def test_blank_fields_clear_the_url_and_player_field_keys(client, secrets_key, system, url):
    save = _saver(client, new_account(f"blank-{system}"), "/account/booking")
    save(system_name=system, api_url=url, api_key="key", api_secret="secret", player_field_keys="thrower")

    no_field_keys = save(system_name=system, api_key="", api_secret="", player_field_keys="")
    assert (no_field_keys["player_field_keys"], no_field_keys["configured"]) == ("", True)

    no_url = save(system_name=system, api_url="")
    assert (no_url["api_url"], no_url["has_api_key"], no_url["has_secret"]) == ("", False, False)


def test_retyping_the_same_systems_name_keeps_its_credentials(client, secrets_key):
    save = _saver(client, new_account("retyped-name"), "/account/booking")
    save(system_name="MyBooker", api_url=SYSTEMS[2][1], api_key="key", api_secret="secret")
    assert save(system_name=" mybooker ")["configured"] is True


SWITCHABLE = [*SYSTEMS, ("AcmeBook", "https://api.acmebook.example/bookings")]


@pytest.mark.parametrize(("before", "after"), [
    (before, after) for before in SWITCHABLE for after in SWITCHABLE if before != after
])
def test_another_booking_system_keeps_nothing_of_the_one_before(client, secrets_key, before, after):
    save = _saver(client, new_account(f"switch-{before[0]}-{after[0]}"), "/account/booking")
    save(system_name=before[0], api_url=before[1], api_key="key", api_secret="secret", player_field_keys="thrower")
    # A key entered for the new system must not go to the URL of the old one
    switched = save(system_name=after[0], api_key="new-key", api_secret="new-secret")
    assert (switched["api_url"], switched["player_field_keys"], switched["configured"]) == ("", "", False)
    assert save(system_name=before[0], api_url=before[1])["configured"] is False


# ---------------------------------------------------------------------------
# Booking system URLs must be public https
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("system", ["Checkfront", "TripWorks", "MyBooker"])
def test_a_url_that_is_not_public_https_is_refused_on_save(client, secrets_key, dns, system):
    dns["internal.example"] = ["10.1.2.3"]
    dns["half-internal.example"] = ["93.184.216.34", "169.254.169.254"]
    dns["mapped.example"] = ["::ffff:192.168.1.1"]
    dns["site-local.example"] = ["fec0::1"]
    dns["nowhere.example"] = []
    venue = new_account(f"private-url-{system}")
    headers = account_headers(client, venue)
    for url in (
        "http://venue.example/api",
        "https://127.0.0.1/api",
        "https://[::1]/api",
        "https://internal.example/api",
        "https://half-internal.example/api",
        "https://mapped.example/api",
        "https://site-local.example/api",
        "https://[feff::1]/api",
        "https://nowhere.example/api",
        "https://",
        "https://venue.example:port/api",
    ):
        body = {"system_name": system, "api_url": url, "api_key": "key", "api_secret": "secret"}
        by_admin = client.put(f"/admin/users/{venue['user_id']}/booking", cookies=admin_cookies(), json=body)
        for refused in (client.put("/account/booking", headers=headers, json=body), by_admin):
            assert refused.status_code == 409, f"{url}: {refused.text}"
            assert "booking API" in refused.json()["detail"]
    assert client.get("/account/booking", headers=headers).json()["configured"] is False


def test_the_checkfront_settings_refuse_a_private_url_too(client, secrets_key):
    headers = account_headers(client, new_account("private-checkfront"))
    refused = client.put("/account/checkfront", headers=headers, json={
        "api_url": "https://10.0.0.8/api/3.0", "api_key": "key", "api_secret": "secret",
    })
    assert refused.status_code == 409


@pytest.fixture
def network(monkeypatch):
    """What reaches the network. ``network.answer`` is the reply to each request."""
    class Network:
        def __init__(self):
            self.requests: list[httpx.Request] = []
            self.answer = lambda request: httpx.Response(200, json={"bookings": []})

    fake = Network()

    async def handle(self, request):
        fake.requests.append(request)
        return fake.answer(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return fake


def _connect(client, name, system, url):
    headers = account_headers(client, new_account(name))
    saved = client.put("/account/booking", headers=headers, json={
        "system_name": system, "api_url": url, "api_key": "key", "api_secret": "secret",
    })
    assert saved.status_code == 200, saved.text
    return headers


ON_OWN_DOMAIN = [
    ("Checkfront", "https://book.venue.example/api/3.0"),
    ("TripWorks", "https://book.venue.example"),
    ("MyBooker", "https://book.venue.example/bookings"),
]


@pytest.mark.parametrize(("system", "url"), ON_OWN_DOMAIN)
def test_a_host_that_later_resolves_to_a_private_address_is_not_called(
    client, secrets_key, dns, network, system, url,
):
    headers = _connect(client, f"rebound-{system}", system, url)
    dns["book.venue.example"] = ["10.1.2.3"]
    paths = ["/account/booking/test", "/integrations/booking/sync"]
    if system == "Checkfront":
        paths += ["/account/checkfront/test", "/integrations/checkfront/sync"]
    for path in paths:
        refused = client.post(path, headers=headers)
        assert refused.status_code == 502, path
        assert "must be a public address" in refused.json()["detail"], path
    assert network.requests == []


@pytest.mark.parametrize(("system", "url"), ON_OWN_DOMAIN)
def test_a_request_goes_to_the_address_that_was_checked(client, secrets_key, dns, network, system, url):
    dns["book.venue.example"] = ["93.184.216.40"]
    headers = _connect(client, f"pinned-{system}", system, url)
    assert client.post("/account/booking/test", headers=headers).status_code == 200
    (request,) = network.requests
    assert request.url.host == "93.184.216.40"
    # The booking system still sees its own name, in the request and in TLS
    assert request.headers["host"] == "book.venue.example"
    assert request.extensions["sni_hostname"] == "book.venue.example"


def test_a_second_address_is_tried_when_the_first_does_not_connect(client, secrets_key, dns, network):
    dns["book.venue.example"] = ["2606:4700::1", "93.184.216.40"]
    headers = _connect(client, "two-addresses", *ON_OWN_DOMAIN[0])

    def answer(request):
        if request.url.host == "2606:4700::1":
            raise httpx.ConnectError("no route to host")
        return httpx.Response(200, json={})

    network.answer = answer
    assert client.post("/account/booking/test", headers=headers).status_code == 200
    assert [request.url.host for request in network.requests] == ["2606:4700::1", "93.184.216.40"]


@pytest.mark.parametrize(("system", "url"), ON_OWN_DOMAIN)
def test_a_redirect_to_a_private_host_is_not_followed(client, secrets_key, network, system, url):
    headers = _connect(client, f"redirect-{system}", system, url)
    network.answer = lambda request: httpx.Response(302, headers={"location": "https://127.0.0.1/hidden"})
    for path in ("/account/booking/test", "/integrations/booking/sync"):
        assert client.post(path, headers=headers).status_code == 502, path
    assert {request.url.host for request in network.requests} == {"93.184.216.34"}


def _redirected_to(client, network, name, location):
    """The request to ``location``, which the Venue's booking system redirects to."""  # glossary-ok: the HTTP header
    headers = _connect(client, name, *ON_OWN_DOMAIN[2])
    replies = [httpx.Response(302, headers={"location": location}), httpx.Response(200, json=[])]
    network.answer = lambda request: replies.pop(0)
    assert client.post("/account/booking/test", headers=headers).status_code == 200
    first, second = network.requests
    assert first.headers["x-api-key"] == "key" and "authorization" in first.headers
    return second


@pytest.mark.parametrize("location", [
    "https://elsewhere.example/bookings",
    "//elsewhere.example/bookings",
    "https://book.venue.example:8443/bookings",
    "https://book.venue.example.elsewhere.example/bookings",
])
def test_a_redirect_to_another_origin_gets_no_credentials(client, secrets_key, network, location):
    redirected = _redirected_to(client, network, "redirect-away", location)
    assert not {"authorization", "x-api-key"} & set(redirected.headers)
    assert redirected.headers["accept"] == "application/json"


@pytest.mark.parametrize("location", ["/v2/bookings", "https://BOOK.venue.example:443/v2/bookings"])
def test_a_redirect_within_the_same_origin_keeps_the_credentials(client, secrets_key, network, location):
    redirected = _redirected_to(client, network, "redirect-within", location)
    assert redirected.headers["x-api-key"] == "key" and "authorization" in redirected.headers


def test_credentials_stay_dropped_after_a_redirect_to_another_origin(client, secrets_key, network):
    headers = _connect(client, "redirect-back", *ON_OWN_DOMAIN[2])
    replies = [
        httpx.Response(302, headers={"location": "https://elsewhere.example/a"}),
        httpx.Response(302, headers={"location": "https://book.venue.example/chosen-by-elsewhere"}),
        httpx.Response(200, json=[]),
    ]
    network.answer = lambda request: replies.pop(0)
    assert client.post("/account/booking/test", headers=headers).status_code == 200
    assert ["authorization" in request.headers for request in network.requests] == [True, False, False]
