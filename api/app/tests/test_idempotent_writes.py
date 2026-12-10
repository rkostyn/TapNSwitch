"""
Retried scoring writes against a real MongoDB (the ``mongo`` marker).

A Client on venue Wi-Fi may send the same Throw or Round twice, or twice at
once. The client-minted ids (and a Round's Match and sequence) are idempotency
keys: the second write returns what the first stored. These tests skip unless
TEST_MONGODB_URI points at a disposable MongoDB; CI's ``api-mongo`` job runs them.
"""
import asyncio

import pytest

from app.db.mongo import DB_NAME
from app.models.throw import ThrowSubmit
from app.repositories.throw_repository import ThrowRepository
from app.services.errors import ConflictError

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

    assert first == second == {"throw_id": "t-1"}
    assert len(await _stored(real_mongo, "throws", match_id="m-1")) == 1


async def test_the_same_throw_submitted_twice_at_once_stores_one_throw(real_mongo):
    repo = ThrowRepository(real_mongo)

    results = await asyncio.gather(*(repo.submit_throw(_throw()) for _ in range(5)))

    assert all(r == {"throw_id": "t-1"} for r in results)
    assert len(await _stored(real_mongo, "throws", match_id="m-1")) == 1


async def test_a_throw_id_stored_for_another_match_is_refused(real_mongo):
    repo = ThrowRepository(real_mongo)
    await repo.submit_throw(_throw(match_id="m-1"))

    with pytest.raises(ConflictError):
        await repo.submit_throw(_throw(match_id="m-2"))
    assert await _stored(real_mongo, "throws", match_id="m-2") == []
