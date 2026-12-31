"""
Retried scoring writes against a real MongoDB (the ``mongo`` marker).

A Client on venue Wi-Fi may send the same Throw or Round twice, or twice at
once. The client-minted ids (and a Round's Match and sequence) are idempotency
keys: the second write returns what the first stored. These tests skip unless
TEST_MONGODB_URI points at a disposable MongoDB; CI's ``api-mongo`` job runs them.
"""
import asyncio

import pytest
from pymongo.errors import DuplicateKeyError

from app.db.indexes import ensure_indexes
from app.db.mongo import DB_NAME
from app.models.round import RoundCreate
from app.models.throw import ThrowSubmit
from app.repositories.documents import new_match_document
from app.repositories.match_repository import MatchRepository
from app.repositories.round_repository import RoundRepository
from app.repositories.throw_repository import ThrowRepository
from app.services.errors import ConflictError
from app.services.tournament import GHOST_PLAYER_ID

pytestmark = pytest.mark.mongo


def _throw(throw_id: str = "t-1", match_id: str = "m-1") -> ThrowSubmit:
    return ThrowSubmit(throw_id=throw_id, player_id="p1", round_id="r-1", match_id=match_id, points=3)


async def _stored(mongo_client, collection_name: str, **query) -> list[dict]:
    collection = await mongo_client.get_collection(DB_NAME, collection_name)
    return await collection.find(query, {"_id": 0}).to_list()


async def test_submitting_the_same_throw_id_twice_stores_one_throw(real_mongo):
    repo = ThrowRepository(real_mongo)

    first = await repo.submit_throw(_throw())
    second = await repo.submit_throw(_throw())

    assert first == {"throw_id": "t-1", "created": True}
    assert second == {"throw_id": "t-1", "created": False}
    assert len(await _stored(real_mongo, "throws", match_id="m-1")) == 1


async def test_the_same_throw_submitted_twice_at_once_stores_one_throw(real_mongo):
    repo = ThrowRepository(real_mongo)

    results = await asyncio.gather(*(repo.submit_throw(_throw()) for _ in range(5)))

    assert all(r["throw_id"] == "t-1" for r in results)
    assert [r["created"] for r in results].count(True) == 1
    assert len(await _stored(real_mongo, "throws", match_id="m-1")) == 1


async def test_a_throw_id_stored_for_another_match_is_refused(real_mongo):
    repo = ThrowRepository(real_mongo)
    await repo.submit_throw(_throw(match_id="m-1"))

    with pytest.raises(ConflictError):
        await repo.submit_throw(_throw(match_id="m-2"))
    assert await _stored(real_mongo, "throws", match_id="m-2") == []


def _round(round_id: str | None = "r-1", match_id: str = "m-1", sequence: int = 1) -> RoundCreate:
    return RoundCreate(round_id=round_id, match_id=match_id, player_1_id="p1", player_2_id="p2", sequence=sequence)


async def test_creating_the_same_round_id_twice_returns_the_existing_round(real_mongo):
    repo = RoundRepository(real_mongo)

    first = await repo.create_round(_round())
    second = await repo.create_round(_round())

    assert second.round_id == first.round_id == "r-1"
    assert len(await _stored(real_mongo, "rounds", match_id="m-1")) == 1


async def test_creating_a_round_at_a_taken_sequence_returns_the_existing_round(real_mongo):
    repo = RoundRepository(real_mongo)

    first = await repo.create_round(_round("r-1"))
    second = await repo.create_round(_round("r-2"))

    assert second.round_id == first.round_id == "r-1"
    assert len(await _stored(real_mongo, "rounds", match_id="m-1")) == 1


async def test_the_same_round_created_by_two_clients_at_once_is_stored_once(real_mongo):
    repo = RoundRepository(real_mongo)

    rounds = await asyncio.gather(*(repo.create_round(_round(f"r-{i}")) for i in range(5)))

    assert len({r.round_id for r in rounds}) == 1
    assert len(await _stored(real_mongo, "rounds", match_id="m-1")) == 1


async def test_the_unique_index_refuses_a_twin_round(real_mongo):
    rounds = await real_mongo.get_collection(DB_NAME, "rounds")
    await rounds.insert_one({"round_id": "r-1", "match_id": "m-1", "sequence": 1})

    with pytest.raises(DuplicateKeyError):
        await rounds.insert_one({"round_id": "r-2", "match_id": "m-1", "sequence": 1})
    await rounds.insert_one({"round_id": "r-3", "match_id": "m-2", "sequence": 1})


async def test_a_round_id_stored_for_another_match_is_refused(real_mongo):
    repo = RoundRepository(real_mongo)
    await repo.create_round(_round(match_id="m-1"))

    with pytest.raises(ConflictError):
        await repo.create_round(_round(match_id="m-2"))


async def test_startup_survives_twin_rounds_from_before_the_unique_index(real_mongo):
    rounds = await real_mongo.get_collection(DB_NAME, "rounds")
    await rounds.drop_indexes()
    await rounds.insert_many([
        {"round_id": "a", "match_id": "m-1", "sequence": 1},
        {"round_id": "b", "match_id": "m-1", "sequence": 1},
    ])

    await ensure_indexes(real_mongo)

    keys = {tuple(index["key"]) for index in (await rounds.index_information()).values()}
    assert (("round_id", 1),) in keys
    assert (("match_id", 1), ("sequence", 1)) not in keys


async def test_ensuring_the_same_match_id_concurrently_stores_one_match(real_mongo):
    repo = MatchRepository(real_mongo)
    doc = new_match_document(
        event_id="e-1",
        player_1_id="p1",
        player_2_id=GHOST_PLAYER_ID,
        sequence=1,
        match_type="swiss",
        rounds_per_match=3,
    )
    doc["match_id"] = "deterministic-ghost-1"

    created = await asyncio.gather(*(repo.ensure_match(dict(doc)) for _ in range(5)))

    assert created.count(True) == 1
    assert len(await _stored(real_mongo, "matches", match_id="deterministic-ghost-1")) == 1
