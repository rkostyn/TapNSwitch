from collections.abc import Callable
from datetime import UTC, date, datetime

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.db.mongo import DB_NAME, MongoClient
from app.logger import get_logger
from app.models.event import Event, EventCreate, EventType, PairingStyle, RosterPlayer
from app.repositories.documents import new_event_document
from app.services.errors import ConflictError
from app.services.event_filters import (
    event_on_date_mongo_filter,
    event_search_mongo_filter,
    is_placeholder_event_doc,
    merge_mongo_filters,
)
from app.services.roster_edits import active_names
from app.venue import suggested_arena_count

logger = get_logger(__name__)

# Conditional roster writes retry when another device changed the roster
# between the read and the write.
_ROSTER_RETRIES = 5


class RosterConflictError(ConflictError):
    """The roster kept changing underneath a write (409)."""


def event_type_condition(event_type: EventType) -> dict:
    """Query condition for events of ``event_type``. Events stored before
    event types existed have no field and count as standard."""
    if event_type == "standard":
        return {"event_type": {"$in": ["standard", None]}}
    return {"event_type": event_type}


def owner_condition(owner: str) -> dict:
    """Query condition for the events that belong to the user ``owner`` (an id)."""
    return {"owner": owner}


def _scoped(owner: str | None) -> list[dict]:
    return [owner_condition(owner)] if owner else []


class EventRepository:
    def __init__(self, mongo_client: MongoClient):
        self.mongo_client = mongo_client

    async def _collection(self):
        return await self.mongo_client.get_collection(DB_NAME, "events")

    async def create_event(self, event_create: EventCreate, created_by: str) -> Event:
        collection = await self._collection()
        doc = new_event_document(
            event_name=event_create.event_name,
            players=event_create.players,
            created_by=created_by,
            start_timestamp=event_create.start_timestamp,
            swiss_matches_per_player=event_create.swiss_matches_per_player,
            swiss_rounds_per_match=event_create.swiss_rounds_per_match,
            suggested_arena_count=suggested_arena_count(len(event_create.players)),
            event_type=event_create.event_type,
            bracket_size=event_create.bracket_size,
            tiebreakers=event_create.tiebreakers,
            out_of_reach=event_create.out_of_reach,
            play_all_rounds=event_create.play_all_rounds,
            finals_rounds_per_match=event_create.finals_rounds_per_match,
            ruleset=event_create.ruleset,
            owner=created_by,
        )
        await collection.insert_one(doc)
        logger.info("Event created: %s (%s)", doc["event_id"], doc["event_type"])
        return Event(**doc)

    async def create_checkfront_event(
        self,
        event_create: EventCreate,
        *,
        booking_id: str,
        booking_code: str,
        session_key: str | None,
        item_skus: list[str] | None = None,
        qty: int = 1,
        suggested_count: int | None = None,
        suggested_ids: list[str] | None = None,
        owner: str,
        source: str = "checkfront",
        booking_system: str | None = None,
    ) -> tuple[Event, bool]:
        """The Event of a Booking, and whether this call stored it. False when
        another import of the same Booking got in first: the Event is that one's."""
        collection = await self._collection()
        players = event_create.players
        doc = new_event_document(
            event_name=event_create.event_name,
            players=players,
            created_by=source,
            start_timestamp=event_create.start_timestamp,
            swiss_matches_per_player=event_create.swiss_matches_per_player,
            swiss_rounds_per_match=event_create.swiss_rounds_per_match,
            suggested_arena_count=suggested_count or suggested_arena_count(max(qty, len(players))),
            suggested_arena_ids=suggested_ids or [],
            event_type="standard",
            ruleset=event_create.ruleset,
            owner=owner,
            source=source,
            booking_system=booking_system,
            checkfront={
                "checkfront_booking_id": booking_id,
                "checkfront_booking_code": booking_code,
                "checkfront_session_key": session_key,
                "checkfront_booking_ids": [booking_id],
                "checkfront_item_skus": item_skus or [],
                "checkfront_qty": qty,
            },
        )
        try:
            await collection.insert_one(doc)
        except DuplicateKeyError:
            # The same Booking arrived twice at once (webhook and pull): the
            # unique (owner, checkfront_booking_id) index let one in.
            existing = await self.get_event_by_checkfront_booking_id(booking_id, owner)
            if existing is None:
                raise
            logger.info("Checkfront booking %s already imported as %s", booking_id, existing.event_id)
            return existing, False
        logger.info("Checkfront event created: %s (booking %s)", doc["event_id"], booking_id)
        return Event(**doc), True

    async def get_event_by_checkfront_booking_id(self, booking_id: str, owner: str) -> Event | None:
        collection = await self._collection()
        query = {"checkfront_booking_id": booking_id, **owner_condition(owner)}
        doc = await collection.find_one(query, {"_id": 0})
        return Event(**doc) if doc else None

    async def get_event_by_checkfront_session_key(self, session_key: str, owner: str) -> Event | None:
        collection = await self._collection()
        cursor = collection.find(
            {"checkfront_session_key": session_key, "is_finished": False, **owner_condition(owner)},
            {"_id": 0},
        ).sort("timestamp", -1).limit(1)
        docs = await cursor.to_list(length=1)
        if not docs:
            return None
        return Event(**docs[0])

    async def get_active_checkfront_events(
        self,
        *,
        booking_date: date | None = None,
        search: str | None = None,
        owner: str | None = None,
    ) -> list[Event]:
        collection = await self._collection()
        filters: list[dict] = [
            {"source": {"$in": ["checkfront", "tripworks", "booking"]}, "is_finished": False},
            *_scoped(owner),
        ]
        if booking_date is not None:
            filters.append(event_on_date_mongo_filter(booking_date))
        search_filter = event_search_mongo_filter(search or "")
        if search_filter:
            filters.append(search_filter)
        query = merge_mongo_filters(*filters)
        cursor = collection.find(query, {"_id": 0}).sort("start_timestamp", 1)
        return [
            Event(**doc)
            async for doc in cursor
            if not is_placeholder_event_doc(doc)
        ]

    async def get_events_by_user(
        self,
        user_id: str,
        *,
        booking_date: date | None = None,
        search: str | None = None,
    ) -> list[Event]:
        collection = await self._collection()
        filters: list[dict] = [owner_condition(user_id)]
        if booking_date is not None:
            filters.append(event_on_date_mongo_filter(booking_date))
        search_filter = event_search_mongo_filter(search or "")
        if search_filter:
            filters.append(search_filter)
        query = merge_mongo_filters(*filters)
        cursor = collection.find(query, {"_id": 0}).sort("start_timestamp", 1)
        return [Event(**doc) async for doc in cursor]

    async def get_event_ids_by_owner(self, owner: str) -> list[str]:
        collection = await self._collection()
        cursor = collection.find(owner_condition(owner), {"_id": 0, "event_id": 1})
        return [doc["event_id"] async for doc in cursor]

    async def get_open_events(self, owner: str | None = None) -> list[Event]:
        collection = await self._collection()
        query = merge_mongo_filters({"is_finished": False}, *_scoped(owner))
        cursor = collection.find(query, {"_id": 0}).sort("timestamp", -1)
        return [Event(**doc) async for doc in cursor]

    async def get_event(self, event_id: str) -> Event | None:
        collection = await self._collection()
        doc = await collection.find_one({"event_id": event_id}, {"_id": 0})
        if not doc:
            logger.warning("Event not found: %s", event_id)
            return None
        return Event(**doc)

    async def lock_event(self, event_id: str, user_id: str) -> Event | None:
        collection = await self._collection()
        doc = await collection.find_one_and_update(
            {"event_id": event_id, "is_locked": False},
            {"$set": {"is_locked": True, "locked_by": user_id, "locked_at": datetime.now(UTC)}},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
        if doc:
            logger.info("Event locked: %s", event_id)
        return Event(**doc) if doc else None

    async def finish_event(self, event_id: str) -> Event | None:
        collection = await self._collection()
        doc = await collection.find_one_and_update(
            {"event_id": event_id, "is_finished": False},
            {"$set": {"is_finished": True, "finished_at": datetime.now(UTC), "arena_ids": []}},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
        if doc:
            logger.info("Event finished: %s", event_id)
        return Event(**doc) if doc else None

    async def get_events(self, limit: int = 50, sort_field: str = "timestamp") -> list[Event]:
        collection = await self._collection()
        cursor = collection.find({}, {"_id": 0}).sort(sort_field, -1).limit(limit)
        return [Event(**doc) async for doc in cursor]

    async def start_delete(self, event_id: str) -> bool:
        """Finish the Event before its delete, so nothing more is scored in it.
        False if it is unknown."""
        collection = await self._collection()
        result = await collection.update_one(
            {"event_id": event_id},
            {"$set": {"is_finished": True, "finished_at": datetime.now(UTC), "arena_ids": []}},
        )
        return result.matched_count == 1

    async def delete_event(self, event_id: str) -> bool:
        collection = await self._collection()
        result = await collection.delete_one({"event_id": event_id})
        if result.deleted_count == 1:
            logger.info("Event deleted: %s", event_id)
            return True
        logger.warning("Delete matched no documents for event_id: %s", event_id)
        return False

    async def update_event_fields(self, event_id: str, fields: dict) -> Event | None:
        collection = await self._collection()
        doc = await collection.find_one_and_update(
            {"event_id": event_id},
            {"$set": fields},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
        return Event(**doc) if doc else None

    async def update_event_fields_where(self, event_id: str, condition: dict, fields: dict) -> Event | None:
        """``update_event_fields`` that only applies while ``condition`` (on top
        of the event id) holds; None if the event is missing or it no longer does."""
        collection = await self._collection()
        doc = await collection.find_one_and_update(
            {"event_id": event_id, **condition},
            {"$set": fields},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
        return Event(**doc) if doc else None

    async def move_to_arenas(self, event_id: str, current: list[str], wanted: list[str]) -> Event | None:
        """Put an open event on ``wanted``. None if it is finished or no longer on
        ``current``; ``DuplicateKeyError`` if another open event has one of them."""
        # An event stored before arenas existed has no field and is on none
        on = {"arena_ids": current} if current else {"arena_ids": {"$in": [[], None]}}
        return await self.update_event_fields_where(event_id, {**on, "is_finished": False}, {"arena_ids": wanted})

    async def set_event_type(
        self, event_id: str, current: EventType, new: EventType, pairing_style: PairingStyle
    ) -> Event | None:
        """Switch an open event from ``current`` to ``new`` in one conditional
        write that only applies while no group stage or bracket has been
        generated. None if any of that no longer holds; the caller has
        already checked the event has no matches."""
        return await self.update_event_fields_where(
            event_id,
            {
                **event_type_condition(current),
                "is_finished": False,
                "swiss_generated_at": None,
                "bracket_generated_at": None,
            },
            {"event_type": new, "pairing_style": pairing_style},
        )

    async def lock_players(self, event_id: str) -> None:
        """Note the first Pool Play Throw of a Swiss Tournament, which locks its
        Players (``Event.players_locked``). Changes nothing for other Events."""
        collection = await self._collection()
        await collection.update_one(
            {
                "event_id": event_id,
                "event_type": "tournament",
                "pairing_style": {"$in": ["swiss", None]},
                "players_locked_at": None,
            },
            {"$set": {"players_locked_at": datetime.now(UTC)}},
        )

    async def unlock_players(self, event_id: str) -> None:
        """Take back ``lock_players`` while Pool Play's scores are not generated."""
        collection = await self._collection()
        await collection.update_one(
            {"event_id": event_id, "standings_generated_at": None}, {"$set": {"players_locked_at": None}},
        )

    async def update_roster(
        self,
        event_id: str,
        change: Callable[[list[RosterPlayer], list[str]], None],
        check: Callable[[Event, list[RosterPlayer]], None] | None = None,
    ) -> Event | None:
        """Apply ``change`` to the roster and late ids in one conditional write.
        The write only applies while ``roster_version`` is what was read, so a
        change from another device makes it retry instead of being lost.
        ``check`` gets the event as read and the changed roster, and raises to
        refuse; the write also only applies while the Players' lock is as read.
        ``players`` and ``suggested_arena_count`` are written in step. Returns
        None if the event is missing."""
        collection = await self._collection()
        for _ in range(_ROSTER_RETRIES):
            event = await self.get_event(event_id)
            if not event:
                return None
            roster = [p.model_copy(deep=True) for p in event.roster]
            late = list(event.late_players)
            change(roster, late)
            if check:
                check(event, roster)
            names = active_names(roster)
            doc = await collection.find_one_and_update(
                {
                    "event_id": event_id,
                    "roster_version": event.roster_version,
                    "players_locked_at": event.players_locked_at,
                    "standings_generated_at": event.standings_generated_at,
                },
                {"$set": {
                    "roster": [p.model_dump() for p in roster],
                    "roster_version": (event.roster_version or 0) + 1,
                    "players": names,
                    "late_players": late,
                    "suggested_arena_count": suggested_arena_count(len(names)),
                }},
                projection={"_id": 0},
                return_document=ReturnDocument.AFTER,
            )
            if doc:
                return Event(**doc)
        raise RosterConflictError("Roster changed too often; try again")

    async def unlock_event(self, event_id: str, user_id: str) -> Event | None:
        collection = await self._collection()
        doc = await collection.find_one_and_update(
            {"event_id": event_id, "is_locked": True, "locked_by": user_id},
            {"$set": {"is_locked": False, "locked_by": None, "locked_at": None}},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
        if doc:
            logger.info("Event unlocked: %s", event_id)
        return Event(**doc) if doc else None

    async def remove_player_from_standings(self, event_id: str, player_id: str) -> Event | None:
        """Drop ``player_id`` from stored ``swiss_standings`` in place when present."""
        collection = await self._collection()
        doc = await collection.find_one_and_update(
            {"event_id": event_id, "swiss_standings": {"$ne": None}},
            {"$pull": {"swiss_standings": {"player": player_id}}},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
        return Event(**doc) if doc else await self.get_event(event_id)
