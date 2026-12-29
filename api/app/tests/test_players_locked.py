"""The Players of a Swiss Tournament are locked from the first Throw of Swiss
Round 1 until Generate Scores: nobody is added, leaves early, is Removed or
comes back. New Players stay out for the rest of the Event."""
from datetime import UTC, datetime

import pytest

from app.integrations.checkfront.models import CheckfrontBooking
from app.models.event import EventCreate
from app.repositories.event_repository import EventRepository
from app.services import roster, throw_writes
from app.services.checkfront_events import sync_checkfront_booking
from app.services.errors import ConflictError, LockedError
from app.tests.helpers import VENUE_ID, admin_cookies, generate, headers, open_match, throw_round, venue_repo, win

START = datetime(2026, 12, 29, 18, tzinfo=UTC)


@pytest.fixture
def staff(client, auth_token):
    """Calls the API as signed-in Staff: ``staff("post", "/event/...", json)``."""
    def call(method, path, body=None, **params):
        kwargs = {} if body is None else {"json": body}
        return getattr(client, method)(path, params=params, headers=headers(auth_token), **kwargs)
    return call


def _event(staff, event_type="tournament", pairing_style="swiss", swiss_rounds=1):
    body = {"event_name": "Lock", "event_type": event_type, "players": ["Ann", "Ben", "Cat", "Dov"]}
    event_id = staff("post", "/event", body).json()["event_id"]
    config = {"swiss_matches_per_player": swiss_rounds, "swiss_rounds_per_match": 1, "pairing_style": pairing_style}
    assert staff("put", f"/event/{event_id}/swiss-config", config).status_code == 200
    return event_id


def _ids(staff, event_id):
    return {p["name"]: p["player_id"] for p in staff("get", f"/event/{event_id}").json()["roster"]}


def _changes(staff, event_id, leaving="Ann", removing="Ben"):
    """The status of adding someone, one Player leaving early and one being Removed."""
    ids = _ids(staff, event_id)
    return [
        staff("post", f"/event/{event_id}/player", {"player_name": "Eve"}).status_code,
        staff("post", f"/event/{event_id}/player/{ids[leaving]}/leave").status_code,
        staff("delete", f"/event/{event_id}/player/{ids[removing]}").status_code,
    ]


def test_players_can_change_until_the_first_throw(client, auth_token, staff):
    event_id = _event(staff)
    generate(client, auth_token, event_id)
    assert staff("get", f"/event/{event_id}").json()["players_locked"] is False
    assert _changes(staff, event_id) == [200, 200, 200]


def test_the_first_throw_locks_the_players(client, auth_token, staff):
    event_id = _event(staff)
    ids = _ids(staff, event_id)
    assert staff("post", f"/event/{event_id}/player/{ids['Cat']}/leave").status_code == 200
    assert staff("delete", f"/event/{event_id}/player/{ids['Dov']}").status_code == 200
    match = generate(client, auth_token, event_id)[0]
    throw_round(client, auth_token, match, 1, [5], [])

    event = staff("get", f"/event/{event_id}").json()
    assert (event["players_locked"], event["closed_to_new_players"]) == (True, True)
    assert _changes(staff, event_id) == [409, 409, 409]
    refusals = [
        staff("post", f"/event/{event_id}/player", {"player_name": "Eve"}),
        staff("post", f"/event/{event_id}/player", {"player_name": "Cat"}),  # Left Early
        staff("post", f"/event/{event_id}/player", {"player_name": "Dov"}),  # Removed
        staff("post", f"/event/{event_id}/player", {"player_name": "Dov", "as_new": True}),
        staff("post", f"/event/{event_id}/player/{ids['Cat']}/return"),
        staff("post", f"/event/{event_id}/player/{ids['Dov']}/return"),
    ]
    for refused in refusals:
        assert refused.status_code == 409
        assert "until Generate Scores" in refused.json()["detail"]
    assert staff("get", f"/event/{event_id}").json()["roster"] == event["roster"]


def test_rename_and_late_still_work_while_locked(client, auth_token, staff):
    event_id = _event(staff)
    match = generate(client, auth_token, event_id)[0]
    throw_round(client, auth_token, match, 1, [5], [])
    ann = _ids(staff, event_id)["Ann"]

    assert staff("patch", f"/event/{event_id}/player/{ann}", {"player_name": "Anna"}).status_code == 200
    assert staff("put", f"/event/{event_id}/player/{ann}/late", {"late": True}).status_code == 200
    assert staff("put", f"/event/{event_id}/player/{ann}/late", {"late": False}).status_code == 200


def test_the_lock_holds_between_swiss_rounds(client, auth_token, staff):
    event_id = _event(staff, swiss_rounds=2)
    for match in generate(client, auth_token, event_id):
        win(client, auth_token, match, match["player_1_id"])
    assert _changes(staff, event_id) == [409, 409, 409]
    assert staff("post", f"/event/{event_id}/swiss/next-round").status_code == 200
    assert _changes(staff, event_id) == [409, 409, 409]


def _scored(client, auth_token, staff, **event):
    """A Tournament whose Pool Play is finished and scores generated: (event_id, its Matches)."""
    event_id = _event(staff, **event)
    matches = generate(client, auth_token, event_id)
    for match in matches:
        win(client, auth_token, match, match["player_1_id"])
    assert staff("post", f"/event/{event_id}/swiss/scores", force=True).status_code == 200
    return event_id, matches


def test_generate_scores_unlocks_all_but_new_players(client, auth_token, staff):
    event_id, _ = _scored(client, auth_token, staff)
    event = staff("get", f"/event/{event_id}").json()
    assert (event["players_locked"], event["closed_to_new_players"]) == (False, True)

    assert _changes(staff, event_id) == [409, 200, 200]

    ids = _ids(staff, event_id)
    assert staff("post", f"/event/{event_id}/player/{ids['Ann']}/return").status_code == 200
    assert staff("post", f"/event/{event_id}/player/{ids['Ben']}/return").status_code == 200
    assert staff("get", f"/event/{event_id}").json()["players"] == ["Ann", "Ben", "Cat", "Dov"]


def test_editing_a_score_after_generate_scores_leaves_the_players_unlocked(client, auth_token, staff):
    event_id, matches = _scored(client, auth_token, staff)
    match_id = matches[0]["match_id"]
    open_match(client, auth_token, match_id)
    throw = staff("get", "/throw/search", match_id=match_id).json()[0]

    assert staff("put", f"/throw/{throw['throw_id']}", {"points": 3}).status_code == 200
    assert staff("get", f"/event/{event_id}").json()["players_locked"] is False

    assert staff("post", f"/match/{match_id}/reopen").status_code == 200
    assert staff("delete", f"/throw/{throw['throw_id']}").status_code == 204
    body = {k: throw[k] for k in ("player_id", "round_id", "match_id")} | {"points": 5}
    assert staff("post", "/throw/submit", body).status_code == 200
    assert staff("get", f"/event/{event_id}").json()["players_locked"] is False
    assert _changes(staff, event_id) == [409, 200, 200]


def test_pairing_another_swiss_round_after_generate_scores_locks_the_players_again(client, auth_token, staff):
    event_id, _ = _scored(client, auth_token, staff, swiss_rounds=2)
    assert staff("get", f"/event/{event_id}").json()["players_locked"] is False

    assert staff("post", f"/event/{event_id}/swiss/next-round").status_code == 200

    assert staff("get", f"/event/{event_id}").json()["players_locked"] is True
    assert _changes(staff, event_id) == [409, 409, 409]
    assert staff("post", f"/event/{event_id}/swiss/scores", force=True).status_code == 200
    assert staff("get", f"/event/{event_id}").json()["players_locked"] is False


def test_deleting_a_mistaken_first_throw_unlocks_the_players(client, auth_token, staff):
    event_id = _event(staff)
    match = generate(client, auth_token, event_id)[0]
    round_id = throw_round(client, auth_token, match, 1, [5], [])
    (throw,) = staff("get", "/throw/search", round_id=round_id).json()
    assert staff("delete", f"/throw/{throw['throw_id']}").status_code == 204
    event = staff("get", f"/event/{event_id}").json()
    assert (event["players_locked"], event["closed_to_new_players"]) == (False, False)
    assert _changes(staff, event_id) == [200, 200, 200]


def test_deleting_one_throw_of_several_leaves_the_players_locked(client, auth_token, staff):
    event_id = _event(staff)
    match = generate(client, auth_token, event_id)[0]
    round_id = throw_round(client, auth_token, match, 1, [5], [3])
    throw = staff("get", "/throw/search", round_id=round_id).json()[0]
    assert staff("delete", f"/throw/{throw['throw_id']}").status_code == 204
    assert staff("get", f"/event/{event_id}").json()["players_locked"] is True


def test_a_first_throw_that_is_not_kept_leaves_the_players_unlocked(client, auth_token, staff, monkeypatch):
    event_id = _event(staff)
    match = generate(client, auth_token, event_id)[0]
    round_id = throw_round(client, auth_token, match, 1, [], [])

    async def lost_lock(*_):
        raise LockedError({"message": "Match is locked by another device", "locked_by": "ipad-two"})  # glossary-ok: the API's message
    monkeypatch.setattr(throw_writes, "submit", lost_lock)
    body = {"player_id": match["player_1_id"], "match_id": match["match_id"], "round_id": round_id, "points": 5}
    assert staff("post", "/throw/submit", body).status_code == 423

    assert staff("get", f"/event/{event_id}").json()["players_locked"] is False


@pytest.mark.parametrize("event_type, pairing_style", [
    ("standard", "swiss"), ("standard", "round_robin"), ("tournament", "round_robin"),
])
def test_other_events_are_never_locked(client, auth_token, staff, event_type, pairing_style):
    event_id = _event(staff, event_type, pairing_style)
    match = generate(client, auth_token, event_id)[0]
    throw_round(client, auth_token, match, 1, [5], [])
    event = staff("get", f"/event/{event_id}").json()
    assert (event["players_locked"], event["closed_to_new_players"]) == (False, False)
    assert _changes(staff, event_id) == [200, 200, 200]


def test_a_throw_added_in_the_admin_panel_locks_the_players(client, auth_token, staff):
    event_id = _event(staff)
    match = generate(client, auth_token, event_id)[0]
    throw = {"player_id": match["player_1_id"], "match_id": match["match_id"], "round_id": "r", "points": 5}
    assert client.post("/admin/create/throw", json=throw, cookies=admin_cookies()).status_code == 200
    assert staff("get", f"/event/{event_id}").json()["players_locked"] is True


@pytest.mark.parametrize("scores_generated", [False, True])
async def test_a_booking_update_adds_no_players_once_locked(monkeypatch, scores_generated):
    monkeypatch.setenv("CHECKFRONT_GROUP_MODE", "session")
    repo = venue_repo()

    def booking(booking_id, name, *others):
        return CheckfrontBooking(
            booking_id=booking_id, code=f"B-{booking_id}", status="PAID", customer_name=name,
            extra_player_names=list(others), start_date=START, item_ids=["42"], item_skus=["swiss"],
        )

    event = await sync_checkfront_booking(repo, booking("1", "Ann", "Ben"), VENUE_ID)
    await repo.update_event_fields(event.event_id, {"event_type": "tournament", "pairing_style": "swiss"})
    await repo.lock_players(event.event_id)
    if scores_generated:
        await repo.update_event_fields(event.event_id, {"standings_generated_at": datetime.now(UTC)})

    # The same Booking with another name on it, then another Booking of the session
    await sync_checkfront_booking(repo, booking("1", "Ann", "Ben", "Eve"), VENUE_ID)
    updated = await sync_checkfront_booking(repo, booking("2", "Fay"), VENUE_ID)

    assert updated.event_id == event.event_id
    assert updated.players == ["Ann", "Ben"]
    assert updated.checkfront_booking_ids == ["1", "2"]


async def _tournament(mongo):
    repo = EventRepository(mongo)
    return repo, await repo.create_event(
        EventCreate(event_name="Race", players=["Ann", "Ben"], event_type="tournament"), "u",
    )


@pytest.mark.parametrize("change", ["add", "leave", "remove"])
async def test_a_first_throw_landing_during_a_change_refuses_it(mongo, monkeypatch, change):
    repo, event = await _tournament(mongo)
    ann = event.roster[0].player_id
    real = EventRepository.get_event
    reads = 0

    async def get_event(self, event_id):
        """The lock lands just after the change has read the Event to write on."""
        nonlocal reads
        found = await real(self, event_id)
        reads += 1
        if reads == 2:
            await repo.lock_players(event_id)
        return found

    monkeypatch.setattr(EventRepository, "get_event", get_event)
    calls = {
        "add": lambda: roster.add_player(mongo, event.event_id, "Eve"),
        "leave": lambda: roster.player_leaves(mongo, event.event_id, ann),
        "remove": lambda: roster.remove_player(mongo, event.event_id, ann),
    }
    with pytest.raises(ConflictError, match="until Generate Scores"):
        await calls[change]()
    stored = await real(repo, event.event_id)
    assert [(p.name, p.status) for p in stored.roster] == [("Ann", "active"), ("Ben", "active")]


async def test_only_the_first_throw_sets_the_lock(mongo):
    repo, event = await _tournament(mongo)
    await repo.lock_players(event.event_id)
    first = (await repo.get_event(event.event_id)).players_locked_at
    assert first is not None
    await repo.lock_players(event.event_id)
    assert (await repo.get_event(event.event_id)).players_locked_at == first
