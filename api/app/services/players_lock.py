"""Keeping the lock on a Swiss Tournament's Players (``Event.players_locked``)
in step with its Pool Play Throws."""
from app.db.mongo import MongoClient
from app.models.match import Match
from app.repositories.event_repository import EventRepository
from app.repositories.throw_repository import ThrowRepository


async def lock_for_throw(mongo_client: MongoClient, match: Match) -> None:
    """Call before a Throw of ``match`` is stored, so a Player can't be added in between."""
    if match.event_id and match.match_type == "swiss":
        await EventRepository(mongo_client).lock_players(match.event_id)


async def unlock_if_unthrown(mongo_client: MongoClient, match: Match) -> None:
    """Call after a Throw of ``match`` was deleted, or not kept: with no Throw
    left in the Event, the first one was a mistake and locks nobody. A Throw
    stored meanwhile locks the Players again."""
    if not match.event_id or match.match_type != "swiss":
        return
    events, throws = EventRepository(mongo_client), ThrowRepository(mongo_client)
    if await throws.event_has_throws(match.event_id):
        return
    await events.unlock_players(match.event_id)
    if await throws.event_has_throws(match.event_id):
        await events.lock_players(match.event_id)
