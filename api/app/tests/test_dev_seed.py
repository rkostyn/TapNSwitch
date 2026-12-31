"""Development mock events."""
import random

import bcrypt

from app.bootstrap.dev_seed import MOCK_EVENTS, SEED_FIELD, seed_dev_events
from app.db.mongo import DB_NAME
from app.repositories.match_repository import MatchRepository
from app.tests.fakes import FakeMongoClient, FakeRedisClient


async def _mongo_with_admin():
    mongo = FakeMongoClient()
    users = await mongo.get_collection(DB_NAME, "users")
    await users.insert_one({"user_id": "admin-id", "user_name": "admin", "is_admin": True,
                            "password_hash": bcrypt.hashpw(b"x", bcrypt.gensalt(4)).decode()})
    return mongo


async def test_nothing_outside_development(monkeypatch):
    monkeypatch.setenv("ENV", "production")
    assert await seed_dev_events(await _mongo_with_admin(), FakeRedisClient()) == 0


async def test_mock_events_are_made_and_replaced_on_each_start(monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("INITIAL_ADMIN_USERNAME", "admin")
    mongo = await _mongo_with_admin()
    events = await mongo.get_collection(DB_NAME, "events")
    await events.insert_one({"event_id": "real", "owner": "admin-id", "players": ["Keep", "Me"], "timestamp": "x"})

    assert await seed_dev_events(mongo, FakeRedisClient(), random.Random(1)) == 6
    first = {d["event_id"] for d in events._docs if d.get(SEED_FIELD)}
    assert await seed_dev_events(mongo, FakeRedisClient(), random.Random(2)) == 6
    second = [d for d in events._docs if d.get(SEED_FIELD)]
    assert len(second) == 6 and first.isdisjoint(d["event_id"] for d in second)
    assert any(d["event_id"] == "real" for d in events._docs)  # other events untouched

    by_name = {d["event_name"]: d for d in second}
    small, big = by_name["Mock Birthday Party"], by_name["Mock Office Outing"]
    mini, league = by_name["Mock Mini Tournament"], by_name["Mock League Night"]
    assert all(d["owner"] == "admin-id" for d in second)
    assert (len(small["players"]), len(big["players"])) == (3, 10)
    assert small["pairing_style"] == big["pairing_style"] == "round_robin"
    assert (len(mini["players"]), mini["swiss_matches_per_player"], mini["swiss_rounds_per_match"]) == (5, 2, 2)
    assert (len(league["players"]), league["swiss_matches_per_player"], league["swiss_rounds_per_match"]) == (25, 5, 3)
    assert mini["bracket_size"] == league["bracket_size"] == 8
    assert mini["pairing_style"] == league["pairing_style"] == "swiss"
    assert len(set(league["players"])) == 25

    repo = MatchRepository(mongo)
    assert len(await repo.get_matches_by_event(small["event_id"])) == 3      # round robin, all at once
    assert len(await repo.get_matches_by_event(league["event_id"])) == 13    # Swiss Round 1: 12 + a Ghost Match
    assert len(MOCK_EVENTS) == 6

    # Two Urban events, so the Urban pad has data to score; the rest stay IATF
    party, urban_cup = by_name["Mock Urban Party"], by_name["Mock Urban Cup"]
    assert party["ruleset"] == urban_cup["ruleset"] == "urban"
    assert all(d["ruleset"] == "iatf" for d in (small, big, mini, league))
    assert (len(party["players"]), party["pairing_style"]) == (4, "round_robin")
    assert (len(urban_cup["players"]), urban_cup["pairing_style"], urban_cup["bracket_size"]) == (7, "swiss", 4)
    cup_matches = await repo.get_matches_by_event(urban_cup["event_id"])
    assert len(cup_matches) == 4                                              # swiss round 1: 3 + a Ghost Match
    assert all(m.ruleset == "urban" for m in cup_matches)
    assert all(m.ruleset == "urban" for m in await repo.get_matches_by_event(party["event_id"]))


async def test_no_admin_no_mock_events(monkeypatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("INITIAL_ADMIN_USERNAME", "nobody")
    assert await seed_dev_events(FakeMongoClient(), FakeRedisClient()) == 0
