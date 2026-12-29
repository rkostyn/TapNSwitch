"""A Client that loses the Match's Lock while its Throw is being written: the
write is undone and the Client gets the 423 that names the new holder. The
takeover lands after the route's checks, just before or just after the write.
Runs on the fake and, under the ``mongo`` marker, on a real MongoDB."""
import pytest

from app.db.mongo import DB_NAME
from app.models.match import MatchCreate
from app.models.throw import ThrowEdit, ThrowsGet, ThrowSubmit
from app.models.tie_breaker import TieBreakerThrow
from app.repositories.match_repository import MatchRepository
from app.repositories.throw_repository import ThrowRepository
from app.services import throw_writes
from app.services.errors import LockedError
from app.tests.conftest import _fake_mongo
from app.tests.fakes import FakeCollection, FakeMongoClient
from app.tests.helpers import as_client, finished_match, headers, lock, new_match, new_round, new_throw, throw_round

# --- Through the routes: the takeover lands between the check and the write ----

@pytest.fixture
def take_over_before_write(client, auth_token, monkeypatch):
    """``take_over_before_write(match_id, collection)``: ipad-two takes the Match
    over just before the next write to ``collection``, whatever the write is."""
    def arm(match_id, collection):
        armed = [True]

        def intercept(name):
            real = getattr(FakeCollection, name)

            async def write(self, *args, **kwargs):
                if armed and self.name == collection:
                    armed.clear()
                    matches = _fake_mongo._get_or_create(DB_NAME, "matches")
                    doc = next(d for d in matches._docs if d["match_id"] == match_id)
                    doc.update(is_locked=True, locked_by="ipad-two")
                return await real(self, *args, **kwargs)

            monkeypatch.setattr(FakeCollection, name, write)

        for name in ("insert_one", "update_one", "find_one_and_update", "find_one_and_delete", "delete_one"):
            intercept(name)
        return armed

    return arm


@pytest.fixture
def scored(client, auth_token):
    """A Match ipad-one holds with one Throw, a 3: (match_id, round_id, throw_id)."""
    match_id = new_match(client, auth_token)
    round_id = new_round(client, auth_token, match_id)
    throw_id = new_throw(client, auth_token, match_id, round_id)
    lock(client, auth_token, match_id)
    return match_id, round_id, throw_id


def stored(client, token, match_id):
    found = client.get("/throw/search", params={"match_id": match_id}, headers=headers(token)).json()
    return [(t["throw_id"], t["points"]) for t in found]


def assert_refused_for_the_new_holder(response, armed):
    assert not armed, "the takeover never happened"
    assert response.status_code == 423, response.text
    assert response.json()["detail"]["locked_by"] == "ipad-two"


def test_a_throw_submitted_as_the_lock_is_lost_is_not_kept(client, auth_token, scored, take_over_before_write):
    match_id, round_id, throw_id = scored
    armed = take_over_before_write(match_id, "throws")
    body = {"throw_id": "late", "player_id": "player_2", "round_id": round_id, "match_id": match_id, "points": 5}

    refused = client.post("/throw/submit", json=body, headers=as_client(auth_token, "ipad-one"))

    assert_refused_for_the_new_holder(refused, armed)
    assert stored(client, auth_token, match_id) == [(throw_id, 3)]


def test_an_edit_as_the_lock_is_lost_is_put_back(client, auth_token, scored, take_over_before_write):
    match_id, _, throw_id = scored
    armed = take_over_before_write(match_id, "throws")

    refused = client.put(f"/throw/{throw_id}", json={"points": 5}, headers=as_client(auth_token, "ipad-one"))

    assert_refused_for_the_new_holder(refused, armed)
    assert stored(client, auth_token, match_id) == [(throw_id, 3)]


def test_a_delete_as_the_lock_is_lost_is_put_back(client, auth_token, scored, take_over_before_write):
    match_id, _, throw_id = scored
    armed = take_over_before_write(match_id, "throws")

    refused = client.delete(f"/throw/{throw_id}", headers=as_client(auth_token, "ipad-one"))

    assert_refused_for_the_new_holder(refused, armed)
    assert stored(client, auth_token, match_id) == [(throw_id, 3)]


def test_a_retry_of_a_stored_throw_succeeds_as_the_lock_is_lost(client, auth_token, scored, take_over_before_write):
    match_id, round_id, throw_id = scored
    armed = take_over_before_write(match_id, "throws")
    body = {"throw_id": throw_id, "player_id": "player_1", "round_id": round_id, "match_id": match_id, "points": 3}

    retried = client.post("/throw/submit", json=body, headers=as_client(auth_token, "ipad-one"))

    assert not armed
    assert (retried.status_code, retried.json()) == (200, {"throw_id": throw_id})
    assert stored(client, auth_token, match_id) == [(throw_id, 3)]


def test_a_tie_breaker_throw_as_the_lock_is_lost_is_not_kept(client, auth_token, take_over_before_write):
    match_id = new_match(client, auth_token)
    match = client.get(f"/match/{match_id}", headers=headers(auth_token)).json()
    for sequence in range(1, match["rounds_per_match"] + 1):
        throw_round(client, auth_token, match, sequence, [1] * 5, [1] * 5)
    lock(client, auth_token, match_id)
    armed = take_over_before_write(match_id, "matches")
    body = {"player_id": "player_1", "tie_breaker_attempt": 1, "match_id": match_id, "points": 5}

    refused = client.post("/throw/submit", json=body, headers=as_client(auth_token, "ipad-one"))

    assert_refused_for_the_new_holder(refused, armed)
    assert client.get(f"/match/{match_id}", headers=headers(auth_token)).json()["tie_breaker"] == []


def test_a_tie_breaker_edit_as_the_lock_is_lost_is_not_kept(client, auth_token, take_over_before_write):
    match_id = new_match(client, auth_token)
    match = client.get(f"/match/{match_id}", headers=headers(auth_token)).json()
    for sequence in range(1, match["rounds_per_match"] + 1):
        throw_round(client, auth_token, match, sequence, [1] * 5, [1] * 5)
    body = {"player_id": "player_1", "tie_breaker_attempt": 1, "match_id": match_id, "points": 5}
    throw_id = client.post("/throw/submit", json=body, headers=headers(auth_token)).json()["throw_id"]
    lock(client, auth_token, match_id)
    armed = take_over_before_write(match_id, "matches")

    refused = client.put(
        f"/match/{match_id}/tie-breaker/{throw_id}", json={"points": 1}, headers=as_client(auth_token, "ipad-one"),
    )

    assert_refused_for_the_new_holder(refused, armed)
    attempts = client.get(f"/match/{match_id}", headers=headers(auth_token)).json()["tie_breaker"]
    assert [t["points"] for t in attempts[0]["throws"]] == [5]


def test_an_undone_edit_leaves_a_finished_matchs_winner_as_its_throws_say(client, auth_token, take_over_before_write):
    match_id = finished_match(client, auth_token)
    before = client.get(f"/match/{match_id}", headers=headers(auth_token)).json()["winner_id"]
    throw_id = next(t for t, points in stored(client, auth_token, match_id) if points == 5)
    armed = take_over_before_write(match_id, "throws")

    refused = client.put(f"/throw/{throw_id}", json={"points": 0}, headers=as_client(auth_token, "ipad-one"))

    assert_refused_for_the_new_holder(refused, armed)
    assert client.get(f"/match/{match_id}", headers=headers(auth_token)).json()["winner_id"] == before


# --- The takeover lands after the write, and the new holder is already scoring --

@pytest.fixture(params=["fake", pytest.param("real", marks=pytest.mark.mongo)])
def mongo(request):
    if request.param == "fake":
        return FakeMongoClient()
    return request.getfixturevalue("real_mongo")


def _submit(match_id, throw_id="t-1", points=3):
    return ThrowSubmit(throw_id=throw_id, player_id="a", round_id="r-1", match_id=match_id, points=points)


async def _held_match(mongo, holder="ipad-one"):
    repo = MatchRepository(mongo)
    match = await repo.create_match(MatchCreate(player_1_id="a", player_2_id="b", sequence=1), event=None)
    return await repo.lock_match(match.match_id, holder)


def _then(monkeypatch, name, follow_up):
    """Run ``follow_up`` once, right after the next ``ThrowRepository.name``."""
    real = getattr(ThrowRepository, name)

    async def written(self, *args, **kwargs):
        monkeypatch.setattr(ThrowRepository, name, real)
        result = await real(self, *args, **kwargs)
        await follow_up()
        return result

    monkeypatch.setattr(ThrowRepository, name, written)


async def _points(mongo, match_id):
    throws = await ThrowRepository(mongo).get_throws_by_criteria(ThrowsGet(match_id=match_id))
    return {t.throw_id: t.points for t in throws}


async def _take_over(mongo, match_id):
    await MatchRepository(mongo).force_lock_match(match_id, "ipad-two")


async def test_undoing_an_edit_keeps_the_new_holders_edit(mongo, monkeypatch):
    match = await _held_match(mongo)
    await throw_writes.submit(mongo, _submit(match.match_id), "ipad-one")

    async def new_holder_edits():
        await _take_over(mongo, match.match_id)
        # The very score ipad-one is writing: still ipad-two's own change
        await throw_writes.edit(mongo, match.match_id, "t-1", ThrowEdit(points=5), "ipad-two")

    _then(monkeypatch, "edit_throw", new_holder_edits)
    with pytest.raises(LockedError) as refused:
        await throw_writes.edit(mongo, match.match_id, "t-1", ThrowEdit(points=5), "ipad-one")

    assert refused.value.detail["locked_by"] == "ipad-two"
    assert await _points(mongo, match.match_id) == {"t-1": 5}


async def test_undoing_an_edit_keeps_the_new_holders_delete(mongo, monkeypatch):
    match = await _held_match(mongo)
    await throw_writes.submit(mongo, _submit(match.match_id), "ipad-one")

    async def new_holder_deletes():
        await _take_over(mongo, match.match_id)
        assert await throw_writes.delete(mongo, match.match_id, "t-1", "ipad-two")

    _then(monkeypatch, "edit_throw", new_holder_deletes)
    with pytest.raises(LockedError):
        await throw_writes.edit(mongo, match.match_id, "t-1", ThrowEdit(points=5), "ipad-one")

    assert await _points(mongo, match.match_id) == {}


@pytest.mark.parametrize("change, left", [("edit", {"t-1": 5}), ("delete", {})])
async def test_undoing_a_delete_keeps_the_new_holders_change(mongo, monkeypatch, change, left):
    match = await _held_match(mongo)
    await throw_writes.submit(mongo, _submit(match.match_id), "ipad-one")

    async def new_holder_changes_it():
        await _take_over(mongo, match.match_id)
        if change == "edit":
            assert await throw_writes.edit(mongo, match.match_id, "t-1", ThrowEdit(points=5), "ipad-two")
        else:
            assert await throw_writes.delete(mongo, match.match_id, "t-1", "ipad-two")

    _then(monkeypatch, "start_delete", new_holder_changes_it)
    with pytest.raises(LockedError):
        await throw_writes.delete(mongo, match.match_id, "t-1", "ipad-one")

    assert await _points(mongo, match.match_id) == left


async def test_undoing_a_submit_keeps_a_throw_the_new_holder_edited(mongo, monkeypatch):
    match = await _held_match(mongo)

    async def new_holder_edits():
        await _take_over(mongo, match.match_id)
        await throw_writes.edit(mongo, match.match_id, "t-1", ThrowEdit(points=1), "ipad-two")

    _then(monkeypatch, "submit_throw", new_holder_edits)
    with pytest.raises(LockedError):
        await throw_writes.submit(mongo, _submit(match.match_id), "ipad-one")

    assert await _points(mongo, match.match_id) == {"t-1": 1}


async def test_a_throw_a_retry_was_told_is_stored_is_never_removed(mongo, monkeypatch):
    # The first submit's answer is lost while it is still running: the retry
    # finds its Throw stored, then the Lock is taken over
    match = await _held_match(mongo)

    async def retried_then_taken_over():
        assert await throw_writes.submit(mongo, _submit(match.match_id), "ipad-one") == "t-1"
        await _take_over(mongo, match.match_id)

    _then(monkeypatch, "submit_throw", retried_then_taken_over)
    with pytest.raises(LockedError):
        await throw_writes.submit(mongo, _submit(match.match_id), "ipad-one")

    assert await _points(mongo, match.match_id) == {"t-1": 3}


async def test_a_throw_into_a_match_deleted_meanwhile_is_not_left_behind(mongo, monkeypatch):
    match = await _held_match(mongo)
    _then(monkeypatch, "submit_throw", lambda: MatchRepository(mongo).delete_match(match.match_id))

    with pytest.raises(Exception, match="Match not found"):
        await throw_writes.submit(mongo, _submit(match.match_id), "ipad-one")

    assert await _points(mongo, match.match_id) == {}


async def test_a_tie_breaker_write_checks_the_lock_itself(mongo):
    match = await _held_match(mongo)
    repo = MatchRepository(mongo)
    throw = TieBreakerThrow(throw_id="tb-1", timestamp=match.timestamp, player_id="a", points=5)

    async def write(holder):
        return await repo.add_tie_breaker_throw(match.match_id, 0, throw, phase="bull", opens=True, holder=holder)

    assert not await write("ipad-two")
    await repo.unlock_match(match.match_id, "ipad-one")
    await repo.finish_match(match.match_id)
    assert not await write("ipad-one")  # finished: only its Lock's holder
    await repo.lock_match(match.match_id, "ipad-one")
    assert await write("ipad-one")
    await repo.start_delete(match.match_id)
    assert not await repo.add_tie_breaker_throw(
        match.match_id, 0, throw.model_copy(update={"player_id": "b"}), phase="bull", opens=False, holder="ipad-one",
    )
