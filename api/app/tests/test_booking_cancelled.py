"""A Booking cancelled in Checkfront after it became an Event: the Event is
flagged Booking cancelled, and taken off its Arenas while no Throw is in it."""
import pytest

from app.services.checkfront_accounts import CheckfrontAccount
from app.services.checkfront_pull import pull_checkfront_bookings
from app.tests.helpers import SECRETS_KEY, VENUE_ID, account_headers, new_account, venue_repo
from app.tests.test_admin_routes import admin_cookies
from app.tests.test_checkfront_integration import API_BOOKING_DETAIL, API_INDEX_ENTRY, SAMPLE_BOOKING

CANCELLED_BOOKING = {"booking": {**SAMPLE_BOOKING["booking"], "status": "VOID"}}


@pytest.fixture
def venue(client, monkeypatch):
    """A fresh Venue with its own Checkfront webhook: (auth headers, post a Booking)."""
    monkeypatch.setenv("SECRETS_KEY", SECRETS_KEY)
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", "booking")
    account = new_account("cancel")
    key = client.put(f"/admin/users/{account['user_id']}/checkfront", cookies=admin_cookies(), json={}).json()[
        "webhook_key"
    ]

    def post(payload):
        return client.post(
            f"/integrations/checkfront/webhook/{account['user_id']}",
            json=payload,
            headers={"X-Checkfront-Webhook-Key": key},
        )

    return account_headers(client, account), post


def test_cancelling_an_imported_booking_flags_its_event_and_frees_its_arenas(client, venue):
    headers, post = venue
    event = post(SAMPLE_BOOKING).json()
    assert event["booking_cancelled_at"] is None
    assert client.put(f"/event/{event['event_id']}/arenas", json={"arena_ids": ["red"]}, headers=headers).status_code == 200

    response = post(CANCELLED_BOOKING)

    assert response.status_code == 200, response.text
    flagged = client.get(f"/event/{event['event_id']}", headers=headers).json()
    assert flagged["booking_cancelled_at"] is not None
    assert flagged["arena_ids"] == []
    assert flagged["is_finished"] is False


def _merged_session_event(client, venue, monkeypatch):
    """An Event two Bookings of one session were merged into: (event, the second Booking)."""
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", "session")
    headers, post = venue
    event = post(SAMPLE_BOOKING).json()
    second = {"booking": {**SAMPLE_BOOKING["booking"], "@attributes": {"booking_id": "158"}, "code": "KMVQ-060315",
                          "customer": {"name": "Alex Lee"}, "fields": {"customer_name": "Alex Lee"}}}
    assert post(second).json()["event_id"] == event["event_id"]
    assert client.put(f"/event/{event['event_id']}/arenas", json={"arena_ids": ["red"]}, headers=headers).status_code == 200
    return event, second


def test_cancelling_one_booking_merged_into_a_session_event_leaves_that_event(client, venue, monkeypatch):
    headers, post = venue
    event, second = _merged_session_event(client, venue, monkeypatch)

    assert post({"booking": {**second["booking"], "status": "VOID"}}).status_code == 200

    stored = client.get(f"/event/{event['event_id']}", headers=headers).json()
    assert stored["booking_cancelled_at"] is None
    assert stored["arena_ids"] == ["red"]


def test_cancelling_every_booking_merged_into_a_session_event_flags_that_event(client, venue, monkeypatch):
    headers, post = venue
    event, second = _merged_session_event(client, venue, monkeypatch)

    assert post({"booking": {**second["booking"], "status": "VOID"}}).status_code == 200
    assert post(CANCELLED_BOOKING).status_code == 200

    flagged = client.get(f"/event/{event['event_id']}", headers=headers).json()
    assert flagged["booking_cancelled_at"] is not None
    assert flagged["arena_ids"] == []


def test_an_event_with_throws_stays_on_its_arenas_when_its_booking_is_cancelled(client, venue):
    headers, post = venue
    event_id = post(SAMPLE_BOOKING).json()["event_id"]
    client.post(f"/event/{event_id}/player", json={"player_name": "Alex Lee"}, headers=headers)
    client.put(f"/event/{event_id}/arenas", json={"arena_ids": ["blue"]}, headers=headers)
    match = client.post(f"/event/{event_id}/swiss/generate", headers=headers).json()[0]
    _throw_once(client, headers, match)

    assert post(CANCELLED_BOOKING).status_code == 200

    flagged = client.get(f"/event/{event_id}", headers=headers).json()
    assert flagged["booking_cancelled_at"] is not None
    assert flagged["arena_ids"] == ["blue"]


def _throw_once(client, headers, match):
    pair = {k: match[k] for k in ("match_id", "player_1_id", "player_2_id")}
    round_id = client.post("/round", json={**pair, "sequence": 1}, headers=headers).json()["round_id"]
    throw = {"player_id": match["player_1_id"], "round_id": round_id, "match_id": match["match_id"],
             "event_id": match["event_id"], "points": 3}
    assert client.post("/throw/submit", json=throw, headers=headers).status_code == 200


def test_a_cancellation_for_a_booking_never_imported_is_ignored(venue):
    _, post = venue

    response = post(CANCELLED_BOOKING)

    assert response.status_code == 202
    assert response.json()["detail"] == "Booking ignored"


class _FakeCheckfront:
    """Checkfront's booking index, holding one Booking whose status can change."""

    def __init__(self, status: str):
        self.status = status

    async def list_bookings(self, *, start_date="today", status_id=None):
        return [{**API_INDEX_ENTRY, "status_id": self.status}]

    async def get_booking(self, booking_id: str, *, code: str | None = None):
        return {"booking/157": {**API_BOOKING_DETAIL["booking/157"], "status_id": self.status}}


@pytest.mark.asyncio
async def test_sync_flags_the_event_of_a_cancelled_booking(monkeypatch):
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", "booking")
    repo = venue_repo()
    checkfront = _FakeCheckfront("PAID")
    imported = (await pull_checkfront_bookings(repo, client=checkfront, account=CheckfrontAccount(owner=VENUE_ID))).events[0]
    await repo.update_event_fields(imported.event_id, {"arena_ids": ["green"]})

    checkfront.status = "VOID"
    await pull_checkfront_bookings(repo, client=checkfront, account=CheckfrontAccount(owner=VENUE_ID))

    event = await repo.get_event(imported.event_id)
    assert event.booking_cancelled_at is not None
    assert event.arena_ids == []


@pytest.mark.asyncio
async def test_sync_skips_a_cancelled_booking_never_imported(monkeypatch):
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", "booking")

    result = await pull_checkfront_bookings(venue_repo(), client=_FakeCheckfront("VOID"), account=CheckfrontAccount(owner=VENUE_ID))

    assert (result.synced, result.skipped) == (0, 1)
