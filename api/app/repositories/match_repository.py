from datetime import UTC, datetime

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.db.mongo import DB_NAME, MongoClient
from app.logger import get_logger
from app.models.event import Event
from app.models.match import Match, MatchCreate
from app.models.throw import ThrowEdit
from app.models.tie_breaker import TieBreakerPhase, TieBreakerThrow
from app.repositories.documents import new_match_document

logger = get_logger(__name__)


def score_writer_condition(holder: str) -> dict:
    """Query condition for a Match whose scores ``holder`` may change, checked
    by the write itself. The same rule as ``match_guards.require_score_writer``."""
    return {
        "is_being_removed": {"$ne": True},
        "$or": [
            {"is_locked": True, "locked_by": holder},
            {"is_locked": {"$ne": True}, "is_finished": {"$ne": True}},
        ],
    }


class MatchRepository:
    def __init__(self, mongo_client: MongoClient):
        self.mongo_client = mongo_client

    async def _collection(self):
        return await self.mongo_client.get_collection(DB_NAME, "matches")

    async def create_match(self, match_create: MatchCreate, *, event: Event | None, owner: str | None = None) -> Match:
        """A single Match. One in an ``event`` is scored on the Event's Ruleset,
        whatever the Client sent; one outside any Event is stored with its ``owner``."""
        collection = await self._collection()
        doc = new_match_document(
            event_id=match_create.event_id,
            player_1_id=match_create.player_1_id,
            player_2_id=match_create.player_2_id,
            sequence=match_create.sequence,
            match_type=match_create.match_type,
            rounds_per_match=match_create.rounds_per_match,
            ruleset=event.ruleset if event else match_create.ruleset,
        )
        if not match_create.event_id and owner:
            doc["owner"] = owner
        await collection.insert_one(doc)
        logger.info("Match created: %s (event=%s seq=%d)", doc["match_id"], match_create.event_id, match_create.sequence)
        return Match(**doc)

    async def get_match(self, match_id: str) -> Match | None:
        collection = await self._collection()
        doc = await collection.find_one({"match_id": match_id}, {"_id": 0})
        if not doc:
            logger.warning("Match not found: %s", match_id)
            return None
        return Match(**doc)

    async def get_matches_by_event(self, event_id: str, match_type: str | None = None) -> list[Match]:
        collection = await self._collection()
        query: dict = {"event_id": event_id}
        if match_type:
            query["match_type"] = match_type
        cursor = collection.find(query, {"_id": 0}).sort("sequence", 1)
        return [Match(**doc) async for doc in cursor]

    async def get_match_ids_by_event(self, event_id: str) -> list[str]:
        collection = await self._collection()
        cursor = collection.find({"event_id": event_id}, {"_id": 0, "match_id": 1})
        return [doc["match_id"] async for doc in cursor]

    async def get_match_ids_outside_events(self, owner: str) -> list[str]:
        """The ids of the Matches ``owner`` has outside any Event."""
        collection = await self._collection()
        cursor = collection.find({"owner": owner, "event_id": None}, {"_id": 0, "match_id": 1})
        return [doc["match_id"] async for doc in cursor]

    async def insert_matches(self, docs: list[dict]) -> list[Match]:
        collection = await self._collection()
        await collection.insert_many(docs)
        logger.info("Inserted %d matches", len(docs))
        return [Match(**doc) for doc in docs]

    async def ensure_match(self, doc: dict) -> bool:
        """Store ``doc`` if no Match with its ``match_id`` exists yet. Leaves an
        existing Match untouched."""
        collection = await self._collection()
        payload = {k: v for k, v in doc.items() if k != "_id"}
        try:
            result = await collection.update_one(
                {"match_id": payload["match_id"]},
                {"$setOnInsert": payload},
                upsert=True,
            )
        except DuplicateKeyError:
            return False
        created = result.matched_count == 0
        if created:
            logger.info("Inserted match %s", payload["match_id"])
        return created

    async def lock_match(self, match_id: str, user_id: str) -> Match | None:
        collection = await self._collection()
        doc = await collection.find_one_and_update(
            {"match_id": match_id, "is_locked": False},
            {"$set": {"is_locked": True, "locked_by": user_id, "locked_at": datetime.now(UTC)}},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
        if doc:
            logger.info("Match locked: %s", match_id)
        return Match(**doc) if doc else None

    async def finish_match(self, match_id: str, winner_id: str | None = None) -> Match | None:
        """Finish the Match, with its winner in the same write when given.
        None if it is unknown or already finished."""
        collection = await self._collection()
        doc = await collection.find_one_and_update(
            {"match_id": match_id, "is_finished": False},
            {"$set": {
                "is_finished": True, "finished_at": datetime.now(UTC),
                **({"winner_id": winner_id} if winner_id else {}),
            }},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
        if doc:
            logger.info("Match finished: %s", match_id)
        return Match(**doc) if doc else None

    async def start_delete(self, match_id: str) -> bool:
        """Close the Match to scoring before its delete. False if it is unknown."""
        collection = await self._collection()
        result = await collection.update_one({"match_id": match_id}, {"$set": {"is_being_removed": True}})
        return result.matched_count == 1

    async def cancel_delete(self, match_id: str) -> None:
        """Reopen a Match whose removal was aborted after finding a Throw."""
        collection = await self._collection()
        await collection.update_one({"match_id": match_id}, {"$unset": {"is_being_removed": ""}})

    async def delete_match(self, match_id: str) -> bool:
        collection = await self._collection()
        result = await collection.delete_one({"match_id": match_id})
        if result.deleted_count == 1:
            logger.info("Match deleted: %s", match_id)
            return True
        logger.warning("Delete matched no documents for match_id: %s", match_id)
        return False

    async def delete_matches(self, match_ids: list[str]) -> int:
        if not match_ids:
            return 0
        collection = await self._collection()
        result = await collection.delete_many({"match_id": {"$in": list(match_ids)}})
        logger.info("Deleted %d matches by id", result.deleted_count)
        return result.deleted_count

    async def event_has_matches(self, event_id: str) -> bool:
        collection = await self._collection()
        return await collection.find_one({"event_id": event_id}, {"_id": 0, "match_id": 1}) is not None

    async def delete_matches_by_event(self, event_id: str, match_type: str | None = None) -> int:
        collection = await self._collection()
        query: dict = {"event_id": event_id}
        if match_type:
            query["match_type"] = match_type
        result = await collection.delete_many(query)
        logger.info("Deleted %d matches for event %s (type=%s)", result.deleted_count, event_id, match_type)
        return result.deleted_count

    async def force_lock_match(self, match_id: str, user_id: str) -> Match | None:
        collection = await self._collection()
        doc = await collection.find_one_and_update(
            {"match_id": match_id},
            {"$set": {"is_locked": True, "locked_by": user_id, "locked_at": datetime.now(UTC)}},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
        if doc:
            logger.info("Match lock taken over: %s by %s", match_id, user_id)
        return Match(**doc) if doc else None

    async def reopen_match(self, match_id: str, holder: str) -> Match | None:
        """Reopen a finished Match and give its Lock to ``holder``, unless
        another Client holds the Lock (then nothing changes and None)."""
        collection = await self._collection()
        doc = await collection.find_one_and_update(
            {
                "match_id": match_id,
                "is_finished": True,
                "$or": [{"is_locked": False}, {"locked_by": holder}],
            },
            {"$set": {
                "is_finished": False, "finished_at": None, "winner_id": None,
                "is_locked": True, "locked_by": holder, "locked_at": datetime.now(UTC),
            }},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
        if doc:
            logger.info("Match reopened: %s", match_id)
        return Match(**doc) if doc else None

    async def update_rounds_per_match(self, match_id: str, rounds_per_match: int) -> Match | None:
        collection = await self._collection()
        doc = await collection.find_one_and_update(
            {"match_id": match_id},
            {"$set": {"rounds_per_match": rounds_per_match}},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
        if doc:
            logger.info("Match %s rounds_per_match set to %d", match_id, rounds_per_match)
        return Match(**doc) if doc else None

    async def set_lane(self, match: Match, lane_id: str | None) -> bool:
        """Deal a waiting Match onto a Lane. False, with nothing written, when it
        was opened, finished or dealt elsewhere since ``match`` was read."""
        collection = await self._collection()
        result = await collection.update_one(
            {
                "match_id": match.match_id, "arena_id": match.arena_id,
                "is_locked": {"$ne": True}, "is_finished": {"$ne": True},
            },
            {"$set": {"arena_id": lane_id}},
        )
        return result.matched_count == 1

    async def set_winner(self, match_id: str, winner_id: str | None) -> Match | None:
        collection = await self._collection()
        doc = await collection.find_one_and_update(
            {"match_id": match_id},
            {"$set": {"winner_id": winner_id}},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
        return Match(**doc) if doc else None

    async def get_bracket_match(self, event_id: str, bracket_round: int, bracket_slot: int) -> Match | None:
        collection = await self._collection()
        doc = await collection.find_one(
            {"event_id": event_id, "match_type": "bracket", "bracket_round": bracket_round, "bracket_slot": bracket_slot},
            {"_id": 0},
        )
        return Match(**doc) if doc else None

    async def set_bracket_player(self, match_id: str, position: int, player_id: str) -> Match | None:
        field = "player_1_id" if position == 0 else "player_2_id"
        collection = await self._collection()
        doc = await collection.find_one_and_update(
            {"match_id": match_id},
            {"$set": {field: player_id}},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
        if doc:
            logger.info("Bracket match %s %s set to %s", match_id, field, player_id)
        return Match(**doc) if doc else None

    async def unlock_match(self, match_id: str, user_id: str) -> Match | None:
        collection = await self._collection()
        doc = await collection.find_one_and_update(
            {"match_id": match_id, "is_locked": True, "locked_by": user_id},
            {"$set": {"is_locked": False, "locked_by": None, "locked_at": None}},
            projection={"_id": 0},
            return_document=ReturnDocument.AFTER,
        )
        if doc:
            logger.info("Match unlocked: %s", match_id)
        return Match(**doc) if doc else None

    async def add_tie_breaker_throw(
        self, match_id: str, index: int, throw: TieBreakerThrow, *, phase: TieBreakerPhase, opens: bool,
        holder: str,
    ) -> bool:
        """Put ``throw`` into Tie Breaker attempt ``index`` (from 0), opening that
        attempt in ``phase`` when ``opens``. False, with nothing written, when the
        Match has moved on since it was read: ``holder`` may no longer change its
        scores, the attempt was already opened, a later one exists, or the
        Player has already thrown in it."""
        collection = await self._collection()
        doc = throw.model_dump()
        if opens:
            query: dict = {f"tie_breaker.{index}": {"$exists": False}}
            if index:
                query[f"tie_breaker.{index - 1}"] = {"$exists": True}
            update = {"$push": {"tie_breaker": {"phase": phase, "throws": [doc]}}}
        else:
            query = {
                f"tie_breaker.{index}": {"$exists": True},
                f"tie_breaker.{index + 1}": {"$exists": False},
                f"tie_breaker.{index}.throws.player_id": {"$ne": throw.player_id},
            }
            update = {"$push": {f"tie_breaker.{index}.throws": doc}}
        result = await collection.update_one({"match_id": match_id, **score_writer_condition(holder), **query}, update)
        if result.modified_count:
            logger.info("Tie Breaker throw %s in attempt %d of match %s", throw.throw_id, index + 1, match_id)
        return bool(result.modified_count)

    async def edit_tie_breaker_throw(
        self, match_id: str, index: int, position: int, throw_id: str, edit: ThrowEdit, *, holder: str,
    ) -> bool:
        """Replace the score of Throw ``throw_id``, stored at ``position`` in Tie
        Breaker attempt ``index`` (both from 0), keeping its id, Player and
        timestamp. False, with nothing written, when the Match has moved on since
        it was read: ``holder`` may no longer change its scores, a later attempt
        exists, or the Match is finished."""
        collection = await self._collection()
        stored = f"tie_breaker.{index}.throws.{position}"
        query = {
            "match_id": match_id,
            **score_writer_condition(holder),
            "is_finished": False,
            f"{stored}.throw_id": throw_id,
            f"tie_breaker.{index + 1}": {"$exists": False},
        }
        score = {
            "points": edit.points, "clutch_called": bool(edit.clutch_called), "is_drop": bool(edit.is_drop),
        }
        result = await collection.update_one(query, {"$set": {f"{stored}.{field}": v for field, v in score.items()}})
        if result.matched_count:
            logger.info("Tie Breaker throw %s of match %s edited", throw_id, match_id)
        return bool(result.matched_count)
