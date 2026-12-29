"""
Index behaviour against a real MongoDB (the ``mongo`` marker).

The fakes ignore indexes, so unique constraints, TTL and duplicate-key
branches are only exercised here. These tests skip unless TEST_MONGODB_URI
points at a disposable MongoDB; CI's ``api-mongo`` job runs them.
"""
import asyncio

import pytest
from pymongo.errors import DuplicateKeyError

from app.db.indexes import ensure_indexes
from app.db.mongo import DB_NAME
from app.integrations.checkfront.models import CheckfrontBooking
from app.models.event import EventCreate
from app.repositories.event_repository import EventRepository
from app.services.checkfront_events import sync_checkfront_booking
from app.services.floors import get_floor

pytestmark = pytest.mark.mongo

VENUE = "venue-user-id"


def _booking(booking_id: str = "157") -> CheckfrontBooking:
    return CheckfrontBooking(booking_id=booking_id, code="KMVQ-060314", status="PAID", customer_name="Jordan Smith")


async def _add_users(mongo_client, *user_ids: str) -> None:
    users = await mongo_client.get_collection(DB_NAME, "users")
    await users.insert_many([{"user_id": u, "user_name": u, "email": f"{u}@example.com"} for u in user_ids])


async def _checkfront_events(mongo_client, booking_id: str) -> list[dict]:
    events = await mongo_client.get_collection(DB_NAME, "events")
    return await events.find({"checkfront_booking_id": booking_id}).to_list()


async def test_importing_a_booking_twice_returns_the_event_it_already_made(real_mongo):
    repo = EventRepository(real_mongo)

    async def create():
        return await repo.create_checkfront_event(
            EventCreate(event_name="Birthday", players=["Jordan Smith"]),
            booking_id="157",
            booking_code="KMVQ-060314",
            session_key=None,
            owner=VENUE,
        )

    first, first_created = await create()
    second, second_created = await create()

    assert (first_created, second_created) == (True, False)
    assert second.event_id == first.event_id
    assert len(await _checkfront_events(real_mongo, "157")) == 1


async def test_a_booking_delivered_twice_at_once_makes_one_event(real_mongo, monkeypatch):
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", "booking")
    await _add_users(real_mongo, VENUE)
    repo = EventRepository(real_mongo)

    first, second = await asyncio.gather(
        sync_checkfront_booking(repo, _booking(), VENUE),
        sync_checkfront_booking(repo, _booking(), VENUE),
    )

    assert first.event_id == second.event_id
    assert len(await _checkfront_events(real_mongo, "157")) == 1


async def test_two_venues_can_each_import_a_booking_with_the_same_id(real_mongo, monkeypatch):
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", "booking")
    await _add_users(real_mongo, VENUE, "other-venue-id")
    repo = EventRepository(real_mongo)

    ours = await sync_checkfront_booking(repo, _booking(), VENUE)
    theirs = await sync_checkfront_booking(repo, _booking(), "other-venue-id")

    assert ours.event_id != theirs.event_id
    assert len(await _checkfront_events(real_mongo, "157")) == 2


async def test_unique_index_rejects_a_second_user_with_the_same_user_name(real_mongo):
    users = await real_mongo.get_collection(DB_NAME, "users")
    await users.insert_one({"user_name": "ana", "email": "ana@example.com"})

    with pytest.raises(DuplicateKeyError):
        await users.insert_one({"user_name": "ana", "email": "other@example.com"})


async def test_startup_survives_duplicate_checkfront_events_from_before_the_unique_index(real_mongo):
    events = await real_mongo.get_collection(DB_NAME, "events")
    await events.drop_indexes()
    twins = {"owner": VENUE, "checkfront_booking_id": "157"}
    await events.insert_many([{**twins, "event_id": "a"}, {**twins, "event_id": "b"}])

    await ensure_indexes(real_mongo)

    names = {tuple(index["key"]) for index in (await events.index_information()).values()}
    assert (("event_id", 1),) in names
    assert (("timestamp", 1),) in names


ONE_YEAR_SECONDS = 365 * 24 * 60 * 60


@pytest.mark.parametrize("collection_name", ["events", "matches", "rounds", "throws", "deleted_bookings"])
async def test_scoring_data_expires_one_year_after_its_timestamp(real_mongo, collection_name):
    collection = await real_mongo.get_collection(DB_NAME, collection_name)
    info = await collection.index_information()

    ttl = [(index["key"], index["expireAfterSeconds"]) for index in info.values() if "expireAfterSeconds" in index]
    assert ttl == [([("timestamp", 1)], ONE_YEAR_SECONDS)]


@pytest.mark.parametrize("collection_name, key, unique", [
    ("events", "owner", False),
    ("users", "user_id", True),
    ("floors", "owner", True),
    ("lane_links", "lane_uuid", True),
    ("throws", "round_id", False),
])
async def test_startup_builds_the_index_each_lookup_needs(real_mongo, collection_name, key, unique):
    collection = await real_mongo.get_collection(DB_NAME, collection_name)
    info = await collection.index_information()

    # A partial index doesn't serve every query on its key
    built = [
        index.get("unique", False) for index in info.values()
        if index["key"] == [(key, 1)] and "partialFilterExpression" not in index
    ]
    assert built == [unique]


async def test_a_floor_first_read_twice_at_once_is_made_once(real_mongo):
    await _add_users(real_mongo, VENUE)

    read = await asyncio.gather(*(get_floor(real_mongo, VENUE) for _ in range(8)))

    floors = await real_mongo.get_collection(DB_NAME, "floors")
    assert await floors.count_documents({"owner": VENUE}) == 1
    assert all(floor == read[0] for floor in read)
    links = await real_mongo.get_collection(DB_NAME, "lane_links")
    linked = {link["lane_uuid"] async for link in links.find({"owner": VENUE})}
    assert linked == {lane.lane_uuid for arena in read[0].arenas for lane in arena.lanes}
