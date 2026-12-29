"""A new Event's Matches have 3 Rounds. An Event or a Match stored without a
number of Rounds is from before that, and still has 2."""
from datetime import UTC, datetime

import pytest

from app.db.mongo import DB_NAME
from app.integrations.checkfront.models import CheckfrontBooking
from app.models.match import Match
from app.services.checkfront_events import sync_checkfront_booking
from app.tests.checkfront_samples import SAMPLE_BOOKING
from app.tests.helpers import SECRETS_KEY, VENUE_ID, admin_cookies, generate, headers, new_account, venue_repo


def _event(client, token, **extra):
    body = {"event_name": "Rounds", "players": ["Ann", "Ben", "Cat", "Dov"], **extra}
    return client.post("/event", json=body, headers=headers(token)).json()


@pytest.mark.parametrize("event_type", ["standard", "tournament"])
def test_a_new_event_has_3_rounds_a_match_and_2_swiss_rounds(client, auth_token, event_type):
    event = _event(client, auth_token, event_type=event_type)

    assert (event["swiss_rounds_per_match"], event["swiss_matches_per_player"]) == (3, 2)
    assert {m["rounds_per_match"] for m in generate(client, auth_token, event["event_id"])} == {3}


@pytest.mark.parametrize("group_mode", ["booking", "session"])
def test_an_event_from_a_checkfront_webhook_has_3_rounds_a_match(client, monkeypatch, group_mode):
    monkeypatch.setenv("SECRETS_KEY", SECRETS_KEY)
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", group_mode)
    account = new_account("rounds")
    key = client.put(
        f"/admin/users/{account['user_id']}/checkfront", cookies=admin_cookies(), json={},
    ).json()["webhook_key"]

    event = client.post(
        f"/integrations/checkfront/webhook/{account['user_id']}", json=SAMPLE_BOOKING,
        headers={"X-Checkfront-Webhook-Key": key},
    ).json()

    assert (event["swiss_rounds_per_match"], event["swiss_matches_per_player"]) == (3, 2)


def test_an_event_made_in_the_admin_panel_has_3_rounds_a_match(client, mongo_client):
    form = {"event_name": "Panel rounds", "players": "Ann, Ben"}
    client.post("/admin/events/create", data=form, cookies=admin_cookies(), follow_redirects=False)

    (stored,) = [d for d in mongo_client._get_or_create(DB_NAME, "events")._docs if d["event_name"] == "Panel rounds"]
    assert stored["swiss_rounds_per_match"] == 3


def test_a_match_created_on_its_own_has_3_rounds(client, auth_token):
    pair = {"player_1_id": "a", "player_2_id": "b", "sequence": 1}
    assert client.post("/match", json=pair, headers=headers(auth_token)).json()["rounds_per_match"] == 3


def test_an_event_stored_without_its_rounds_still_has_2(client, auth_token, mongo_client):
    mongo_client._get_or_create(DB_NAME, "events")._docs.append({
        "event_id": "before-rounds", "owner": "test-user-id-fixed", "event_name": "Old", "is_finished": False,
        "players": ["Ann", "Ben"], "timestamp": datetime.now(UTC),
    })

    event = client.get("/event/before-rounds", headers=headers(auth_token)).json()

    assert (event["swiss_rounds_per_match"], event["swiss_matches_per_player"]) == (2, 2)
    assert {m["rounds_per_match"] for m in generate(client, auth_token, "before-rounds")} == {2}


def test_a_match_stored_without_its_rounds_still_has_2():
    assert Match(match_id="m", sequence=1, timestamp=datetime.now(UTC)).rounds_per_match == 2


async def test_syncing_a_booking_again_keeps_its_events_rounds(monkeypatch):
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", "booking")
    repo = venue_repo()
    booking = CheckfrontBooking(booking_id="157", code="KMVQ", status="PAID", customer_name="Jordan Smith")
    event = await sync_checkfront_booking(repo, booking, VENUE_ID)
    await repo.update_event_fields(event.event_id, {"swiss_rounds_per_match": 2})

    assert (await sync_checkfront_booking(repo, booking, VENUE_ID)).swiss_rounds_per_match == 2
