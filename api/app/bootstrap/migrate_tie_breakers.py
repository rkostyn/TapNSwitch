"""Matches scored before ADR 0001 stored each Tie Breaker attempt as an extra
one-Throw Round, sequenced after the Match's last Round. On startup, move
those Rounds onto their Match as Tie Breaker attempts (each with its phase)
and delete the Rounds and their Throws.

Idempotent: once moved, no Round is left past a Match's last. A Match that
already has Tie Breaker attempts is left alone, and so is one with a Round
past its last that isn't an attempt (a Player threw more than once in it, or
someone outside the Match did), which is logged. An attempt opened but never
thrown is dropped. Stored winners are kept: they were decided the same way.
"""
from collections import defaultdict

from app.db.mongo import DB_NAME, MongoClient
from app.logger import get_logger
from app.models.ruleset import ruleset_or_default
from app.models.tie_breaker import TieBreakerAttempt, TieBreakerThrow
from app.services.tie_breaker import next_phase

logger = get_logger(__name__)


async def migrate_tie_breaker_rounds(mongo_client: MongoClient) -> None:
    matches = await mongo_client.get_collection(DB_NAME, "matches")
    rounds = await mongo_client.get_collection(DB_NAME, "rounds")
    throws = await mongo_client.get_collection(DB_NAME, "throws")

    last_round: dict[str, int] = {}
    async for doc in matches.find({}, {"_id": 0, "match_id": 1, "rounds_per_match": 1}):
        last_round[doc["match_id"]] = doc.get("rounds_per_match", 2)

    extra: dict[str, list[dict]] = defaultdict(list)
    async for doc in rounds.find({}, {"_id": 0, "round_id": 1, "match_id": 1, "sequence": 1}):
        if doc["match_id"] in last_round and doc["sequence"] > last_round[doc["match_id"]]:
            extra[doc["match_id"]].append(doc)

    moved = skipped = 0
    for match_id, match_rounds in extra.items():
        match = await matches.find_one({"match_id": match_id}, {"_id": 0})
        if match.get("tie_breaker"):
            skipped += 1
            continue
        players = (match.get("player_1_id"), match.get("player_2_id"))
        round_ids = [r["round_id"] for r in match_rounds]
        by_round: dict[str, list[dict]] = defaultdict(list)
        async for t in throws.find({"round_id": {"$in": round_ids}}, {"_id": 0}):
            by_round[t["round_id"]].append(t)

        attempts: list[TieBreakerAttempt] = []
        valid = True
        for round_ in sorted(match_rounds, key=lambda r: r["sequence"]):
            round_throws = sorted(by_round[round_["round_id"]], key=lambda t: t["timestamp"])
            throwers = [t["player_id"] for t in round_throws]
            if len(set(throwers)) != len(throwers) or not set(throwers) <= set(players):
                valid = False
                break
            if not round_throws:
                continue
            phase = next_phase(attempts, players[0], players[1], ruleset_or_default(match.get("ruleset")))
            attempts.append(TieBreakerAttempt(phase=phase, throws=[
                TieBreakerThrow(
                    throw_id=t["throw_id"], timestamp=t["timestamp"], player_id=t["player_id"], points=t["points"],
                    clutch_called=bool(t.get("clutch_called")), is_drop=bool(t.get("is_drop")),
                )
                for t in round_throws
            ]))
        if not valid:
            skipped += 1
            logger.warning("Match %s has a Round past its last that is not a Tie Breaker attempt; left as it is", match_id)
            continue

        await matches.update_one({"match_id": match_id}, {"$set": {"tie_breaker": [a.model_dump() for a in attempts]}})
        await throws.delete_many({"round_id": {"$in": round_ids}})
        await rounds.delete_many({"round_id": {"$in": round_ids}})
        moved += 1

    if moved:
        logger.info("Moved the Tie Breaker of %d match(es) off their Rounds", moved)
    if skipped:
        logger.warning("Left %d match(es) with Rounds past their last as they are", skipped)
