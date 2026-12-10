import json
import os

from app.db.mongo import DB_NAME
from app.logger import get_logger

logger = get_logger(__name__)

INDEXES_PATH = os.path.join(os.path.dirname(__file__), "indexes.json")


def load_indexes() -> list[dict]:
    with open(INDEXES_PATH) as f:
        return json.load(f)


async def ensure_indexes(client) -> None:
    """Create every index in ``indexes.json`` (idempotent)."""
    for index in load_indexes():
        logger.info("Creating index on %s.%s", DB_NAME, index["collection"])
        await client.create_index(
            db_name=DB_NAME,
            collection_name=index["collection"],
            keys=index["keys"],
            unique=index.get("unique", False),
            expire_after_seconds=index.get("expireAfterSeconds"),
            partial_filter=index.get("partialFilterExpression"),
        )
