"""
Index behaviour against a real MongoDB (the ``mongo`` marker).

The fakes ignore indexes, so unique constraints, TTL and duplicate-key
branches are only exercised here. These tests skip unless TEST_MONGODB_URI
points at a disposable MongoDB; CI's ``api-mongo`` job runs them.
"""
import pytest
from pymongo.errors import DuplicateKeyError

from app.db.mongo import DB_NAME

pytestmark = pytest.mark.mongo


async def test_unique_index_rejects_a_second_user_with_the_same_user_name(real_mongo):
    users = await real_mongo.get_collection(DB_NAME, "users")
    await users.insert_one({"user_name": "ana", "email": "ana@example.com"})

    with pytest.raises(DuplicateKeyError):
        await users.insert_one({"user_name": "ana", "email": "other@example.com"})


ONE_YEAR_SECONDS = 365 * 24 * 60 * 60


@pytest.mark.parametrize("collection_name", ["events", "matches", "rounds", "throws"])
async def test_scoring_data_expires_one_year_after_its_timestamp(real_mongo, collection_name):
    collection = await real_mongo.get_collection(DB_NAME, collection_name)
    info = await collection.index_information()

    ttl = [(index["key"], index["expireAfterSeconds"]) for index in info.values() if "expireAfterSeconds" in index]
    assert ttl == [([("timestamp", 1)], ONE_YEAR_SECONDS)]
