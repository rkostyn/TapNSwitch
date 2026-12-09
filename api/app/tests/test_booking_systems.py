"""A venue types its booking system. Checkfront and TripWorks import; other names are kept."""
import pytest
from cryptography.fernet import Fernet

from app.db.mongo import DB_NAME
from app.integrations.tripworks.manifest import manifest_order_to_booking
from app.tests.fakes import _matches_filter
from app.tests.test_venue_accounts import _fake_mongo, _headers, _new_account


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
    durham = _new_account("durham")
    headers = _headers(client, durham)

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
    synced = client.post("/integrations/booking/sync", headers=headers)
    assert synced.status_code == 200, synced.text
    assert synced.json()["synced"] == 1
    event = synced.json()["events"][0]
    assert event["source"] == "booking"
    assert event["booking_system"] == "TripWorks"
    assert event["owner"] == durham["user_id"]
    assert event["players"] == ["Maria Gonzalez", "Luis Gonzalez"]
    assert event["checkfront_booking_code"] == "TW-48213"

    active = client.get("/event/checkfront/active", headers=headers, params={"date": "2026-12-01"}).json()
    assert event["event_id"] in [row["event_id"] for row in active]


def test_any_named_booking_system_imports_its_list(client, secrets_key, monkeypatch):
    venue = _new_account("other-system")
    headers = _headers(client, venue)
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

    from app.integrations.booking_feed import BookingFeedClient

    async def fake_list(self):
        return [{
            "id": "fh-1",
            "code": "FH-100",
            "customer_name": "Avery Lane",
            "guests": ["Avery Lane", "Blair Lane"],
            "item": "Yellow Lane",
        }]

    monkeypatch.setattr(BookingFeedClient, "list_bookings", fake_list)
    synced = client.post("/integrations/booking/sync", headers=headers)
    assert synced.status_code == 200, synced.text
    event = synced.json()["events"][0]
    assert event["source"] == "booking"
    assert event["booking_system"] == "FareHarbor"
    assert event["players"] == ["Avery Lane", "Blair Lane"]
    assert event["checkfront_booking_code"] == "FH-100"

    cleared = client.delete("/account/booking", headers=headers)
    assert cleared.status_code == 200
    assert cleared.json()["configured"] is False


def test_typing_checkfront_still_connects_checkfront(client, secrets_key):
    venue = _new_account("typed-checkfront")
    headers = _headers(client, venue)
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


def test_booking_filter_matches_tripworks_events():
    assert _matches_filter(
        {"source": "tripworks", "is_finished": False},
        {"source": {"$in": ["checkfront", "tripworks", "booking"]}, "is_finished": False},
    )
