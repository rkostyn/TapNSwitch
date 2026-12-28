import pytest

from app.db.mongo import DB_NAME
from app.tests.helpers import open_match, play

EVENT_PAYLOAD = {"event_name": "Test Event", "players": ["Alice", "Bob"]}


def auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


def test_create_event(client, auth_token):
    response = client.post("/event", json=EVENT_PAYLOAD, headers=auth_headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert data["event_id"]
    assert data["event_name"] == EVENT_PAYLOAD["event_name"]
    assert data["players"] == EVENT_PAYLOAD["players"]
    assert data["created_by"] == "test-user-id-fixed"
    assert data["is_locked"] is False
    assert data["locked_by"] is None


def test_list_events(client, auth_token):
    create_resp = client.post("/event", json=EVENT_PAYLOAD, headers=auth_headers(auth_token))
    event_id = create_resp.json()["event_id"]
    response = client.get("/event", headers=auth_headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
    created = next(e for e in data if e["event_id"] == event_id)
    assert created["created_by"] == "test-user-id-fixed"


def test_list_events_unauthenticated(client):
    response = client.get("/event")
    assert response.status_code == 401


def test_list_events_filters_by_search(client, auth_token):
    from datetime import UTC, datetime, time
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("America/New_York")
    today = datetime.now(tz).date()
    start = datetime.combine(today, time.min, tzinfo=tz).astimezone(UTC)

    client.post(
        "/event",
        json={
            "event_name": "Brian Party",
            "players": ["Brian Zeng", "Alex"],
            "start_timestamp": start.isoformat().replace("+00:00", "Z"),
        },
        headers=auth_headers(auth_token),
    )
    client.post(
        "/event",
        json={
            "event_name": "Other Group",
            "players": ["Casey", "Dana"],
            "start_timestamp": start.isoformat().replace("+00:00", "Z"),
        },
        headers=auth_headers(auth_token),
    )

    response = client.get("/event", params={"q": "Brian"}, headers=auth_headers(auth_token))
    assert response.status_code == 200
    names = [e["event_name"] for e in response.json()]
    assert names == ["Brian Party"]


@pytest.mark.asyncio
async def test_checkfront_active_defaults_to_today(client, auth_token, mongo_client):
    from datetime import UTC, datetime, time, timedelta
    from zoneinfo import ZoneInfo

    from app.models.event import EventCreate
    from app.repositories.event_repository import EventRepository

    tz = ZoneInfo("America/New_York")
    today = datetime.now(tz).date()
    today_start = datetime.combine(today, time.min, tzinfo=tz).astimezone(UTC)
    yesterday_start = today_start - timedelta(days=1)

    repo = EventRepository(mongo_client)
    await repo.create_checkfront_event(
        EventCreate(event_name="Today Booking", players=["Alice"], start_timestamp=today_start),
        booking_id="today-1",
        booking_code="TODAY-001",
        session_key=None,
        owner="test-user-id-fixed",
    )
    await repo.create_checkfront_event(
        EventCreate(event_name="Yesterday Booking", players=["Bob"], start_timestamp=yesterday_start),
        booking_id="yday-1",
        booking_code="YDAY-001",
        session_key=None,
        owner="test-user-id-fixed",
    )

    response = client.get("/event/checkfront/active", headers=auth_headers(auth_token))
    assert response.status_code == 200
    codes = [e.get("checkfront_booking_code") for e in response.json()]
    assert "TODAY-001" in codes
    assert "YDAY-001" not in codes


@pytest.mark.asyncio
async def test_checkfront_active_hides_placeholder_bookings(client, auth_token, mongo_client):
    from datetime import UTC, datetime, time
    from zoneinfo import ZoneInfo

    from app.models.event import EventCreate
    from app.repositories.event_repository import EventRepository

    tz = ZoneInfo("America/New_York")
    today_start = datetime.combine(datetime.now(tz).date(), time.min, tzinfo=tz).astimezone(UTC)
    repo = EventRepository(mongo_client)
    await repo.create_checkfront_event(
        EventCreate(event_name="Brian Party (ABCD-281026)", players=["Brian"], start_timestamp=today_start),
        booking_id="real-1",
        booking_code="ABCD-281026",
        session_key=None,
        owner="test-user-id-fixed",
    )
    await repo.create_checkfront_event(
        EventCreate(
            event_name="Leagueplaceholder (NSKZ-200626)",
            players=["Leagueplaceholder"],
            start_timestamp=today_start,
        ),
        booking_id="ph-1",
        booking_code="NSKZ-200626",
        session_key=None,
        item_skus=["leagueplaceholder"],
        owner="test-user-id-fixed",
    )

    response = client.get("/event/checkfront/active", headers=auth_headers(auth_token))
    assert response.status_code == 200
    codes = [e.get("checkfront_booking_code") for e in response.json()]
    assert "ABCD-281026" in codes
    assert "NSKZ-200626" not in codes


def test_create_event_unauthenticated(client):
    response = client.post("/event", json=EVENT_PAYLOAD)
    assert response.status_code == 401


def test_get_event(client, auth_token):
    event_id = client.post("/event", json=EVENT_PAYLOAD, headers=auth_headers(auth_token)).json()["event_id"]
    response = client.get(f"/event/{event_id}", headers={"Authorization": f"Bearer {auth_token}"})
    assert response.status_code == 200
    assert response.json()["event_id"] == event_id


def test_get_event_not_found(client, auth_token):
    response = client.get("/event/nonexistent-event-id", headers={"Authorization": f"Bearer {auth_token}"})
    assert response.status_code == 404


def test_lock_event(client, auth_token):
    event_id = client.post("/event", json=EVENT_PAYLOAD, headers=auth_headers(auth_token)).json()["event_id"]
    response = client.post(f"/event/{event_id}/lock", headers=auth_headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert data["is_locked"] is True
    assert data["locked_by"] == "test-user-id-fixed"
    assert data["locked_at"] is not None


def test_lock_event_already_locked(client, auth_token):
    event_id = client.post("/event", json=EVENT_PAYLOAD, headers=auth_headers(auth_token)).json()["event_id"]
    client.post(f"/event/{event_id}/lock", headers=auth_headers(auth_token))
    response = client.post(f"/event/{event_id}/lock", headers=auth_headers(auth_token))
    assert response.status_code == 423


def test_unlock_event(client, auth_token):
    event_id = client.post("/event", json=EVENT_PAYLOAD, headers=auth_headers(auth_token)).json()["event_id"]
    client.post(f"/event/{event_id}/lock", headers=auth_headers(auth_token))
    response = client.post(f"/event/{event_id}/unlock", headers=auth_headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert data["is_locked"] is False
    assert data["locked_by"] is None


@pytest.mark.asyncio
async def test_unlock_event_wrong_user(client, auth_token, mongo_client):
    event_id = client.post("/event", json=EVENT_PAYLOAD, headers=auth_headers(auth_token)).json()["event_id"]
    client.post(f"/event/{event_id}/lock", headers=auth_headers(auth_token))
    collection = await mongo_client.get_collection(DB_NAME, "events")
    await collection.update_one({"event_id": event_id}, {"$set": {"locked_by": "another_user"}})
    response = client.post(f"/event/{event_id}/unlock", headers=auth_headers(auth_token))
    assert response.status_code == 403


def test_lock_event_not_found(client, auth_token):
    response = client.post("/event/nonexistent-event-id/lock", headers=auth_headers(auth_token))
    assert response.status_code == 404


def test_unlock_event_not_found(client, auth_token):
    response = client.post("/event/nonexistent-event-id/unlock", headers=auth_headers(auth_token))
    assert response.status_code == 404


def test_finish_event(client, auth_token):
    event_id = client.post("/event", json=EVENT_PAYLOAD, headers=auth_headers(auth_token)).json()["event_id"]
    response = client.post(f"/event/{event_id}/finish", headers=auth_headers(auth_token))
    assert response.status_code == 200
    data = response.json()
    assert data["is_finished"] is True
    assert data["finished_at"] is not None


def test_finish_event_already_finished(client, auth_token):
    event_id = client.post("/event", json=EVENT_PAYLOAD, headers=auth_headers(auth_token)).json()["event_id"]
    client.post(f"/event/{event_id}/finish", headers=auth_headers(auth_token))
    response = client.post(f"/event/{event_id}/finish", headers=auth_headers(auth_token))
    assert response.status_code == 423


def test_finish_event_not_found(client, auth_token):
    response = client.post("/event/nonexistent-event-id/finish", headers=auth_headers(auth_token))
    assert response.status_code == 404


def test_delete_event(client, auth_token):
    event_id = client.post("/event", json=EVENT_PAYLOAD, headers=auth_headers(auth_token)).json()["event_id"]
    response = client.delete(f"/event/{event_id}", headers=auth_headers(auth_token))
    assert response.status_code == 204
    assert client.get(f"/event/{event_id}", headers={"Authorization": f"Bearer {auth_token}"}).status_code == 404


def test_delete_event_not_found(client, auth_token):
    response = client.delete("/event/nonexistent-event-id", headers=auth_headers(auth_token))
    assert response.status_code == 404


def test_delete_event_unauthenticated(client, auth_token):
    event_id = client.post("/event", json=EVENT_PAYLOAD, headers=auth_headers(auth_token)).json()["event_id"]
    response = client.delete(f"/event/{event_id}")
    assert response.status_code == 401


def test_create_event_missing_event_name(client, auth_token):
    response = client.post("/event", json={"players": ["Alice"]}, headers=auth_headers(auth_token))
    assert response.status_code == 422


def test_create_event_empty_event_name(client, auth_token):
    response = client.post("/event", json={"event_name": "", "players": ["Alice"]}, headers=auth_headers(auth_token))
    assert response.status_code == 422


def test_create_event_missing_players(client, auth_token):
    response = client.post("/event", json={"event_name": "Test"}, headers=auth_headers(auth_token))
    assert response.status_code == 422


def test_create_event_empty_players(client, auth_token):
    response = client.post("/event", json={"event_name": "Test", "players": []}, headers=auth_headers(auth_token))
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Player management
# ---------------------------------------------------------------------------

def _create_event(client, auth_token, players=None, **extra):
    payload = {"event_name": "Tourney", "players": players or ["Alice", "Bob", "Carol", "Dan"]}
    payload.update(extra)
    return client.post("/event", json=payload, headers=auth_headers(auth_token)).json()


def _set_swiss(client, auth_token, event_id, matches_per_player=2, rounds_per_match=2):
    response = client.put(
        f"/event/{event_id}/swiss-config",
        json={
            "swiss_matches_per_player": matches_per_player,
            "swiss_rounds_per_match": rounds_per_match,
            "pairing_style": "swiss",
        },
        headers=auth_headers(auth_token),
    )
    assert response.status_code == 200
    return response.json()


def test_add_player(client, auth_token):
    event = _create_event(client, auth_token)
    response = client.post(
        f"/event/{event['event_id']}/player", json={"player_name": "Eve"}, headers=auth_headers(auth_token)
    )
    assert response.status_code == 200
    assert "Eve" in response.json()["players"]


def test_add_player_duplicate(client, auth_token):
    event = _create_event(client, auth_token)
    response = client.post(
        f"/event/{event['event_id']}/player", json={"player_name": "Alice"}, headers=auth_headers(auth_token)
    )
    assert response.status_code == 409


def test_add_player_event_not_found(client, auth_token):
    response = client.post(
        "/event/nonexistent/player", json={"player_name": "Eve"}, headers=auth_headers(auth_token)
    )
    assert response.status_code == 404


def test_add_player_finished_event(client, auth_token):
    event = _create_event(client, auth_token)
    client.post(f"/event/{event['event_id']}/finish", headers=auth_headers(auth_token))
    response = client.post(
        f"/event/{event['event_id']}/player", json={"player_name": "Eve"}, headers=auth_headers(auth_token)
    )
    assert response.status_code == 423


def test_remove_player(client, auth_token):
    event = _create_event(client, auth_token)
    response = client.delete(
        f"/event/{event['event_id']}/player/{_pid(client, event["event_id"], 'Bob')}", headers=auth_headers(auth_token)
    )
    assert response.status_code == 200
    assert "Bob" not in response.json()["players"]


def test_remove_player_also_clears_late(client, auth_token):
    event = _create_event(client, auth_token)
    event_id = event["event_id"]
    client.put(f"/event/{event_id}/player/{_pid(client, event_id, 'Bob')}/late", json={"late": True}, headers=auth_headers(auth_token))
    response = client.delete(f"/event/{event_id}/player/{_pid(client, event_id, 'Bob')}", headers=auth_headers(auth_token))
    assert response.status_code == 200
    assert response.json()["late_players"] == []


def test_remove_unknown_player(client, auth_token):
    event = _create_event(client, auth_token)
    response = client.delete(
        f"/event/{event['event_id']}/player/Nobody", headers=auth_headers(auth_token)
    )
    assert response.status_code == 404


def test_remove_player_event_not_found(client, auth_token):
    response = client.delete("/event/nonexistent/player/Bob", headers=auth_headers(auth_token))
    assert response.status_code == 404


def test_remove_player_finished_event(client, auth_token):
    event = _create_event(client, auth_token)
    client.post(f"/event/{event['event_id']}/finish", headers=auth_headers(auth_token))
    response = client.delete(
        f"/event/{event['event_id']}/player/{_pid(client, event["event_id"], 'Bob')}", headers=auth_headers(auth_token)
    )
    assert response.status_code == 423


def test_mark_player_late_and_back(client, auth_token):
    event = _create_event(client, auth_token)
    event_id = event["event_id"]
    response = client.put(
        f"/event/{event_id}/player/{_pid(client, event_id, 'Bob')}/late", json={"late": True}, headers=auth_headers(auth_token)
    )
    assert response.status_code == 200
    assert response.json()["late_players"] == [_pid(client, event_id, "Bob")]
    response = client.put(
        f"/event/{event_id}/player/{_pid(client, event_id, 'Bob')}/late", json={"late": False}, headers=auth_headers(auth_token)
    )
    assert response.status_code == 200
    assert response.json()["late_players"] == []


def test_mark_unknown_player_late(client, auth_token):
    event = _create_event(client, auth_token)
    response = client.put(
        f"/event/{event['event_id']}/player/Nobody/late", json={"late": True}, headers=auth_headers(auth_token)
    )
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Swiss config + generation
# ---------------------------------------------------------------------------

def test_event_defaults_swiss_config(client, auth_token):
    event = _create_event(client, auth_token)
    assert event["swiss_matches_per_player"] == 2
    assert event["swiss_rounds_per_match"] == 2


def test_update_swiss_config(client, auth_token):
    event = _create_event(client, auth_token)
    response = client.put(
        f"/event/{event['event_id']}/swiss-config",
        json={"swiss_matches_per_player": 3, "swiss_rounds_per_match": 1},
        headers=auth_headers(auth_token),
    )
    assert response.status_code == 200
    assert response.json()["swiss_matches_per_player"] == 3
    assert response.json()["swiss_rounds_per_match"] == 1


def test_generate_round_robin_is_default(client, auth_token):
    event = _create_event(client, auth_token)
    assert event["pairing_style"] == "round_robin"
    matches = client.post(f"/event/{event['event_id']}/swiss/generate", headers=auth_headers(auth_token)).json()
    assert len(matches) == 6  # 4 players, everyone plays everyone once
    counts = {}
    for m in matches:
        counts[m["player_1_id"]] = counts.get(m["player_1_id"], 0) + 1
        counts[m["player_2_id"]] = counts.get(m["player_2_id"], 0) + 1
    assert all(c == 3 for c in counts.values())


# Tournament events: swiss is the default pairing style, so the swiss-config
# call above is not needed. Ported from the former tournaments/api copy.

def _tournament(client, auth_token, **extra):
    return _create_event(client, auth_token, event_type="tournament", **extra)


def test_tournament_event_defaults_to_swiss(client, auth_token):
    event = _tournament(client, auth_token)
    assert event["event_type"] == "tournament"
    assert event["pairing_style"] == "swiss"
    response = client.post(f"/event/{event['event_id']}/swiss/generate", headers=auth_headers(auth_token))
    assert response.status_code == 200
    matches = response.json()
    assert len(matches) == 2  # swiss round 1 only: 4 players, each plays once
    counts = {}
    for m in matches:
        assert m["match_type"] == "swiss"
        assert m["rounds_per_match"] == 2
        assert m["swiss_round"] == 1
        counts[m["player_1_id"]] = counts.get(m["player_1_id"], 0) + 1
        counts[m["player_2_id"]] = counts.get(m["player_2_id"], 0) + 1
    assert len(counts) == 4 and all(c == 1 for c in counts.values())


def test_tournament_late_entrant_joins_the_round_in_progress(client, auth_token):
    event_id = _tournament(client, auth_token)["event_id"]
    matches = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token)).json()
    _submit_round_throws(client, auth_token, matches[0], 1, 5, 1)
    client.post(f"/event/{event_id}/player", json={"player_name": "Eve"}, headers=auth_headers(auth_token))
    all_matches = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token)).json()
    eve_matches = [m for m in all_matches if _pid(client, event_id, "Eve") in (m["player_1_id"], m["player_2_id"])]
    # Alone in the round in progress: a bye, then paired with everyone next round
    assert [(m["swiss_round"], m["player_2_id"]) for m in eve_matches] == [(1, "__ghost__")]


def test_tournament_event_round_robin_still_selectable(client, auth_token):
    event = _tournament(client, auth_token)
    response = client.put(
        f"/event/{event['event_id']}/swiss-config",
        json={"swiss_matches_per_player": 2, "swiss_rounds_per_match": 2, "pairing_style": "round_robin"},
        headers=auth_headers(auth_token),
    )
    assert response.json()["pairing_style"] == "round_robin"
    matches = client.post(f"/event/{event['event_id']}/swiss/generate", headers=auth_headers(auth_token)).json()
    assert len(matches) == 6


def test_create_event_defaults_to_standard(client, auth_token):
    event = _create_event(client, auth_token)
    assert event["event_type"] == "standard"
    fetched = client.get(f"/event/{event['event_id']}", headers={"Authorization": f"Bearer {auth_token}"}).json()
    assert (fetched["event_type"], fetched["pairing_style"]) == ("standard", "round_robin")


def test_create_event_with_type_round_trips(client, auth_token):
    event = _tournament(client, auth_token)
    fetched = client.get(f"/event/{event['event_id']}", headers={"Authorization": f"Bearer {auth_token}"}).json()
    assert (fetched["event_type"], fetched["pairing_style"]) == ("tournament", "swiss")


def test_create_event_rejects_unknown_type(client, auth_token):
    response = client.post(
        "/event",
        json={"event_name": "X", "players": ["A", "B"], "event_type": "league"},
        headers=auth_headers(auth_token),
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_checkfront_event_is_standard(mongo_client):
    from app.models.event import EventCreate
    from app.repositories.event_repository import EventRepository

    repo = EventRepository(mongo_client)
    # Even if a caller hands in a tournament EventCreate, imports are standard.
    create = EventCreate(event_name="Group", players=["A", "B"], event_type="tournament")
    event, _ = await repo.create_checkfront_event(create, booking_id="pm-1", booking_code="PM-1", session_key=None, owner="venue-user-id")
    assert (event.event_type, event.pairing_style) == ("standard", "round_robin")


@pytest.mark.asyncio
async def test_checkfront_event_takes_its_ruleset_like_any_event(mongo_client):
    from app.models.event import EventCreate
    from app.repositories.event_repository import EventRepository

    repo = EventRepository(mongo_client)
    urban = EventCreate(event_name="Group", players=["A", "B"], ruleset="urban")
    event, _ = await repo.create_checkfront_event(urban, booking_id="pm-2", booking_code="PM-2", session_key=None, owner="venue-user-id")
    assert event.ruleset == "urban"
    unset = EventCreate(event_name="Group", players=["A", "B"])
    event, _ = await repo.create_checkfront_event(unset, booking_id="pm-3", booking_code="PM-3", session_key=None, owner="venue-user-id")
    assert event.ruleset == "iatf"


@pytest.mark.asyncio
async def test_legacy_event_without_type_reads_as_standard(client, auth_token, mongo_client):
    from datetime import UTC, datetime

    from app.db.mongo import DB_NAME

    events = await mongo_client.get_collection(DB_NAME, "events")
    # A document from before event types (and before pairing styles) existed.
    await events.insert_one({
        "owner": "test-user-id-fixed",
        "event_id": "legacy-event-1", "event_name": "Old group", "players": ["A", "B", "C"],
        "created_by": "u", "timestamp": datetime.now(UTC), "is_finished": False,
    })
    fetched = client.get("/event/legacy-event-1", headers={"Authorization": f"Bearer {auth_token}"}).json()
    assert (fetched["event_type"], fetched["pairing_style"]) == ("standard", "round_robin")
    # The type switch's conditional write must treat the missing field as standard.
    switched = client.put(
        "/event/legacy-event-1/type", json={"event_type": "tournament"}, headers=auth_headers(auth_token),
    )
    assert switched.status_code == 200
    assert (switched.json()["event_type"], switched.json()["pairing_style"]) == ("tournament", "swiss")


# PUT /event/{event_id}/type

def _set_type(client, auth_token, event_id, event_type):
    return client.put(f"/event/{event_id}/type", json={"event_type": event_type}, headers=auth_headers(auth_token))


def test_set_type_standard_to_tournament_resets_style(client, auth_token):
    event_id = _create_event(client, auth_token)["event_id"]
    response = _set_type(client, auth_token, event_id, "tournament")
    assert response.status_code == 200
    assert (response.json()["event_type"], response.json()["pairing_style"]) == ("tournament", "swiss")
    assert client.get(f"/event/{event_id}", headers={"Authorization": f"Bearer {auth_token}"}).json()["event_type"] == "tournament"


def test_set_type_tournament_to_standard_resets_style(client, auth_token):
    event_id = _tournament(client, auth_token)["event_id"]
    response = _set_type(client, auth_token, event_id, "standard")
    assert response.status_code == 200
    assert (response.json()["event_type"], response.json()["pairing_style"]) == ("standard", "round_robin")


def test_set_type_resets_a_style_staff_picked(client, auth_token):
    event_id = _create_event(client, auth_token)["event_id"]
    _set_swiss(client, auth_token, event_id)
    assert _set_type(client, auth_token, event_id, "tournament").json()["pairing_style"] == "swiss"
    assert _set_type(client, auth_token, event_id, "standard").json()["pairing_style"] == "round_robin"
    # Staff can still change the style afterwards.
    assert _set_swiss(client, auth_token, event_id)["pairing_style"] == "swiss"


def test_set_type_to_current_type_is_noop(client, auth_token):
    event_id = _tournament(client, auth_token)["event_id"]
    client.put(
        f"/event/{event_id}/swiss-config",
        json={"swiss_matches_per_player": 2, "swiss_rounds_per_match": 2, "pairing_style": "round_robin"},
        headers=auth_headers(auth_token),
    )
    response = _set_type(client, auth_token, event_id, "tournament")
    assert response.status_code == 200
    assert (response.json()["event_type"], response.json()["pairing_style"]) == ("tournament", "round_robin")


def test_set_type_unknown_event_is_404(client, auth_token):
    assert _set_type(client, auth_token, "no-such-event", "tournament").status_code == 404


def test_set_type_finished_event_is_423(client, auth_token):
    event_id = _create_event(client, auth_token)["event_id"]
    client.post(f"/event/{event_id}/finish", headers=auth_headers(auth_token))
    assert _set_type(client, auth_token, event_id, "tournament").status_code == 423


def test_set_type_after_swiss_generation_is_409(client, auth_token):
    event_id = _create_event(client, auth_token)["event_id"]
    client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token))
    response = _set_type(client, auth_token, event_id, "tournament")
    assert response.status_code == 409
    assert isinstance(response.json()["detail"], str)
    assert client.get(f"/event/{event_id}", headers={"Authorization": f"Bearer {auth_token}"}).json()["event_type"] == "standard"


def test_set_type_after_manual_match_is_409(client, auth_token):
    event_id = _create_event(client, auth_token)["event_id"]
    created = client.post(
        "/match",
        json={"event_id": event_id, "player_1_id": "Alice", "player_2_id": "Bob", "sequence": 1},
        headers=auth_headers(auth_token),
    )
    assert created.status_code == 200
    response = _set_type(client, auth_token, event_id, "tournament")
    assert response.status_code == 409
    assert isinstance(response.json()["detail"], str)


def test_set_type_rejects_unknown_type(client, auth_token):
    event_id = _create_event(client, auth_token)["event_id"]
    assert _set_type(client, auth_token, event_id, "league").status_code == 422


def test_set_type_unauthenticated(client, auth_token):
    event_id = _create_event(client, auth_token)["event_id"]
    response = client.put(f"/event/{event_id}/type", json={"event_type": "tournament"})
    assert response.status_code == 401
    assert client.get(f"/event/{event_id}", headers={"Authorization": f"Bearer {auth_token}"}).json()["event_type"] == "standard"


def test_generate_swiss_matches(client, auth_token):
    event = _create_event(client, auth_token)
    _set_swiss(client, auth_token, event["event_id"])
    response = client.post(f"/event/{event['event_id']}/swiss/generate", headers=auth_headers(auth_token))
    assert response.status_code == 200
    matches = response.json()
    assert len(matches) == 2  # swiss round 1 only: 4 players, each plays once
    counts = {}
    for m in matches:
        assert m["match_type"] == "swiss"
        assert m["rounds_per_match"] == 2
        assert m["swiss_round"] == 1
        counts[m["player_1_id"]] = counts.get(m["player_1_id"], 0) + 1
        counts[m["player_2_id"]] = counts.get(m["player_2_id"], 0) + 1
    assert len(counts) == 4 and all(c == 1 for c in counts.values())


def test_regenerate_swiss_when_unplayed(client, auth_token):
    # Adding a player and regenerating before any throws rebuilds the schedule
    event = _create_event(client, auth_token)
    event_id = event["event_id"]
    client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token))
    client.post(f"/event/{event_id}/player", json={"player_name": "Eve"}, headers=auth_headers(auth_token))
    response = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token))
    assert response.status_code == 200
    players_in_matches = {p for m in response.json() for p in (m["player_1_id"], m["player_2_id"])}
    assert _pid(client, event_id, "Eve") in players_in_matches


def test_add_player_after_scores_appends_matches(client, auth_token):
    # A late entrant can join even after a match is scored: their matches are
    # appended and the already-scored matches are left untouched.
    event = _create_event(client, auth_token)
    event_id = event["event_id"]
    _set_swiss(client, auth_token, event_id)
    matches = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token)).json()
    _submit_round_throws(client, auth_token, matches[0], 1, 5, 1)
    scored_id = matches[0]["match_id"]

    client.post(f"/event/{event_id}/player", json={"player_name": "Eve"}, headers=auth_headers(auth_token))
    response = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token))
    assert response.status_code == 200
    all_matches = response.json()

    # Original scored match is still present and unchanged
    assert any(m["match_id"] == scored_id for m in all_matches)
    # Eve throws in the round in progress (a bye, as the only new thrower)
    eve_matches = [m for m in all_matches if _pid(client, event_id, "Eve") in (m["player_1_id"], m["player_2_id"])]
    assert [m["swiss_round"] for m in eve_matches] == [1]


def test_regenerate_swiss_after_scores_without_new_players_is_noop(client, auth_token):
    event = _create_event(client, auth_token, players=["Alice", "Bob"])
    event_id = event["event_id"]
    matches = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token)).json()
    _submit_round_throws(client, auth_token, matches[0], 1, 5, 1)
    response = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token))
    assert response.status_code == 200
    assert len(response.json()) == len(matches)


def test_swiss_config_editable_until_scores(client, auth_token):
    # Config stays editable after generation, as long as no throws are recorded
    event = _create_event(client, auth_token)
    client.post(f"/event/{event['event_id']}/swiss/generate", headers=auth_headers(auth_token))
    response = client.put(
        f"/event/{event['event_id']}/swiss-config",
        json={"swiss_matches_per_player": 3, "swiss_rounds_per_match": 1},
        headers=auth_headers(auth_token),
    )
    assert response.status_code == 200


def test_swiss_config_locked_after_scores(client, auth_token):
    event = _create_event(client, auth_token, players=["Alice", "Bob"])
    event_id = event["event_id"]
    matches = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token)).json()
    _submit_round_throws(client, auth_token, matches[0], 1, 5, 1)
    response = client.put(
        f"/event/{event_id}/swiss-config",
        json={"swiss_matches_per_player": 3, "swiss_rounds_per_match": 1},
        headers=auth_headers(auth_token),
    )
    assert response.status_code == 409


def test_generate_swiss_odd_imbalance_adds_ghost(client, auth_token):
    # 5 players x 1 match each is odd, so one player gets a ghost match
    event = _create_event(client, auth_token, players=["Alice", "Bob", "Carol", "Dan", "Eve"])
    event_id = event["event_id"]
    _set_swiss(client, auth_token, event_id, matches_per_player=1, rounds_per_match=2)
    matches = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token)).json()
    ghost_matches = [m for m in matches if m["player_2_id"] == "__ghost__"]
    assert len(ghost_matches) == 1
    # Everyone still gets exactly one match
    counts = {}
    for m in matches:
        for p in (m["player_1_id"], m["player_2_id"]):
            if p != "__ghost__":
                counts[p] = counts.get(p, 0) + 1
    assert all(c == 1 for c in counts.values())
    assert len(counts) == 5


def test_generate_swiss_late_players_last(client, auth_token):
    event = _create_event(client, auth_token)
    event_id = event["event_id"]
    client.put(f"/event/{event_id}/player/{_pid(client, event_id, 'Dan')}/late", json={"late": True}, headers=auth_headers(auth_token))
    matches = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token)).json()
    dan = _pid(client, event_id, "Dan")
    involves_late = [dan in (m["player_1_id"], m["player_2_id"]) for m in matches]
    first_late = involves_late.index(True)
    assert all(involves_late[first_late:])


# ---------------------------------------------------------------------------
# Swiss scores / standings / bracket
# ---------------------------------------------------------------------------

_TOKEN: dict = {}


@pytest.fixture(autouse=True)
def _remember_token(auth_token):
    """Helpers below read with the test user's token."""
    _TOKEN["value"] = auth_token


def _pid(client, event_id, name):
    auth_token = _TOKEN["value"]
    roster = client.get(f"/event/{event_id}", headers={"Authorization": f"Bearer {auth_token}"}).json()["roster"]
    return next(p["player_id"] for p in roster if p["name"] == name and p["status"] != "removed")


def _submit_round_throws(client, auth_token, match, round_seq, p1_points, p2_points):
    round_resp = client.post(
        "/round",
        json={
            "match_id": match["match_id"],
            "player_1_id": match["player_1_id"],
            "player_2_id": match["player_2_id"],
            "sequence": round_seq,
        },
        headers=auth_headers(auth_token),
    )
    assert round_resp.status_code == 200
    round_id = round_resp.json()["round_id"]
    for player, points in ((match["player_1_id"], p1_points), (match["player_2_id"], p2_points)):
        resp = client.post(
            "/throw/submit",
            json={
                "player_id": player,
                "round_id": round_id,
                "match_id": match["match_id"],
                "event_id": match["event_id"],
                "points": points,
            },
            headers=auth_headers(auth_token),
        )
        assert resp.status_code == 200


def test_swiss_scores_and_standings(client, auth_token):
    event = _create_event(client, auth_token, players=["Alice", "Bob"])
    event_id = event["event_id"]
    _set_swiss(client, auth_token, event_id)
    alice = _pid(client, event_id, "Alice")
    # Alice wins both swiss rounds; round 2 is paired once round 1 is finished
    for swiss_round in (1, 2):
        if swiss_round == 1:
            matches = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token)).json()
        else:
            response = client.post(f"/event/{event_id}/swiss/next-round", headers=auth_headers(auth_token))
            assert response.status_code == 200
            matches = [m for m in response.json() if m["swiss_round"] == 2]
        (match,) = matches
        play(client, auth_token, match, alice, [(5, 1)])

    response = client.post(f"/event/{event_id}/swiss/scores", headers=auth_headers(auth_token))
    assert response.status_code == 200
    standings = response.json()
    assert standings[0]["player"] == _pid(client, event_id, "Alice")
    assert standings[0]["points"] == 10
    assert standings[0]["rounds_won"] == 2
    assert standings[0]["match_wins"] == 2 and standings[1]["match_wins"] == 0
    assert standings[1]["strength"] == 4  # Bob met Alice twice, and she has 2 wins
    assert standings[1]["player"] == _pid(client, event_id, "Bob")

    # Stored standings are retrievable
    response = client.get(f"/event/{event_id}/standings", headers={"Authorization": f"Bearer {auth_token}"})
    assert response.status_code == 200
    assert response.json()[0]["player"] == _pid(client, event_id, "Alice")


def test_standings_before_scores_404(client, auth_token):
    event = _create_event(client, auth_token)
    response = client.get(f"/event/{event['event_id']}/standings", headers={"Authorization": f"Bearer {auth_token}"})
    assert response.status_code == 404


def test_swiss_scores_without_matches_conflicts(client, auth_token):
    event = _create_event(client, auth_token)
    response = client.post(f"/event/{event['event_id']}/swiss/scores", headers=auth_headers(auth_token))
    assert response.status_code == 409


def test_generate_bracket_requires_standings(client, auth_token):
    event = _create_event(client, auth_token)
    response = client.post(
        f"/event/{event['event_id']}/bracket/generate", json={}, headers=auth_headers(auth_token)
    )
    assert response.status_code == 409


def _event_through_swiss(client, auth_token, players):
    event = _create_event(client, auth_token, players=players)
    event_id = event["event_id"]
    matches = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token)).json()
    # Deterministic scoring: alphabetical order wins
    for match in matches:
        p1_wins = match["player_1_id"] < match["player_2_id"]
        _submit_round_throws(client, auth_token, match, 1, 5 if p1_wins else 1, 1 if p1_wins else 5)
    client.post(f"/event/{event_id}/swiss/scores", headers=auth_headers(auth_token))
    return event_id


def test_generate_bracket_default_three_rounds(client, auth_token):
    event_id = _event_through_swiss(client, auth_token, ["Alice", "Bob", "Carol", "Dan"])
    response = client.post(f"/event/{event_id}/bracket/generate", json={}, headers=auth_headers(auth_token))
    assert response.status_code == 200
    matches = response.json()
    assert len(matches) == 3
    assert all(m["rounds_per_match"] == 3 for m in matches)
    assert all(m["match_type"] == "bracket" for m in matches)

    bracket = client.get(f"/event/{event_id}/bracket", headers={"Authorization": f"Bearer {auth_token}"}).json()
    assert len(bracket) == 3


def test_generate_bracket_custom_rounds(client, auth_token):
    event_id = _event_through_swiss(client, auth_token, ["Alice", "Bob"])
    response = client.post(
        f"/event/{event_id}/bracket/generate", json={"rounds_per_match": 1}, headers=auth_headers(auth_token)
    )
    assert response.status_code == 200
    assert all(m["rounds_per_match"] == 1 for m in response.json())


def test_generate_bracket_twice_conflicts(client, auth_token):
    event_id = _event_through_swiss(client, auth_token, ["Alice", "Bob"])
    client.post(f"/event/{event_id}/bracket/generate", json={}, headers=auth_headers(auth_token))
    response = client.post(f"/event/{event_id}/bracket/generate", json={}, headers=auth_headers(auth_token))
    assert response.status_code == 409


def test_bracket_winner_advances(client, auth_token):
    event_id = _event_through_swiss(client, auth_token, ["Alice", "Bob", "Carol", "Dan"])
    bracket = client.post(f"/event/{event_id}/bracket/generate", json={}, headers=auth_headers(auth_token)).json()
    semi = next(m for m in bracket if m["bracket_round"] == 1 and m["bracket_slot"] == 0)
    final = next(m for m in bracket if m["bracket_round"] == 2)

    play(client, auth_token, semi, semi["player_1_id"], [(5, 0)])
    response = client.get(f"/match/{semi['match_id']}", headers=auth_headers(auth_token))
    assert response.json()["winner_id"] == semi["player_1_id"]

    updated_final = client.get(f"/match/{final['match_id']}", headers={"Authorization": f"Bearer {auth_token}"}).json()
    assert updated_final["player_1_id"] == semi["player_1_id"]


def _advanced_semi(client, auth_token):
    """A one-Round semifinal won 3 to 1 by Player 1, who has gone through to
    the final, open again for editing its scores. Returns the semi, the
    final, and the semi's Throws by points."""
    event_id = _event_through_swiss(client, auth_token, ["Alice", "Bob", "Carol", "Dan"])
    bracket = client.post(f"/event/{event_id}/bracket/generate", json={"rounds_per_match": 1},
                          headers=auth_headers(auth_token)).json()
    semi = next(m for m in bracket if m["bracket_round"] == 1 and m["bracket_slot"] == 0)
    final = next(m for m in bracket if m["bracket_round"] == 2)
    play(client, auth_token, semi, semi["player_1_id"], [(3, 1)])
    open_match(client, auth_token, semi["match_id"])
    throws = client.get("/throw/search", params={"match_id": semi["match_id"]}, headers=auth_headers(auth_token)).json()
    by_points = {(t["player_id"] == semi["player_1_id"], t["points"]): t["throw_id"] for t in throws}
    return semi, final, by_points


def _get_match(client, auth_token, match):
    return client.get(f"/match/{match['match_id']}", headers=auth_headers(auth_token)).json()


def test_an_edit_that_would_change_an_advanced_bracket_winner_is_refused(client, auth_token):
    semi, final, throws = _advanced_semi(client, auth_token)

    # Player 2's 1 becomes a 5: Player 2 would take the semi
    response = client.put(f"/throw/{throws[(False, 1)]}", json={"points": 5}, headers=auth_headers(auth_token))

    assert response.status_code == 409
    assert "next Bracket Round" in response.json()["detail"]
    assert _get_match(client, auth_token, semi)["winner_id"] == semi["player_1_id"]
    assert _get_match(client, auth_token, final)["player_1_id"] == semi["player_1_id"]
    stored = client.get(f"/throw/{throws[(False, 1)]}", headers=auth_headers(auth_token)).json()
    assert stored["points"] == 1


def test_a_delete_that_would_change_an_advanced_bracket_winner_is_refused(client, auth_token):
    semi, _final, throws = _advanced_semi(client, auth_token)

    # Without Player 1's 3, Player 2 would take the semi 1 to 0
    response = client.delete(f"/throw/{throws[(True, 3)]}", headers=auth_headers(auth_token))

    assert response.status_code == 409
    assert "next Bracket Round" in response.json()["detail"]
    assert client.get(f"/throw/{throws[(True, 3)]}", headers=auth_headers(auth_token)).status_code == 200


def test_an_edit_that_keeps_an_advanced_bracket_winner_is_allowed(client, auth_token):
    semi, _final, throws = _advanced_semi(client, auth_token)

    response = client.put(f"/throw/{throws[(False, 1)]}", json={"points": 0}, headers=auth_headers(auth_token))

    assert response.status_code == 200
    assert _get_match(client, auth_token, semi)["winner_id"] == semi["player_1_id"]


def test_an_advanced_bracket_match_cannot_be_reopened(client, auth_token):
    semi, _final, _throws = _advanced_semi(client, auth_token)

    response = client.post(f"/match/{semi['match_id']}/reopen", headers=auth_headers(auth_token))

    assert response.status_code == 409
    assert _get_match(client, auth_token, semi)["is_finished"] is True


def test_deleting_a_round_that_would_change_an_advanced_bracket_winner_is_refused(client, auth_token):
    semi, _final, throws = _advanced_semi(client, auth_token)
    round_id = client.get(f"/throw/{throws[(True, 3)]}", headers=auth_headers(auth_token)).json()["round_id"]

    response = client.delete(f"/round/{round_id}", headers=auth_headers(auth_token))

    assert response.status_code == 409
    assert "next Bracket Round" in response.json()["detail"]
    assert client.get(f"/round/{round_id}", headers=auth_headers(auth_token)).status_code == 200


def test_an_advanced_bracket_match_cannot_be_deleted(client, auth_token):
    semi, _final, _throws = _advanced_semi(client, auth_token)

    response = client.delete(f"/match/{semi['match_id']}", headers=auth_headers(auth_token))

    assert response.status_code == 409
    assert "next Bracket Round" in response.json()["detail"]
    assert _get_match(client, auth_token, semi)["winner_id"] == semi["player_1_id"]


def test_an_advanced_bracket_match_keeps_its_rounds(client, auth_token):
    semi, _final, _throws = _advanced_semi(client, auth_token)

    response = client.patch(f"/match/{semi['match_id']}/rounds", json={"rounds_per_match": 3},
                            headers=auth_headers(auth_token))

    assert response.status_code in (409, 423)
    assert _get_match(client, auth_token, semi)["rounds_per_match"] == 1


def test_bracket_seeds_follow_a_throw_edited_after_generate_scores(client, auth_token):
    """Standings are live: a Pool Play Throw edited after Generate Scores
    changes the seeds the Bracket is generated from."""
    event = _create_event(client, auth_token, players=["Alice", "Bob"])
    event_id = event["event_id"]
    _set_swiss(client, auth_token, event_id, matches_per_player=1, rounds_per_match=1)
    (match,) = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token)).json()
    alice, bob = _pid(client, event_id, "Alice"), _pid(client, event_id, "Bob")
    play(client, auth_token, match, alice, [(5, 1)])
    client.post(f"/event/{event_id}/swiss/scores", headers=auth_headers(auth_token))

    # Alice's 5 was really a 0: Bob takes the Round, the Match and the top seed
    open_match(client, auth_token, match["match_id"])
    throws = client.get("/throw/search", params={"match_id": match["match_id"]}, headers=auth_headers(auth_token)).json()
    alices_five = next(t for t in throws if t["player_id"] == alice and t["points"] == 5)
    edited = client.put(f"/throw/{alices_five['throw_id']}", json={"points": 0}, headers=auth_headers(auth_token))
    assert edited.status_code == 200

    response = client.post(f"/event/{event_id}/bracket/generate", json={}, headers=auth_headers(auth_token))
    assert response.status_code == 200
    (final,) = response.json()
    assert (final["player_1_id"], final["player_2_id"]) == (bob, alice)


# Ruleset: picked when the Event is created, locked after that

def _get_event(client, auth_token, event_id):
    return client.get(f"/event/{event_id}", headers=auth_headers(auth_token)).json()


def test_create_event_stores_its_ruleset(client, auth_token):
    event = _create_event(client, auth_token, ruleset="urban")
    assert event["ruleset"] == "urban"
    assert _get_event(client, auth_token, event["event_id"])["ruleset"] == "urban"


def test_event_created_without_a_ruleset_is_iatf(client, auth_token):
    event = _create_event(client, auth_token)
    assert _get_event(client, auth_token, event["event_id"])["ruleset"] == "iatf"


def test_create_event_rejects_an_unknown_ruleset(client, auth_token):
    response = client.post(
        "/event", json={**EVENT_PAYLOAD, "ruleset": "darts"}, headers=auth_headers(auth_token),
    )
    assert response.status_code == 422


def test_changing_event_type_keeps_the_ruleset(client, auth_token):
    event_id = _create_event(client, auth_token, ruleset="urban")["event_id"]
    assert _set_type(client, auth_token, event_id, "tournament").json()["ruleset"] == "urban"
    assert _set_type(client, auth_token, event_id, "standard").json()["ruleset"] == "urban"


def _rulesets(matches):
    return {m["ruleset"] for m in matches}


def test_round_robin_matches_get_the_events_ruleset(client, auth_token):
    event_id = _create_event(client, auth_token, ruleset="urban")["event_id"]
    matches = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token)).json()
    assert matches and _rulesets(matches) == {"urban"}


def test_swiss_rounds_get_the_events_ruleset(client, auth_token):
    event_id = _tournament(client, auth_token, ruleset="urban")["event_id"]
    first_round = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token)).json()
    for match in first_round:
        play(client, auth_token, match, match["player_1_id"], [(5, 1)])
    both_rounds = client.post(f"/event/{event_id}/swiss/next-round", headers=auth_headers(auth_token)).json()
    assert {m["swiss_round"] for m in both_rounds} == {1, 2}
    assert _rulesets(both_rounds) == {"urban"}


def test_late_entrant_matches_get_the_events_ruleset(client, auth_token):
    event_id = _create_event(client, auth_token, ruleset="urban")["event_id"]
    matches = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token)).json()
    _submit_round_throws(client, auth_token, matches[0], 1, 5, 1)
    client.post(f"/event/{event_id}/player", json={"player_name": "Eve"}, headers=auth_headers(auth_token))
    all_matches = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token)).json()
    eve = _pid(client, event_id, "Eve")
    eve_matches = [m for m in all_matches if eve in (m["player_1_id"], m["player_2_id"])]
    assert eve_matches and _rulesets(eve_matches) == {"urban"}


def test_bracket_matches_get_the_events_ruleset(client, auth_token):
    event_id = _create_event(client, auth_token, players=["Alice", "Bob", "Carol"], ruleset="urban")["event_id"]
    matches = client.post(f"/event/{event_id}/swiss/generate", headers=auth_headers(auth_token)).json()
    for match in matches:
        _submit_round_throws(client, auth_token, match, 1, 5, 1)
    client.post(f"/event/{event_id}/swiss/scores", headers=auth_headers(auth_token))
    bracket = client.post(f"/event/{event_id}/bracket/generate", json={}, headers=auth_headers(auth_token)).json()
    # Three Players fill a four-seed Bracket: two slots in the first Bracket Round
    # (one a Bye, stored already finished and never played) and the final
    assert len(bracket) == 3
    assert _rulesets(bracket) == {"urban"}


def test_swiss_config_does_not_change_the_ruleset(client, auth_token):
    event_id = _create_event(client, auth_token, ruleset="urban")["event_id"]
    response = client.put(
        f"/event/{event_id}/swiss-config",
        json={"swiss_matches_per_player": 2, "swiss_rounds_per_match": 2, "ruleset": "iatf"},
        headers=auth_headers(auth_token),
    )
    assert response.status_code == 200
    assert _get_event(client, auth_token, event_id)["ruleset"] == "urban"
