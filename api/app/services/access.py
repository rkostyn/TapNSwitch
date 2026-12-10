"""Events belong to one venue account; only it may see or change them, their
matches, rounds and throws. Anything another account asks for answers 404,
exactly as if it did not exist. The public views (lane TVs, tournament
boards) have their own routes."""
from app.db.mongo import MongoClient
from app.models.event import Event
from app.models.match import Match
from app.models.round import Round
from app.models.throw import Throw, ThrowGet
from app.repositories.event_repository import EventRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.round_repository import RoundRepository
from app.repositories.throw_repository import ThrowRepository
from app.services.errors import NotFoundError


async def owned_event(mongo_client: MongoClient, event_id: str, user: str) -> Event:
    event = await EventRepository(mongo_client).get_event(event_id)
    if not event or event.owner != user:
        raise NotFoundError("Event not found")
    return event


async def owned_match(mongo_client: MongoClient, match_id: str, user: str) -> Match:
    """A match of one of ``user``'s events, or one ``user`` created outside any event."""
    match = await MatchRepository(mongo_client).get_match(match_id)
    if not match:
        raise NotFoundError("Match not found")
    if match.event_id:
        event = await EventRepository(mongo_client).get_event(match.event_id)
        allowed = bool(event) and event.owner == user
    else:
        allowed = match.owner == user
    if not allowed:
        raise NotFoundError("Match not found")
    return match


async def owned_round(mongo_client: MongoClient, round_id: str, user: str) -> Round:
    return (await owned_round_and_match(mongo_client, round_id, user))[0]


async def owned_round_and_match(mongo_client: MongoClient, round_id: str, user: str) -> tuple[Round, Match]:
    """``owned_round``, with the Match it belongs to."""
    round_ = await RoundRepository(mongo_client).get_round(round_id)
    if not round_:
        raise NotFoundError("Round not found")
    try:
        return round_, await owned_match(mongo_client, round_.match_id, user)
    except NotFoundError:
        raise NotFoundError("Round not found") from None


async def owned_throw(mongo_client: MongoClient, throw_id: str, user: str) -> Throw:
    return (await owned_throw_and_match(mongo_client, throw_id, user))[0]


async def owned_throw_and_match(mongo_client: MongoClient, throw_id: str, user: str) -> tuple[Throw, Match]:
    """``owned_throw``, with the Match it belongs to."""
    throw = await ThrowRepository(mongo_client).get_throw_by_id(ThrowGet(throw_id=throw_id))
    if not throw:
        raise NotFoundError("Throw not found")
    try:
        return throw, await owned_match(mongo_client, throw.match_id, user)
    except NotFoundError:
        raise NotFoundError("Throw not found") from None
