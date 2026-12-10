"""Matches scored before ADR 0001 kept each Tie Breaker attempt as an extra
one-Throw Round. On startup they move onto the Match as Tie Breaker attempts."""
from datetime import UTC, datetime, timedelta

from app.bootstrap.migrate_tie_breakers import migrate_tie_breaker_rounds
from app.db.mongo import DB_NAME
from app.models.match import Match
from app.tests.fakes import FakeMongoClient

T0 = datetime(2026, 1, 1, tzinfo=UTC)


async def _seed(mongo, match_id, rounds_per_match, rounds):
    """A Match between a and b, with ``rounds``: per sequence, a's and b's
    Throws as (points, clutch_called) lists."""
    matches = await mongo.get_collection(DB_NAME, "matches")
    await matches.insert_one({
        "match_id": match_id, "event_id": "e1", "player_1_id": "a", "player_2_id": "b", "sequence": 1,
        "rounds_per_match": rounds_per_match, "timestamp": T0, "winner_id": "a", "ruleset": "iatf",
    })
    rounds_coll = await mongo.get_collection(DB_NAME, "rounds")
    throws = await mongo.get_collection(DB_NAME, "throws")
    tick = 0
    for sequence, (a_throws, b_throws) in enumerate(rounds, start=1):
        round_id = f"{match_id}-r{sequence}"
        await rounds_coll.insert_one({"round_id": round_id, "match_id": match_id, "player_1_id": "a",
                                      "player_2_id": "b", "sequence": sequence, "timestamp": T0})
        for player, player_throws in (("a", a_throws), ("b", b_throws)):
            for points, clutch in player_throws:
                tick += 1
                await throws.insert_one({
                    "throw_id": f"{round_id}-t{tick}", "timestamp": T0 + timedelta(seconds=tick),
                    "player_id": player, "round_id": round_id, "match_id": match_id, "event_id": "e1",
                    "points": points, "clutch_called": clutch, "is_drop": False,
                })


async def _match(mongo, match_id) -> Match:
    matches = await mongo.get_collection(DB_NAME, "matches")
    return Match(**await matches.find_one({"match_id": match_id}, {"_id": 0}))


async def test_tie_breaker_rounds_move_onto_the_match_as_attempts():
    mongo = FakeMongoClient()
    five = [(1, False)] * 5
    await _seed(mongo, "m1", 1, [
        (five, five),                        # the Match's one Round, level
        ([(5, False)], [(5, False)]),        # both hit the bull
        ([(0, True)], [(0, True)]),          # both miss the clutch
        ([(7, True)], [(0, True)]),          # a lands it
        ([], []),                            # an attempt opened but never thrown
    ])

    await migrate_tie_breaker_rounds(mongo)
    await migrate_tie_breaker_rounds(mongo)  # idempotent

    match = await _match(mongo, "m1")
    assert [a.phase for a in match.tie_breaker] == ["bull", "clutch", "clutch"]
    assert [[(t.player_id, t.points, t.clutch_called) for t in a.throws] for a in match.tie_breaker] == [
        [("a", 5, False), ("b", 5, False)],
        [("a", 0, True), ("b", 0, True)],
        [("a", 7, True), ("b", 0, True)],
    ]
    assert match.tie_breaker[0].throws[0].throw_id == "m1-r2-t11"
    rounds = await mongo.get_collection(DB_NAME, "rounds")
    assert [r["sequence"] async for r in rounds.find({"match_id": "m1"})] == [1]
    throws = await mongo.get_collection(DB_NAME, "throws")
    assert len([t async for t in throws.find({"match_id": "m1"})]) == 10


async def test_matches_without_tie_breaker_rounds_are_left_alone():
    mongo = FakeMongoClient()
    await _seed(mongo, "m2", 2, [([(3, False)], [(1, False)]), ([(5, False)], [(0, False)])])

    await migrate_tie_breaker_rounds(mongo)

    assert (await _match(mongo, "m2")).tie_breaker == []
    rounds = await mongo.get_collection(DB_NAME, "rounds")
    assert len([r async for r in rounds.find({"match_id": "m2"})]) == 2


async def test_a_round_past_the_last_that_is_not_a_tie_breaker_attempt_stays():
    # More than one Throw a Player: a real Round left over from a shortened Match
    mongo = FakeMongoClient()
    await _seed(mongo, "m3", 1, [([(3, False)], [(1, False)]), ([(3, False), (1, False)], [(1, False)])])

    await migrate_tie_breaker_rounds(mongo)

    assert (await _match(mongo, "m3")).tie_breaker == []
    rounds = await mongo.get_collection(DB_NAME, "rounds")
    assert len([r async for r in rounds.find({"match_id": "m3"})]) == 2
