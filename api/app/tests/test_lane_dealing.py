"""Dealing Matches onto Lanes: a dealt Match keeps its Lane, a new one goes to
the shortest Lane Queue, and every deal runs under the arena lock, which may
expire part way. The ``mongo`` tests need a real MongoDB: only its unique index
stops two Events ending up on one Arena."""
import pytest

from app.db.mongo import DB_NAME
from app.models.event import EventCreate
from app.models.match import MatchCreate
from app.repositories.event_repository import EventRepository
from app.repositories.match_repository import MatchRepository
from app.services import event_stages, lane_dealing, lanes
from app.services.errors import ConflictError
from app.services.lanes import ARENA_LOCK_KEY, ArenaOccupiedError, assign_event_arenas, deal_new_matches
from app.tests.fakes import FakeMongoClient, FakeRedisClient

OWNER = "venue-owner"


class Floor:
    """An Event's play on one Venue's Floor, step by step."""

    def __init__(self, mongo):
        self.mongo, self.redis = mongo, FakeRedisClient()
        self.events, self.matches = EventRepository(mongo), MatchRepository(mongo)

    async def event(self, players="ABCD", **fields):
        return await self.events.create_event(EventCreate(event_name="Night", players=list(players), **fields), OWNER)

    async def assign(self, event, *arenas):
        return await assign_event_arenas(self.events, self.redis, event, list(arenas))

    async def add_match(self, event, sequence):
        match = MatchCreate(event_id=event.event_id, player_1_id="a", player_2_id="b", sequence=sequence)
        return await self.matches.create_match(match, event=event)

    async def generate(self, event):
        return await event_stages.generate_swiss_matches(self.mongo, event.event_id, redis_client=self.redis)

    async def dealt(self, event):
        """Each Match's Lane, in the order they were made."""
        return {m.match_id: m.arena_id for m in await self.matches.get_matches_by_event(event.event_id)}

    async def finish(self, *match_ids):
        for match_id in match_ids:
            await self.matches.finish_match(match_id, "someone")


@pytest.fixture(params=["fake", pytest.param("real", marks=pytest.mark.mongo)])
def floor(request):
    return Floor(FakeMongoClient() if request.param == "fake" else request.getfixturevalue("real_mongo"))


async def test_a_new_match_goes_to_the_shortest_queue_and_the_rest_keep_their_lanes(floor):
    event = await floor.event()
    await floor.assign(event, "red")
    for sequence in range(1, 5):
        await floor.add_match(event, sequence)
    await deal_new_matches(floor.mongo, floor.redis, event)
    first, second, third, fourth = before = await floor.dealt(event)
    assert list(before.values()) == ["red-1", "red-2", "red-1", "red-2"]

    # red-1 has thrown both of its Matches; on red-2 one is being thrown
    await floor.finish(first, third)
    await floor.matches.lock_match(second, "ipad")
    for sequence in range(5, 9):
        await floor.add_match(event, sequence)
    await deal_new_matches(floor.mongo, floor.redis, event)

    after = await floor.dealt(event)
    assert {m: after[m] for m in before} == before
    assert list(after.values())[4:] == ["red-1", "red-1", "red-1", "red-2"]


async def test_the_next_swiss_round_and_the_bracket_leave_waiting_matches_on_their_lanes(floor):
    event = await floor.event(players="ABCDEF", event_type="tournament", swiss_matches_per_player=2)
    await floor.assign(event, "red")
    one, two, three = [m.match_id for m in await floor.generate(event)]  # red-1, red-2, red-1
    await floor.finish(two)

    await event_stages.pair_next_swiss_round(floor.mongo, event.event_id, True, redis_client=floor.redis)
    after = await floor.dealt(event)
    assert (after[one], after[three]) == ("red-1", "red-1")
    assert list(after.values())[3:] == ["red-2", "red-2", "red-1"]

    await event_stages.generate_swiss_standings(floor.mongo, event.event_id, force=True)
    await event_stages.generate_bracket(floor.mongo, event.event_id, 1, 4, force=True, redis_client=floor.redis)
    with_bracket = await floor.dealt(event)
    assert {m: with_bracket[m] for m in after} == after
    assert list(with_bracket.values())[6:] == ["red-2", "red-1", "red-2"]


async def test_late_entrants_leave_waiting_matches_on_their_lanes(floor):
    from app.services import roster_edits

    event = await floor.event()
    await floor.assign(event, "red")
    before = {m.match_id: m.arena_id for m in await floor.generate(event)}
    finished = [m for m, lane in before.items() if lane == "red-2"]
    await floor.finish(*finished)
    throws = await floor.mongo.get_collection(DB_NAME, "throws")
    await throws.insert_one({"throw_id": "t", "event_id": event.event_id, "match_id": finished[0], "round_id": "r",
                             "player_id": "a", "points": 5, "timestamp": event.timestamp})
    await floor.events.update_roster(event.event_id, lambda roster, _late: roster_edits.add(roster, "Eve"))

    after = {m.match_id: m.arena_id for m in await floor.generate(event)}

    assert {m: after[m] for m in before} == before
    # red-1 has 3 waiting, red-2 none
    assert [lane for m, lane in after.items() if m not in before] == ["red-2", "red-2", "red-2", "red-1"]


async def test_every_deal_runs_under_the_arena_lock(floor, monkeypatch):
    held = []
    real = lane_dealing.deal_onto_lanes

    async def recorded(mongo, event_id, **kwargs):
        held.append(await floor.redis.acquire_lock(f"{ARENA_LOCK_KEY}:{OWNER}", 1) is None)
        await real(mongo, event_id, **kwargs)

    monkeypatch.setattr(lanes, "deal_onto_lanes", recorded)
    event = await floor.event(event_type="tournament", swiss_matches_per_player=2)
    await floor.assign(event, "red")
    await floor.generate(event)
    await event_stages.pair_next_swiss_round(floor.mongo, event.event_id, True, redis_client=floor.redis)
    await event_stages.generate_swiss_standings(floor.mongo, event.event_id, force=True)
    await event_stages.generate_bracket(floor.mongo, event.event_id, 1, force=True, redis_client=floor.redis)

    assert held == [True] * 4


async def test_a_deal_uses_the_arenas_the_event_is_on_by_then(floor):
    stale = await floor.event()
    await floor.add_match(stale, 1)
    await floor.assign(stale, "blue")
    await floor.add_match(stale, 2)

    await deal_new_matches(floor.mongo, floor.redis, stale)  # read before it was on Blue

    assert list((await floor.dealt(stale)).values()) == ["blue-1", "blue-2"]


# --- The lock expires part way --------------------------------------------------

def _once_before(monkeypatch, cls, name, interruption):
    """Run ``interruption`` once, just before the next ``cls.name``."""
    real = getattr(cls, name)

    async def interrupted(self, *args, **kwargs):
        monkeypatch.setattr(cls, name, real)
        await interruption()
        return await real(self, *args, **kwargs)

    monkeypatch.setattr(cls, name, interrupted)


def _expire(floor):
    floor.redis.advance(lanes.ARENA_LOCK_TTL_SECONDS + 1)


async def test_an_expired_assignment_is_not_written_over_the_events_newer_one(floor, monkeypatch):
    event = await floor.event()

    async def moved_meanwhile():
        _expire(floor)
        await floor.assign(event, "blue")

    _once_before(monkeypatch, EventRepository, "move_to_arenas", moved_meanwhile)
    with pytest.raises(ConflictError):
        await floor.assign(event, "red")

    assert (await floor.events.get_event(event.event_id)).arena_ids == ["blue"]


async def test_an_expired_assignment_does_not_put_a_closed_event_back_on_an_arena(floor, monkeypatch):
    event = await floor.event()
    _once_before(monkeypatch, EventRepository, "move_to_arenas", lambda: floor.events.finish_event(event.event_id))
    with pytest.raises(ConflictError):
        await floor.assign(event, "red")
    assert (await floor.events.get_event(event.event_id)).arena_ids == []


async def test_an_event_moved_while_it_was_being_dealt_ends_up_on_its_new_lanes(floor, monkeypatch):
    event = await floor.event()
    for sequence in range(1, 7):
        await floor.add_match(event, sequence)

    async def moved_meanwhile():
        _expire(floor)
        await floor.assign(event, "blue")
        # Dealt with the move half seen: this one still looks undealt to the older deal
        first = (await floor.matches.get_matches_by_event(event.event_id))[0]
        await floor.matches.set_lane(first, None)

    _once_before(monkeypatch, MatchRepository, "set_lane", moved_meanwhile)
    await floor.assign(event, "red")

    assert (await floor.events.get_event(event.event_id)).arena_ids == ["blue"]
    dealt = list((await floor.dealt(event)).values())
    assert sorted(dealt) == ["blue-1"] * 3 + ["blue-2"] * 3


async def test_a_match_opened_while_it_was_being_dealt_keeps_its_lane(floor, monkeypatch):
    event = await floor.event()
    await floor.add_match(event, 1)
    await floor.assign(event, "red")
    [match_id] = await floor.dealt(event)

    _once_before(monkeypatch, MatchRepository, "set_lane", lambda: floor.matches.lock_match(match_id, "ipad"))
    await floor.assign(event, "blue")

    assert await floor.dealt(event) == {match_id: "red-1"}


@pytest.mark.mongo
async def test_two_events_never_end_up_on_one_arena_when_the_lock_expires(real_mongo, monkeypatch):
    floor = Floor(real_mongo)
    first, second = await floor.event(), await floor.event()

    async def taken_meanwhile():
        _expire(floor)
        await floor.assign(second, "red", "blue")

    # After the first assignment found Red free, before it is written
    _once_before(monkeypatch, EventRepository, "move_to_arenas", taken_meanwhile)
    with pytest.raises(ArenaOccupiedError) as refused:
        await floor.assign(first, "green", "red")

    assert (refused.value.arena_id, refused.value.event.event_id) == ("red", second.event_id)
    assert (await floor.events.get_event(first.event_id)).arena_ids == []
    # Closing the Event frees its Arenas, as the index sees it too
    await floor.events.finish_event(second.event_id)
    assert (await floor.assign(first, "green", "red")).arena_ids == ["green", "red"]


@pytest.mark.mongo
async def test_events_off_the_floor_or_on_another_floor_do_not_clash(real_mongo):
    floor = Floor(real_mongo)
    for owner in (OWNER, OWNER, "other-owner"):
        await floor.events.create_event(EventCreate(event_name="Night", players=["A", "B"]), owner)
    ours, _, theirs = sorted(await floor.events.get_open_events(), key=lambda e: e.owner != OWNER)
    await floor.assign(ours, "red")
    assert (await floor.assign(theirs, "red")).arena_ids == ["red"]
