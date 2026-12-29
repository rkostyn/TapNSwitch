import base64
import ipaddress
import json
import os
import socket
import time
from datetime import UTC, datetime
from unittest.mock import patch

import bcrypt
import pytest
from fastapi.testclient import TestClient

# Set env vars before importing anything from the app so MongoClient and
# RedisClient constructors don't KeyError on missing MONGODB_URI / REDIS_URI.
os.environ.setdefault("MONGODB_URI", "mongodb://fake-host:27017")
os.environ.setdefault("REDIS_URI", "redis://fake-host:6379/0")

# The cheapest password hashing bcrypt allows, also set before the app is
# imported: at full strength, tests that sign in a lot take minutes.
_gensalt = bcrypt.gensalt
bcrypt.gensalt = lambda rounds=4, prefix=b"2b": _gensalt(4, prefix)

from app.db.mongo import DB_NAME
from app.dependencies import ADMIN_TOKEN_PREFIX, get_mongo_client, get_redis_client  # noqa: E402
from app.main import app  # noqa: E402
from app.tests.fakes import FakeMongoClient, FakeRedisClient  # noqa: E402
from app.tests.real_mongo import close_real_mongo, open_real_mongo, test_mongodb_uri  # noqa: E402
from app.token_hash import token_hash  # noqa: E402

# ---------------------------------------------------------------------------
# Shared fake instances — single instances used for the entire test session
# ---------------------------------------------------------------------------
_fake_mongo = FakeMongoClient()
_fake_redis = FakeRedisClient()

# Override FastAPI dependency injection so all route handlers receive fakes
app.dependency_overrides[get_mongo_client] = lambda: _fake_mongo
app.dependency_overrides[get_redis_client] = lambda: _fake_redis


# What a browser on the admin panel sends: the panel refuses changes without it.
# Give it to any TestClient that uses /admin.
OWN_ORIGIN = {"Origin": "http://testserver"}


# An Admin and their session in the admin panel, for ``helpers.admin_cookies``
ADMIN_USERNAME = "adminuser"
ADMIN_PASSWORD = "adminpassword"
ADMIN_TOKEN = "test-admin-session-token-fixed"


def seed_admin_session(token: str):
    """Sign that Admin in under a known ``token``, for longer than any test run."""
    key = f"{ADMIN_TOKEN_PREFIX}:{token_hash(token)}"
    _fake_redis._store[key] = json.dumps(ADMIN_USERNAME)
    _fake_redis._expires[key] = time.monotonic() + 86400


def _seed_test_data():
    """Synchronously pre-populate the in-memory stores with test fixtures."""
    password_hash = bcrypt.hashpw(b"testpassword", bcrypt.gensalt()).decode()
    users = _fake_mongo._get_or_create(DB_NAME, "users")
    users._docs.append({
        "user_id": "test-user-id-fixed",
        "user_name": "testuser",
        "email": "test-user@example.com",
        "password_hash": password_hash,
        "created_at": datetime.now(UTC),
        "is_admin": False,
    })
    users._docs.append({
        "user_id": "admin-user-id-fixed",
        "user_name": ADMIN_USERNAME,
        "email": "admin@test.com",
        "password_hash": bcrypt.hashpw(ADMIN_PASSWORD.encode(), bcrypt.gensalt()).decode(),
        "created_at": datetime.now(UTC),
        "is_admin": True,
    })
    seed_admin_session(ADMIN_TOKEN)


_seed_test_data()


def pytest_collection_modifyitems(config, items):
    """Skip ``mongo`` tests when no real MongoDB is configured."""
    if test_mongodb_uri():
        return
    skip = pytest.mark.skip(reason="needs a real MongoDB: set TEST_MONGODB_URI")
    for item in items:
        if "mongo" in item.keywords:
            item.add_marker(skip)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def client():
    """
    HTTP test client with the app lifespan patched so the startup code
    (index creation, health pings) uses fakes instead of real connections.
    """
    with (
        patch("app.main.MongoClient", return_value=_fake_mongo),
        patch("app.main.RedisClient", return_value=_fake_redis),
    ):
        with TestClient(app, headers=OWN_ORIGIN) as c:
            yield c


@pytest.fixture(autouse=True)
def dns(request, monkeypatch):
    """Name resolution, faked: every host is public unless a test puts its
    addresses here. An empty list is a host that doesn't resolve."""
    hosts: dict[str, list[str]] = {}
    if "mongo" in request.keywords:
        return hosts  # a real MongoDB needs real names

    def fake_getaddrinfo(host, *args, **kwargs):
        try:
            addresses = [str(ipaddress.ip_address(host))]
        except ValueError:
            addresses = hosts.get(host, ["93.184.216.34"])
        if not addresses:
            raise socket.gaierror("Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0)) for address in addresses]

    monkeypatch.setattr("socket.getaddrinfo", fake_getaddrinfo)
    return hosts


@pytest.fixture
async def mongo_client():
    """Returns the shared FakeMongoClient so tests can inspect/mutate state."""
    return _fake_mongo


@pytest.fixture
async def redis_client():
    """Returns the shared FakeRedisClient."""
    return _fake_redis


@pytest.fixture
def no_rate_limits():
    """Starts the test with no request counted yet. For tests that sign in a lot:
    ``pytestmark = pytest.mark.usefixtures("no_rate_limits")``."""
    for key in [k for k in _fake_redis._counters if k.startswith("rate_limit:")]:
        del _fake_redis._counters[key]


@pytest.fixture
def clock(redis_client):
    """Moves the time of tokens and rate limits forward; put back afterwards."""
    before = redis_client._skipped
    yield redis_client
    redis_client._skipped = before


@pytest.fixture(scope="session")
def auth_token(client):
    """Obtain a bearer token for 'testuser' (pre-seeded in _seed_test_data)."""
    credentials = base64.b64encode(b"testuser:testpassword").decode()
    response = client.post("/auth/login", json={"credentials": credentials})
    assert response.status_code == 200, f"auth_token login failed: {response.text}"
    return response.json()["access_token"]


@pytest.fixture
async def real_mongo():
    """The app's MongoClient against a real MongoDB, in a fresh database with
    every index from indexes.json. Use it in tests marked ``mongo``."""
    uri = test_mongodb_uri()
    if not uri:
        pytest.skip("needs a real MongoDB: set TEST_MONGODB_URI")
    client = await open_real_mongo(uri)
    try:
        yield client
    finally:
        await close_real_mongo(client)


@pytest.fixture(params=["fake", pytest.param("real", marks=pytest.mark.mongo)])
def mongo(request):
    """The fake MongoClient, then under the ``mongo`` marker the real one."""
    if request.param == "fake":
        return FakeMongoClient()
    return request.getfixturevalue("real_mongo")
