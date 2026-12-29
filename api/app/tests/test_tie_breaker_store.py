"""MatchRepository.add_tie_breaker_throw and edit_tie_breaker_throw write only into the Tie Breaker it
was checked against: a Client with a stale read writes nothing. Runs on the
fake and, under the ``mongo`` marker, on a real MongoDB (its array paths are
what the fake imitates)."""
from datetime import UTC, datetime

import pytest

from app.models.match import MatchCreate
from app.models.throw import ThrowEdit
from app.models.tie_breaker import TieBreakerThrow
from app.repositories.match_repository import MatchRepository
from app.tests.fakes import FakeMongoClient


@pytest.fixture(params=["fake", pytest.param("real", marks=pytest.mark.mongo)])
def mongo(request):
    if request.param == "fake":
        return FakeMongoClient()
    return request.getfixturevalue("real_mongo")


def _throw(player, points=5):
    return TieBreakerThrow(throw_id=f"{player}-{points}", timestamp=datetime.now(UTC), player_id=player, points=points)


async def test_attempts_are_written_in_order_and_once_per_player(mongo):
    repo = MatchRepository(mongo)
    match = await repo.create_match(MatchCreate(player_1_id="a", player_2_id="b", sequence=1), event=None)
    mid = match.match_id

    assert await repo.add_tie_breaker_throw(mid, 0, _throw("a"), phase="bull", opens=True, holder="ipad-one")
    # Someone else opened attempt 1 first
    assert not await repo.add_tie_breaker_throw(mid, 0, _throw("b"), phase="bull", opens=True, holder="ipad-one")
    # Attempt 3 can't open before attempt 2
    assert not await repo.add_tie_breaker_throw(mid, 2, _throw("b"), phase="bull", opens=True, holder="ipad-one")
    assert await repo.add_tie_breaker_throw(mid, 0, _throw("b"), phase="bull", opens=False, holder="ipad-one")
    # A second Throw by the same Player in one attempt
    assert not await repo.add_tie_breaker_throw(mid, 0, _throw("b", 3), phase="bull", opens=False, holder="ipad-one")
    assert await repo.add_tie_breaker_throw(mid, 1, _throw("a", 7), phase="clutch", opens=True, holder="ipad-one")
    # Attempt 1 is old now
    assert not await repo.add_tie_breaker_throw(mid, 0, _throw("a", 1), phase="bull", opens=False, holder="ipad-one")

    stored = await repo.get_match(mid)
    assert [(a.phase, [(t.player_id, t.points) for t in a.throws]) for a in stored.tie_breaker] == [
        ("bull", [("a", 5), ("b", 5)]),
        ("clutch", [("a", 7)]),
    ]


async def test_only_a_throw_in_the_latest_attempt_is_edited(mongo):
    repo = MatchRepository(mongo)
    match = await repo.create_match(MatchCreate(player_1_id="a", player_2_id="b", sequence=1), event=None)
    mid = match.match_id
    await repo.add_tie_breaker_throw(mid, 0, _throw("a", 3), phase="bull", opens=True, holder="ipad")
    await repo.add_tie_breaker_throw(mid, 0, _throw("b", 3), phase="bull", opens=False, holder="ipad")

    assert await repo.edit_tie_breaker_throw(mid, 0, 1, "b-3", ThrowEdit(points=0, is_drop=True), holder="ipad")
    # The same score again is no refusal
    assert await repo.edit_tie_breaker_throw(mid, 0, 1, "b-3", ThrowEdit(points=0, is_drop=True), holder="ipad")
    # Another Throw is stored there
    assert not await repo.edit_tie_breaker_throw(mid, 0, 0, "b-3", ThrowEdit(points=5), holder="ipad")
    stored = await repo.get_match(mid)
    assert [(t.throw_id, t.points, t.is_drop) for t in stored.tie_breaker[0].throws] == [("a-3", 3, False), ("b-3", 0, True)]

    await repo.add_tie_breaker_throw(mid, 1, _throw("a", 1), phase="bull", opens=True, holder="ipad")
    # Attempt 1 is old now
    assert not await repo.edit_tie_breaker_throw(mid, 0, 1, "b-3", ThrowEdit(points=5), holder="ipad")

    await repo.finish_match(mid)
    assert not await repo.edit_tie_breaker_throw(mid, 1, 0, "a-1", ThrowEdit(points=5), holder="ipad")
