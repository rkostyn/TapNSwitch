"""Deleting an Event made from a Booking is remembered: neither a Sync nor a
webhook creates it again. Another Booking for the same session still comes in."""
from datetime import UTC, datetime

import pytest

from app.db.mongo import DB_NAME
from app.integrations.checkfront.models import CheckfrontBooking
from app.repositories.deleted_booking_repository import DeletedBookingRepository
from app.repositories.event_repository import EventRepository
from app.repositories.user_repository import UserRepository
from app.services import cascade
from app.services.checkfront_events import sync_checkfront_booking
from app.tests.checkfront_samples import SAMPLE_BOOKING
from app.tests.fakes import FakeMongoClient
from app.tests.helpers import SECRETS_KEY, VENUE_ID, account_headers, admin_cookies, new_account

pytestmark = pytest.mark.usefixtures("no_rate_limits")

START = datetime(2026, 12, 29, 18, tzinfo=UTC)
OTHER_VENUE = "other-venue"


def _booking(booking_id="1", name="Ann", status="PAID"):
    return CheckfrontBooking(
        booking_id=booking_id, code=f"B-{booking_id}", status=status, customer_name=name,
        start_date=START, item_ids=["42"], item_skus=["evening"],
    )


@pytest.fixture(params=["fake", pytest.param("real", marks=pytest.mark.mongo)])
def mongo(request):
    if request.param == "fake":
        return FakeMongoClient()
    return request.getfixturevalue("real_mongo")


@pytest.fixture
async def repo(mongo, monkeypatch):
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", "session")
    users = await mongo.get_collection(DB_NAME, "users")
    await users.insert_many([{"user_id": u, "user_name": u, "email": u} for u in (VENUE_ID, OTHER_VENUE)])
    return EventRepository(mongo)


async def _events(repo):
    return [e.event_id for owner in (VENUE_ID, OTHER_VENUE) for e in await repo.get_open_events(owner)]


@pytest.mark.parametrize("source", ["checkfront", "tripworks", "booking"])
@pytest.mark.parametrize("group_mode", ["session", "booking"])
async def test_a_deleted_event_is_not_imported_again(repo, monkeypatch, source, group_mode):
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", group_mode)
    event = await sync_checkfront_booking(repo, _booking(), VENUE_ID, source=source)

    assert await cascade.delete_event(repo.mongo_client, event.event_id)

    assert await sync_checkfront_booking(repo, _booking(), VENUE_ID, source=source) is None
    assert await sync_checkfront_booking(repo, _booking(status="VOID"), VENUE_ID, source=source) is None
    assert await _events(repo) == []


async def test_every_booking_merged_into_the_event_is_remembered(repo):
    event = await sync_checkfront_booking(repo, _booking("1", "Ann"), VENUE_ID)
    assert (await sync_checkfront_booking(repo, _booking("2", "Ben"), VENUE_ID)).event_id == event.event_id
    await cascade.delete_event(repo.mongo_client, event.event_id)

    assert await sync_checkfront_booking(repo, _booking("1", "Ann"), VENUE_ID) is None
    assert await sync_checkfront_booking(repo, _booking("2", "Ben"), VENUE_ID) is None

    # One that was never in the deleted Event is imported, on its own
    third = await sync_checkfront_booking(repo, _booking("3", "Cat"), VENUE_ID)
    assert third.players == ["Cat"]
    assert await sync_checkfront_booking(repo, _booking("1", "Ann"), VENUE_ID) is None
    assert (await repo.get_event(third.event_id)).players == ["Cat"]


async def test_bookings_are_remembered_per_user_and_booking_system(repo):
    event = await sync_checkfront_booking(repo, _booking(), VENUE_ID)
    await cascade.delete_event(repo.mongo_client, event.event_id)

    assert await sync_checkfront_booking(repo, _booking(), OTHER_VENUE) is not None
    assert await sync_checkfront_booking(repo, _booking(), VENUE_ID, source="tripworks") is not None


async def test_bookings_are_remembered_before_anything_is_deleted(repo, monkeypatch):
    event = await sync_checkfront_booking(repo, _booking(), VENUE_ID)

    async def crash(self, event_id):
        raise RuntimeError("stopped")

    monkeypatch.setattr(EventRepository, "start_delete", crash)
    with pytest.raises(RuntimeError):
        await cascade.delete_event(repo.mongo_client, event.event_id)

    assert await DeletedBookingRepository(repo.mongo_client).is_remembered(VENUE_ID, "checkfront", "1")


async def test_a_delete_during_a_sync_of_its_booking_still_wins(repo, monkeypatch):
    event = await sync_checkfront_booking(repo, _booking(), VENUE_ID)
    default_ruleset = UserRepository.default_ruleset

    async def deleted_meanwhile(self, owner):
        """The delete runs after the Sync has checked that the Booking may come in."""
        await cascade.delete_event(repo.mongo_client, event.event_id)
        return await default_ruleset(self, owner)

    monkeypatch.setattr(UserRepository, "default_ruleset", deleted_meanwhile)

    assert await sync_checkfront_booking(repo, _booking(), VENUE_ID) is None
    assert await _events(repo) == []


async def test_deleting_a_user_remembers_nothing(repo):
    first = await sync_checkfront_booking(repo, _booking("1"), VENUE_ID)
    await cascade.delete_event(repo.mongo_client, first.event_id)
    await sync_checkfront_booking(repo, _booking("2"), VENUE_ID)

    await cascade.delete_owned_by(repo.mongo_client, VENUE_ID)

    remembered = await repo.mongo_client.get_collection(DB_NAME, "deleted_bookings")
    assert await remembered.find_one({"owner": VENUE_ID}) is None


async def test_an_import_undone_for_a_disabled_user_can_come_in_later(repo):
    users = await repo.mongo_client.get_collection(DB_NAME, "users")
    await users.update_one({"user_id": VENUE_ID}, {"$set": {"disabled": True}})
    assert await sync_checkfront_booking(repo, _booking(), VENUE_ID) is None

    await users.update_one({"user_id": VENUE_ID}, {"$set": {"disabled": False}})
    assert await sync_checkfront_booking(repo, _booking(), VENUE_ID) is not None


@pytest.mark.parametrize("deleted_in", ["app", "admin panel"])
def test_the_webhook_ignores_a_booking_whose_event_was_deleted(client, monkeypatch, deleted_in):
    monkeypatch.setenv("SECRETS_KEY", SECRETS_KEY)
    account = new_account("deleted")
    key = client.put(
        f"/admin/users/{account['user_id']}/checkfront", cookies=admin_cookies(), json={},
    ).json()["webhook_key"]

    def post():
        return client.post(
            f"/integrations/checkfront/webhook/{account['user_id']}", json=SAMPLE_BOOKING,
            headers={"X-Checkfront-Webhook-Key": key},
        )

    auth = account_headers(client, account)
    event_id = post().json()["event_id"]
    if deleted_in == "app":
        assert client.delete(f"/event/{event_id}", headers=auth).status_code == 204
    else:
        assert client.delete(f"/admin/events/{event_id}", cookies=admin_cookies()).status_code < 300

    assert post().status_code == 202
    assert client.get(f"/event/{event_id}", headers=auth).status_code == 404
    # Staff can still make an Event for them by hand
    assert client.post("/event", json={"event_name": "By hand", "players": ["Ann"]}, headers=auth).status_code == 200


def test_deleting_an_open_event_frees_its_arenas(client):
    account = new_account("frees")
    auth = account_headers(client, account)

    def on_red(name):
        body = {"event_name": name, "players": ["Ann", "Ben"], "arena_ids": ["red"]}
        return client.post("/event", json=body, headers=auth)

    first = on_red("First").json()["event_id"]
    assert on_red("Second").status_code == 409
    assert client.delete(f"/event/{first}", headers=auth).status_code == 204
    assert on_red("Second").status_code == 200


def test_a_closed_event_can_be_deleted(client):
    auth = account_headers(client, new_account("closed"))
    event_id = client.post("/event", json={"event_name": "Done", "players": ["Ann"]}, headers=auth).json()["event_id"]
    assert client.post(f"/event/{event_id}/finish", headers=auth).status_code == 200
    assert client.delete(f"/event/{event_id}", headers=auth).status_code == 204
