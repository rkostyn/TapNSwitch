"""
A real MongoDB for tests marked ``mongo`` (see conftest.py).

Set TEST_MONGODB_URI to a disposable MongoDB (CI uses a ``mongo:8.0``
service container). Without it, ``mongo`` tests are skipped.

Each test gets its own database: the app's DB_NAME is mapped to a fresh,
uniquely named database that has every index from ``indexes.json`` and is
dropped afterwards, so repositories and services run unchanged against it.
"""
import os
import uuid

from pymongo import AsyncMongoClient

from app.db.indexes import ensure_indexes
from app.db.mongo import DB_NAME, MongoClient

TEST_MONGODB_URI_ENV = "TEST_MONGODB_URI"


def test_mongodb_uri() -> str | None:
    return os.environ.get(TEST_MONGODB_URI_ENV) or None


# Not a test, despite the name pytest would collect.
test_mongodb_uri.__test__ = False


class IsolatedMongoClient(MongoClient):
    """The app's MongoClient, pointed at a per-test copy of DB_NAME."""

    def __init__(self, uri: str):
        self.mongo_uri = uri
        self.client = AsyncMongoClient(uri, serverSelectionTimeoutMS=5000)
        self.db_name = f"{DB_NAME}_test_{uuid.uuid4().hex[:12]}"

    def _map(self, db_name: str) -> str:
        return self.db_name if db_name == DB_NAME else db_name

    async def get_database(self, db_name: str):
        return self.client[self._map(db_name)]

    async def drop_database(self, db_name: str):
        await self.client.drop_database(self._map(db_name))


async def open_real_mongo(uri: str) -> IsolatedMongoClient:
    client = IsolatedMongoClient(uri)
    await ensure_indexes(client)
    return client


async def close_real_mongo(client: IsolatedMongoClient) -> None:
    await client.drop_database(DB_NAME)
    await client.close()
