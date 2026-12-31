"""Tests that the in-memory fake Mongo matches documents like real MongoDB."""
from datetime import datetime

import pytest
from pymongo import ReturnDocument

from app.tests.fakes import (
    FakeCollection,
    FakeWriteError,
    UnsupportedQueryOperator,
    _apply_update,
    _matches_filter,
)


def test_none_matches_missing_and_null():
    assert _matches_filter({}, {"a": None})
    assert _matches_filter({"a": None}, {"a": None})
    assert not _matches_filter({"a": 1}, {"a": None})


def test_exists():
    assert _matches_filter({"a": None}, {"a": {"$exists": True}})
    assert not _matches_filter({}, {"a": {"$exists": True}})
    assert _matches_filter({}, {"a": {"$exists": False}})


def test_range_and_missing_field():
    lo, mid, hi = datetime(2026, 1, 1), datetime(2026, 1, 2), datetime(2026, 1, 3)
    assert _matches_filter({"t": mid}, {"t": {"$gte": lo, "$lte": hi}})
    assert not _matches_filter({"t": hi}, {"t": {"$gte": lo, "$lt": hi}})
    assert not _matches_filter({}, {"t": {"$gte": lo}})
    assert not _matches_filter({"t": None}, {"t": {"$gte": lo}})


def test_regex_with_options_and_arrays():
    cond = {"$regex": "ali", "$options": "i"}
    assert _matches_filter({"name": "ALICE"}, {"name": cond})
    assert _matches_filter({"players": ["Bob", "Alice"]}, {"players": cond})
    assert not _matches_filter({"players": ["Bob"]}, {"players": cond})
    assert not _matches_filter({"players": [1, 2]}, {"players": cond})


def test_scalar_equality_and_in_on_arrays():
    assert _matches_filter({"tags": ["a", "b"]}, {"tags": "b"})
    assert _matches_filter({"tags": ["a", "b"]}, {"tags": ["a", "b"]})
    assert _matches_filter({"tags": ["a", "b"]}, {"tags": {"$in": ["z", "a"]}})
    assert not _matches_filter({"tags": ["a"]}, {"tags": {"$in": ["z"]}})
    assert _matches_filter({}, {"tags": {"$in": [None]}})


def test_logical_operators():
    doc = {"a": 1, "b": 2}
    assert _matches_filter(doc, {"$and": [{"a": 1}, {"$or": [{"b": 3}, {"b": 2}]}]})
    assert not _matches_filter(doc, {"$and": [{"a": 1}, {"b": 3}]})
    assert _matches_filter(doc, {"$nor": [{"a": 2}]})


def test_unknown_operator_raises():
    with pytest.raises(UnsupportedQueryOperator):
        _matches_filter({"a": 1}, {"a": {"$elemMatch": {"x": 1}}})
    with pytest.raises(UnsupportedQueryOperator):
        _matches_filter({"a": 1}, {"$where": "true"})


# ---------------------------------------------------------------------------
# $size and update operators
# ---------------------------------------------------------------------------

def test_size():
    assert _matches_filter({"a": [1, 2]}, {"a": {"$size": 2}})
    assert not _matches_filter({"a": [1, 2]}, {"a": {"$size": 1}})
    assert not _matches_filter({}, {"a": {"$size": 0}})
    assert not _matches_filter({"a": "xy"}, {"a": {"$size": 2}})
    # Combined with an element condition on the same field
    assert _matches_filter({"a": ["x", "y"]}, {"a": {"$ne": "z", "$size": 2}})
    assert not _matches_filter({"a": ["x", "y"]}, {"a": {"$ne": "x", "$size": 2}})
    assert _matches_filter({"a": ["x", "y"]}, {"a": {"$eq": "x", "$size": 2}})


def test_add_to_set():
    doc = {"a": ["x"]}
    _apply_update(doc, {"$addToSet": {"a": "x", "b": "y"}})
    assert doc == {"a": ["x"], "b": ["y"]}
    _apply_update(doc, {"$addToSet": {"a": {"$each": ["x", "z", "z"]}}})
    assert doc["a"] == ["x", "z"]


def test_push_keeps_duplicates():
    doc = {"a": ["x"]}
    _apply_update(doc, {"$push": {"a": "x"}})
    _apply_update(doc, {"$push": {"a": {"$each": ["y", "z"]}}})
    assert doc["a"] == ["x", "x", "y", "z"]


def test_push_into_an_array_position():
    doc = {"a": [{"b": ["x"]}, {"b": []}]}
    _apply_update(doc, {"$push": {"a.1.b": "y"}})
    assert doc == {"a": [{"b": ["x"]}, {"b": ["y"]}]}


def test_field_paths_through_arrays_of_documents():
    doc = {"a": [{"b": [{"p": "x"}, {"p": "y"}]}]}
    assert _matches_filter(doc, {"a.0.b.p": "y"})
    assert not _matches_filter(doc, {"a.0.b.p": {"$ne": "y"}})
    assert _matches_filter(doc, {"a.0.b.p": {"$ne": "z"}})
    assert _matches_filter(doc, {"a.1": {"$exists": False}})


def test_pull():
    doc = {"a": ["x", "y", "x"], "n": [1, 5, 9]}
    _apply_update(doc, {"$pull": {"a": "x", "missing": "x", "n": {"$gte": 5}}})
    assert doc == {"a": ["y"], "n": [1]}


def test_update_on_non_array_fails_without_partial_write():
    doc = {"a": "scalar", "b": 1}
    with pytest.raises(FakeWriteError):
        _apply_update(doc, {"$set": {"b": 2}, "$push": {"a": "x"}})
    assert doc == {"a": "scalar", "b": 1}


def test_conflicting_paths_rejected():
    with pytest.raises(FakeWriteError):
        _apply_update({"a": []}, {"$set": {"a": []}, "$pull": {"a": "x"}})


def test_unknown_update_operator_raises():
    with pytest.raises(UnsupportedQueryOperator):
        _apply_update({"a": 1}, {"$inc": {"a": 1}})


async def test_find_one_and_update_return_document():
    coll = FakeCollection()
    await coll.insert_one({"k": 1, "v": 0})
    before = await coll.find_one_and_update({"k": 1}, {"$set": {"v": 1}})
    after = await coll.find_one_and_update({"k": 1}, {"$set": {"v": 2}}, return_document=ReturnDocument.AFTER)
    assert before["v"] == 0
    assert after["v"] == 2


async def test_update_one_counts_only_a_document_it_changed():
    coll = FakeCollection()
    await coll.insert_one({"k": 1, "v": 0, "tags": ["a"]})
    changed = await coll.update_one({"k": 1}, {"$set": {"v": 1}})
    same_value = await coll.update_one({"k": 1}, {"$set": {"v": 1}})
    already_in_set = await coll.update_one({"k": 1}, {"$addToSet": {"tags": "a"}})
    no_match = await coll.update_one({"k": 2}, {"$set": {"v": 1}})
    assert (changed.matched_count, changed.modified_count) == (1, 1)
    assert (same_value.matched_count, same_value.modified_count) == (1, 0)
    assert (already_in_set.matched_count, already_in_set.modified_count) == (1, 0)
    assert (no_match.matched_count, no_match.modified_count) == (0, 0)


# ---------------------------------------------------------------------------
# Inserts, sort and aggregate
# ---------------------------------------------------------------------------

async def test_inserts_return_the_distinct_id_of_each_stored_document():
    coll = FakeCollection()
    one = await coll.insert_one({"k": 1})
    many = await coll.insert_many([{"k": 2}, {"k": 3}])
    ids = [one.inserted_id, *many.inserted_ids]
    assert len(set(ids)) == 3
    assert [(await coll.find_one({"_id": i}))["k"] for i in ids] == [1, 2, 3]


async def test_an_upsert_stores_an_id():
    coll = FakeCollection()
    await coll.update_one({"k": 1}, {"$set": {"v": 1}}, upsert=True)
    stored = await coll.find_one({"k": 1})
    assert stored["_id"]
    assert stored["v"] == 1


async def test_set_on_insert_applies_only_on_upsert_and_rejects_path_conflicts():
    coll = FakeCollection()
    inserted = await coll.update_one({"k": 1}, {"$setOnInsert": {"k": 1, "v": "first"}}, upsert=True)
    assert (inserted.matched_count, inserted.modified_count) == (0, 0)
    assert (await coll.find_one({"k": 1}))["v"] == "first"

    # Existing document: $setOnInsert leaves stored fields untouched
    existing = await coll.update_one({"k": 1}, {"$setOnInsert": {"k": 1, "v": "second"}}, upsert=True)
    assert (existing.matched_count, existing.modified_count) == (1, 0)
    assert (await coll.find_one({"k": 1}))["v"] == "first"

    with pytest.raises(FakeWriteError):
        await coll.update_one({"k": 1}, {"$set": {"v": "a"}, "$setOnInsert": {"v": "b"}}, upsert=True)


async def test_an_insert_keeps_an_id_it_is_given():
    coll = FakeCollection()
    assert (await coll.insert_one({"_id": "mine"})).inserted_id == "mine"


async def test_sort_by_one_field():
    coll = FakeCollection()
    await coll.insert_many([{"k": 2}, {"k": 1}, {"k": 3}])
    assert [d["k"] for d in await coll.find().sort("k").to_list()] == [1, 2, 3]
    assert [d["k"] for d in await coll.find().sort("k", -1).to_list()] == [3, 2, 1]


@pytest.mark.parametrize("args", [
    ([("a", 1), ("b", -1)],),
    ([("a", 1)],),
    ({"a": 1},),
    ("a.b",),
    ("a", "text"),
    ("a", 0),
], ids=["several fields", "list", "dict", "dotted path", "text index", "no direction"])
def test_unsupported_sort_raises(args):
    with pytest.raises(UnsupportedQueryOperator):
        FakeCollection().find().sort(*args)


async def test_aggregate_match_and_project():
    coll = FakeCollection()
    await coll.insert_many([{"a": 1, "b": 1}, {"a": 2, "b": 2}])
    cursor = await coll.aggregate([{"$match": {"a": 2}}, {"$project": {"_id": 0, "b": 1}}])
    assert await cursor.to_list() == [{"b": 2}]


@pytest.mark.parametrize("stage", [
    {"$group": {"_id": "$a"}},
    {"$sort": {"a": 1}},
    {"$match": {"a": 1}, "$limit": 1},
    {"$project": {"b": "$a"}},
], ids=["group", "sort", "two stages in one", "computed field"])
async def test_unsupported_aggregate_stage_raises(stage):
    # Even with no documents for the stage to work on
    with pytest.raises(UnsupportedQueryOperator):
        await FakeCollection().aggregate([stage])
