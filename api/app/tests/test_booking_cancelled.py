"""A Booking cancelled in Checkfront after it became an Event: the Event is
flagged Booking cancelled, and taken off its Arenas while no Throw is in it."""
import pytest

from app.tests.test_admin_routes import admin_cookies
from app.tests.test_checkfront_integration import SAMPLE_BOOKING
from app.tests.test_venue_accounts import SECRETS_KEY, _headers, _new_account

CANCELLED_BOOKING = {"booking": {**SAMPLE_BOOKING["booking"], "status": "VOID"}}


@pytest.fixture
def venue(client, monkeypatch):
    """A fresh Venue with its own Checkfront webhook: (auth headers, post a Booking)."""
    monkeypatch.setenv("SECRETS_KEY", SECRETS_KEY)
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", "booking")
    account = _new_account("cancel")
    key = client.put(f"/admin/users/{account['user_id']}/checkfront", cookies=admin_cookies(), json={}).json()[
        "webhook_key"
    ]

    def post(payload):
        return client.post(
            f"/integrations/checkfront/webhook/{account['user_id']}",
            json=payload,
            headers={"X-Checkfront-Webhook-Key": key},
        )

    return _headers(client, account), post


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
