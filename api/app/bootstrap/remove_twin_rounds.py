"""Before Rounds had a unique (match_id, sequence) index, a retried Round
create could store one Round twice. On startup, before the indexes are
built, keep one Round of each such twin set and delete the rest, so the
index can be built.

Kept: the twin with Throws, or with none, the earliest created. Twins of
which more than one has Throws are left alone and logged: which Throws are
right is for a person to decide. Idempotent: once cleared, no twins are left.
"""
from collections import defaultdict

from app.db.mongo import DB_NAME, MongoClient
from app.logger import get_logger

logger = get_logger(__name__)


async def remove_twin_rounds(mongo_client: MongoClient) -> None:
    rounds = await mongo_client.get_collection(DB_NAME, "rounds")
    throws = await mongo_client.get_collection(DB_NAME, "throws")

    by_place: dict[tuple[str, int], list[dict]] = defaultdict(list)
    async for doc in rounds.find({}, {"_id": 0, "round_id": 1, "match_id": 1, "sequence": 1, "timestamp": 1}):
        by_place[(doc["match_id"], doc["sequence"])].append(doc)

    removed = 0
    for (match_id, sequence), twins in by_place.items():
        if len(twins) < 2:
            continue
        ids = [r["round_id"] for r in twins]
        thrown = {t["round_id"] async for t in throws.find({"round_id": {"$in": ids}}, {"_id": 0, "round_id": 1})}
        if len(thrown) > 1:
            logger.warning(
                "Match %s has %d Rounds numbered %d, %d of them with Throws; left as they are",
                match_id, len(twins), sequence, len(thrown),
            )
            continue
        # A twin stored without a time goes after those with one
        twins.sort(key=lambda r: (r["round_id"] not in thrown, r.get("timestamp") is None, r.get("timestamp"), r["round_id"]))
        extra = [r["round_id"] for r in twins[1:]]
        await rounds.delete_many({"round_id": {"$in": extra}})
        removed += len(extra)
    if removed:
        logger.info("Removed %d twin Rounds", removed)
