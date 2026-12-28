"""A production deploy: what stops it starting, and how the app it serves is locked down."""
import importlib.util
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import app.main
from app.tests.fakes import FakeMongoClient, FakeRedisClient

GOOD = {
    "ENV": "production",
    "MONGODB_URI": "mongodb://tapnswitch:m0ngo-pw@mongo:27017/?authSource=admin",
    "REDIS_URI": "redis://:r3dis-pw@redis:6379/0",
    "INITIAL_ADMIN_PASSWORD": "adm1n-pw",
    "SECRETS_KEY": "s3crets-key",
    "APP_URL": "https://scores.test",
}
VARS = [*GOOD, "CORS_ORIGINS", "METRICS_TOKEN", "TRUSTED_PROXIES"]


@pytest.fixture
def deploy(monkeypatch):
    """Load the API afresh, as a new process would, with only these variables set."""
    def load(**env):
        for name in VARS:
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        spec = importlib.util.spec_from_file_location("deployed_main", app.main.__file__)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    return load


def start(module) -> None:
    with (
        patch.object(module, "MongoClient", return_value=FakeMongoClient()),
        patch.object(module, "RedisClient", return_value=FakeRedisClient()),
        TestClient(module.app) as client,
    ):
        assert client.get("/startup-check").status_code == 200


def refusal(module) -> str:
    """The error that stops the API starting, having touched neither database."""
    with (
        patch.object(module, "MongoClient") as mongo,
        patch.object(module, "RedisClient") as redis,
        pytest.raises(RuntimeError) as error,
        TestClient(module.app),
    ):
        pass
    mongo.assert_not_called()
    redis.assert_not_called()
    return str(error.value)


# ---------------------------------------------------------------------------
# Starting up
# ---------------------------------------------------------------------------

def test_production_starts_with_real_secrets(deploy):
    start(deploy(**GOOD))


@pytest.mark.parametrize("setting,env", [
    ("INITIAL_ADMIN_PASSWORD", {"INITIAL_ADMIN_PASSWORD": ""}),
    ("INITIAL_ADMIN_PASSWORD", {"INITIAL_ADMIN_PASSWORD": "changeme"}),
    ("SECRETS_KEY", {"SECRETS_KEY": " "}),
    ("SECRETS_KEY", {"SECRETS_KEY": "changeme"}),
    ("MONGO_PASSWORD", {"MONGODB_URI": ""}),
    ("MONGO_PASSWORD", {"MONGODB_URI": "mongodb://mongo:27017/"}),
    ("MONGO_PASSWORD", {"MONGODB_URI": "mongodb://tapnswitch:@mongo:27017/?authSource=admin"}),
    ("MONGO_PASSWORD", {"MONGODB_URI": "mongodb://tapnswitch:changeme@a:27017,b:27017/?authSource=admin"}),
    ("MONGO_PASSWORD", {"MONGODB_URI": "mongodb://tapnswitch:change%6De@mongo:27017/"}),
    ("REDIS_PASSWORD", {"REDIS_URI": ""}),
    ("REDIS_PASSWORD", {"REDIS_URI": "redis://redis:6379/0"}),
    ("REDIS_PASSWORD", {"REDIS_URI": "redis://:@redis:6379/0"}),
    ("REDIS_PASSWORD", {"REDIS_URI": "redis://:changeme@redis:6379/0"}),
])
def test_production_refuses_an_empty_or_example_secret(deploy, setting, env):
    message = refusal(deploy(**{**GOOD, **env}))
    assert setting in message
    others = {"INITIAL_ADMIN_PASSWORD", "SECRETS_KEY", "MONGO_PASSWORD", "REDIS_PASSWORD", "CORS_ORIGINS"} - {setting}
    assert not [name for name in others if name in message]


def test_the_refusal_names_every_failing_setting_and_no_value(deploy):
    message = refusal(deploy(ENV="production", INITIAL_ADMIN_PASSWORD="changeme",
                             MONGODB_URI="mongodb://tapnswitch:changeme@mongo:27017/",
                             REDIS_URI="redis://:r3dis-pw@redis:6379/0"))
    for name in ("INITIAL_ADMIN_PASSWORD", "MONGO_PASSWORD", "SECRETS_KEY", "CORS_ORIGINS", "APP_URL"):
        assert name in message
    assert "REDIS_PASSWORD" not in message
    assert "changeme" not in message and "r3dis-pw" not in message


@pytest.mark.parametrize("env", [
    {"APP_URL": ""},
    {"APP_URL": "", "CORS_ORIGINS": " , "},
    {"APP_URL": "scores.test"},
    {"CORS_ORIGINS": "*"},
    {"CORS_ORIGINS": "https://a.test,*"},
])
def test_production_refuses_missing_or_wildcard_origins(deploy, env):
    assert "CORS_ORIGINS" in refusal(deploy(**{**GOOD, **env}))


@pytest.mark.parametrize("name", ["Production", "PRODUCTION", " production ", "prod", "staging"])
def test_anything_but_development_is_held_to_production_rules(deploy, name):
    assert "SECRETS_KEY" in refusal(deploy(**{**GOOD, "ENV": name, "SECRETS_KEY": ""}))


@pytest.mark.parametrize("env", [{}, {"ENV": ""}, {"ENV": "Development"}])
def test_development_starts_without_setup(deploy, env):
    start(deploy(**env))


# ---------------------------------------------------------------------------
# CORS, HSTS and the API docs
# ---------------------------------------------------------------------------

def allowed_origin(module, origin: str) -> str | None:
    response = TestClient(module.app).get("/startup-check", headers={"Origin": origin})
    return response.headers.get("Access-Control-Allow-Origin")


def test_production_cors_allows_only_the_configured_origins(deploy):
    module = deploy(**{**GOOD, "CORS_ORIGINS": "https://a.test, https://b.test/"})
    assert allowed_origin(module, "https://a.test") == "https://a.test"
    assert allowed_origin(module, "https://b.test") == "https://b.test"
    assert allowed_origin(module, "https://scores.test") is None
    assert allowed_origin(module, "https://evil.test") is None


@pytest.mark.parametrize("app_url", [
    "https://scores.test", "https://scores.test/", "https://Scores.test:443/app",
])
def test_production_cors_falls_back_to_the_app_url(deploy, app_url):
    module = deploy(**{**GOOD, "APP_URL": app_url})
    assert allowed_origin(module, "https://scores.test") == "https://scores.test"
    assert allowed_origin(module, "https://evil.test") is None


def test_development_cors_is_a_wildcard_until_origins_are_set(deploy):
    assert allowed_origin(deploy(), "http://localhost:5173") == "*"
    module = deploy(CORS_ORIGINS="http://localhost:5173")
    assert allowed_origin(module, "http://localhost:5173") == "http://localhost:5173"
    assert allowed_origin(module, "https://evil.test") is None


# Swagger UI, ReDoc and the schema both are built from
DOCS = ("/", "/redoc", "/openapi.json")


def test_hsts_is_sent_and_docs_are_off_only_in_production(deploy):
    production = TestClient(deploy(**GOOD).app)
    assert "max-age=" in production.get("/startup-check").headers["Strict-Transport-Security"]
    assert [production.get(path).status_code for path in DOCS] == [404, 404, 404]
    development = TestClient(deploy().app)
    assert "Strict-Transport-Security" not in development.get("/startup-check").headers
    assert [development.get(path).status_code for path in DOCS] == [200, 200, 200]


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("env", [{}, GOOD, {"METRICS_TOKEN": " "}])
def test_metrics_are_off_without_a_token(deploy, env):
    http = TestClient(deploy(**env).app)
    assert http.get("/metrics").status_code == 404
    assert http.get("/metrics", headers={"Authorization": "Bearer "}).status_code == 404


@pytest.mark.parametrize("authorization", [
    None, "Bearer wrong", "Bearer ", "metr1cs-token", "Basic metr1cs-token", "Bearer metr1cs-token-and-more",
    b"Bearer \xe9",
])
def test_metrics_refuse_a_missing_or_wrong_token(deploy, authorization):
    http = TestClient(deploy(**GOOD, METRICS_TOKEN="metr1cs-token").app)
    response = http.get("/metrics", headers={"Authorization": authorization} if authorization else {})
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert "http_request" not in response.text


def test_metrics_answer_the_token(deploy):
    http = TestClient(deploy(**GOOD, METRICS_TOKEN="metr1cs-token").app)
    response = http.get("/metrics", headers={"Authorization": "Bearer metr1cs-token"})
    assert response.status_code == 200
    assert "# HELP" in response.text
