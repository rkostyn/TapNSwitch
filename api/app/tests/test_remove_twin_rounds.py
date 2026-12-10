"""Rounds stored twice for one Match and sequence (before the unique
(match_id, sequence) index) are cleared on startup, so the index can be built."""
from datetime import UTC, datetime, timedelta

import pytest
from pymongo.errors import DuplicateKeyError

from app.bootstrap.remove_twin_rounds import remove_twin_rounds
from app.db.indexes import ensure_indexes
from app.db.mongo import DB_NAME
from app.tests.fakes import FakeMongoClient

T0 = datetime(2026, 1, 1, tzinfo=UTC)


async def _round(mongo, round_id, sequence=1, minutes=0, throws=0, match_id="m1"):
    """A Round of ``match_id`` created ``minutes`` after T0, with ``throws`` Throws in it."""
    rounds = await mongo.get_collection(DB_NAME, "rounds")
    await rounds.insert_one({"round_id": round_id, "match_id": match_id, "player_1_id": "a", "player_2_id": "b",
                             "sequence": sequence, "timestamp": T0 + timedelta(minutes=minutes)})
    coll = await mongo.get_collection(DB_NAME, "throws")
    for n in range(throws):
        await coll.insert_one({"throw_id": f"{round_id}-t{n}", "round_id": round_id, "match_id": match_id,
                               "player_id": "a", "points": 3, "timestamp": T0})


async def _round_ids(mongo, match_id="m1"):
    rounds = await mongo.get_collection(DB_NAME, "rounds")
    return sorted([r["round_id"] async for r in rounds.find({"match_id": match_id})])


async def test_the_twin_with_throws_is_kept():
    mongo = FakeMongoClient()
    await _round(mongo, "early-empty", minutes=0)
    await _round(mongo, "thrown", minutes=1, throws=3)

    await remove_twin_rounds(mongo)

    assert await _round_ids(mongo) == ["thrown"]


async def test_the_earliest_twin_is_kept_when_none_has_throws():
    mongo = FakeMongoClient()
    await _round(mongo, "later", minutes=2)
    await _round(mongo, "earliest", minutes=0)
    await _round(mongo, "middle", minutes=1)

    await remove_twin_rounds(mongo)

    assert await _round_ids(mongo) == ["earliest"]


async def test_twins_that_both_have_throws_are_left_and_logged(caplog):
    mongo = FakeMongoClient()
    await _round(mongo, "one", minutes=0, throws=2)
    await _round(mongo, "two", minutes=1, throws=1)

    await remove_twin_rounds(mongo)

    assert await _round_ids(mongo) == ["one", "two"]
    assert any("m1" in r.getMessage() and r.levelname == "WARNING" for r in caplog.records)


async def test_rounds_without_twins_are_untouched_and_a_second_run_changes_nothing():
    mongo = FakeMongoClient()
    await _round(mongo, "r1", sequence=1)
    await _round(mongo, "r2", sequence=2, throws=1)
    await _round(mongo, "other", sequence=1, match_id="m2")
    await _round(mongo, "r1-twin", sequence=1, minutes=5)

    await remove_twin_rounds(mongo)
    await remove_twin_rounds(mongo)

    assert await _round_ids(mongo) == ["r1", "r2"]
    assert await _round_ids(mongo, "m2") == ["other"]


@pytest.mark.mongo
async def test_the_unique_round_index_is_built_once_twins_are_removed(real_mongo):
    rounds = await real_mongo.get_collection(DB_NAME, "rounds")
    await rounds.drop_index("match_id_1_sequence_1")
    await _round(real_mongo, "kept", throws=1)
    await _round(real_mongo, "twin", minutes=1)

    await remove_twin_rounds(real_mongo)
    await ensure_indexes(real_mongo)

    with pytest.raises(DuplicateKeyError):
        await _round(real_mongo, "another-twin", minutes=2)
    assert await _round_ids(real_mongo) == ["kept"]
