import json
import os

from pymongo.errors import OperationFailure

from app.db.mongo import DB_NAME
from app.logger import get_logger

logger = get_logger(__name__)

INDEXES_PATH = os.path.join(os.path.dirname(__file__), "indexes.json")


def load_indexes() -> list[dict]:
    with open(INDEXES_PATH) as f:
        return json.load(f)


async def ensure_indexes(client) -> None:
    """Create every index in ``indexes.json`` (idempotent).

    An index that can't be built (a unique index over data that already holds
    duplicates) is logged and skipped, so the app still starts."""
    for index in load_indexes():
        logger.info("Creating index on %s.%s", DB_NAME, index["collection"])
        try:
            await client.create_index(
                db_name=DB_NAME,
                collection_name=index["collection"],
                keys=index["keys"],
                unique=index.get("unique", False),
                expire_after_seconds=index.get("expireAfterSeconds"),
                partial_filter=index.get("partialFilterExpression"),
            )
        except OperationFailure:
            name = "_".join(f"{key}_{order}" for key, order in index["keys"].items())
            logger.exception("Could not create index %s on %s.%s; skipped", name, DB_NAME, index["collection"])
