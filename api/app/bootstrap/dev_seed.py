"""Mock events for development (ENV=development, or unset).

On every API start the mock events are deleted and made again for the initial
admin user, with fresh random Player names. On IATF: two everyday Round Robin
Events (3 and 10 Players) and two Swiss Tournaments (5 Players, 2 Swiss Rounds
of 2-round Matches; 25 Players, 5 Swiss Rounds of 3-round Matches), each
sending its top 8 to the Bracket. On Urban: a Round Robin Event of 4 Players
and a Swiss Tournament of 7 (a Ghost Match each Swiss Round, top 4 to the
Bracket). Pool Play Matches (the first Swiss Round for Swiss) are generated.
"""
import random

from app.db.mongo import DB_NAME, MongoClient
from app.db.redis import RedisClient
from app.logger import get_logger
from app.models.event import EventCreate
from app.repositories.event_repository import EventRepository
from app.repositories.user_repository import UserRepository
from app.services import cascade
from app.services.event_stages import generate_swiss_matches
from app.settings import get_settings

logger = get_logger(__name__)

# Marks the events this module made, so a restart replaces only those
SEED_FIELD = "dev_seed"

_FIRST = [
    "Alex", "Blake", "Casey", "Dana", "Eli", "Frankie", "Gray", "Harper", "Indy", "Jordan", "Kai", "Logan",
    "Morgan", "Noel", "Oakley", "Parker", "Quinn", "Reese", "Sage", "Taylor", "Uma", "Vic", "Wren", "Xan",
    "Yael", "Zion", "Avery", "Bailey", "Cam", "Drew", "Emery", "Finley", "Hayden", "Jamie", "Kendall", "Riley",
]
_LAST = [
    "Axeworth", "Bullseye", "Cleaver", "Dropwell", "Edgecomb", "Flint", "Grindle", "Hatchet", "Ironside",
    "Jinks", "Kindling", "Lumber", "Maple", "Notch", "Oakes", "Pine", "Quill", "Riven", "Splitter", "Timber",
    "Underwood", "Vane", "Woodrow", "Yardley",
]

MOCK_EVENTS = [
    {"event_name": "Mock Birthday Party", "players": 3, "event_type": "standard"},
    {"event_name": "Mock Office Outing", "players": 10, "event_type": "standard"},
    {"event_name": "Mock Mini Tournament", "players": 5, "event_type": "tournament",
     "swiss_matches_per_player": 2, "swiss_rounds_per_match": 2, "bracket_size": 8},
    {"event_name": "Mock League Night", "players": 25, "event_type": "tournament",
     "swiss_matches_per_player": 5, "swiss_rounds_per_match": 3, "bracket_size": 8},
    {"event_name": "Mock Urban Party", "players": 4, "event_type": "standard", "ruleset": "urban"},
    {"event_name": "Mock Urban Cup", "players": 7, "event_type": "tournament", "ruleset": "urban",
     "swiss_matches_per_player": 3, "swiss_rounds_per_match": 2, "bracket_size": 4},
]


def random_names(count: int, rng: random.Random) -> list[str]:
    """``count`` different "First Last" names."""
    pool = [f"{first} {last}" for first in _FIRST for last in _LAST]
    return rng.sample(pool, count)


async def seed_dev_events(
    mongo_client: MongoClient, redis_client: RedisClient, rng: random.Random | None = None,
) -> int:
    """Replace the mock events; how many were made (0 outside development)."""
    settings = get_settings()
    if settings.is_production:
        return 0
    admin = await UserRepository(mongo_client).get_user_doc_by_name(settings.initial_admin_username)
    if not admin:
        logger.warning("Development mock events skipped: no %s user (set INITIAL_ADMIN_PASSWORD)",
                       settings.initial_admin_username)
        return 0
    owner = admin["user_id"]
    rng = rng or random.Random()

    events = await mongo_client.get_collection(DB_NAME, "events")
    old = [doc["event_id"] async for doc in events.find({SEED_FIELD: True, "owner": owner}, {"_id": 0, "event_id": 1})]
    for event_id in old:
        await cascade.delete_event(mongo_client, event_id)

    repo = EventRepository(mongo_client)
    for spec in MOCK_EVENTS:
        body = EventCreate(**{**spec, "players": random_names(spec["players"], rng)})
        event = await repo.create_event(body, owner)
        await repo.update_event_fields(event.event_id, {SEED_FIELD: True})
        await generate_swiss_matches(mongo_client, event.event_id, redis_client=redis_client)
    logger.info("Development: replaced %d mock event(s) with %d new ones", len(old), len(MOCK_EVENTS))
    return len(MOCK_EVENTS)
