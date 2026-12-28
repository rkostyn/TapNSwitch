"""A venue types its booking system. Checkfront and TripWorks import; other names are kept."""
import pytest
from cryptography.fernet import Fernet

from app.db.mongo import DB_NAME
from app.integrations.tripworks.manifest import manifest_order_to_booking
from app.tests.conftest import _fake_mongo, _fake_redis
from app.tests.fakes import _matches_filter
from app.tests.helpers import account_headers, new_account


@pytest.fixture(autouse=True)
def _no_rate_limits():
    """These tests sign in a lot; the per-minute limits are tested elsewhere."""
    for key in [k for k in _fake_redis._counters if k.startswith("rate_limit:")]:
        del _fake_redis._counters[key]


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
    assert stored()["api_key"] == "new-key"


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


def test_a_private_booking_url_is_refused(monkeypatch):
    from app.integrations.booking_feed import BookingFeedError, assert_public_https

    with pytest.raises(BookingFeedError):
        assert_public_https("https://127.0.0.1/bookings")
    with pytest.raises(BookingFeedError):
        assert_public_https("http://example.com/bookings")

    def fake_getaddrinfo(host, *args, **kwargs):
        address = "10.1.2.3" if host == "internal.example" else "93.184.216.34"
        return [(2, 1, 6, "", (address, 0))]

    monkeypatch.setattr("app.integrations.booking_feed.socket.getaddrinfo", fake_getaddrinfo)
    with pytest.raises(BookingFeedError):
        assert_public_https("https://internal.example/bookings")
    assert_public_https("https://example.com/bookings")


@pytest.mark.asyncio
async def test_a_redirect_to_a_private_host_is_not_followed(monkeypatch):
    import httpx

    from app.integrations.booking_feed import BookingFeedError, _get_public

    def fake_getaddrinfo(host, *args, **kwargs):
        address = "127.0.0.1" if host == "127.0.0.1" else "93.184.216.34"
        return [(2, 1, 6, "", (address, 0))]

    monkeypatch.setattr("app.integrations.booking_feed.socket.getaddrinfo", fake_getaddrinfo)

    class Client:
        def __init__(self):
            self.urls: list[str] = []

        async def get(self, url, **kwargs):
            self.urls.append(url)
            return httpx.Response(
                302,
                headers={"location": "https://127.0.0.1/hidden"},
                request=httpx.Request("GET", url),
            )

    feed = Client()
    with pytest.raises(BookingFeedError):
        await _get_public(feed, "https://example.com/bookings")
    assert feed.urls == ["https://example.com/bookings"]


def test_booking_filter_matches_tripworks_events():
    assert _matches_filter(
        {"source": "tripworks", "is_finished": False},
        {"source": {"$in": ["checkfront", "tripworks", "booking"]}, "is_finished": False},
    )
