"""Deleting an event or match together with everything under it, or all of a User's.

Events own matches, matches own rounds and throws (throws also carry the
event id). Without this, children linger until the one-year TTL index removes
them. The parent is first closed to scoring (an Event is finished, a Match is
marked as being removed), so no new child can slip in, and goes last, so a
delete that fails part way can still find everything when it is run again.
"""
from app.db.mongo import MongoClient
from app.logger import get_logger
from app.repositories.deleted_booking_repository import DeletedBookingRepository
from app.repositories.event_repository import EventRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.round_repository import RoundRepository
from app.repositories.throw_repository import ThrowRepository

logger = get_logger(__name__)


async def _delete_match_children(mongo_client: MongoClient, match_ids: list[str]) -> None:
    await RoundRepository(mongo_client).delete_rounds_by_match_ids(match_ids)
    await ThrowRepository(mongo_client).delete_throws_by_match_ids(match_ids)


async def delete_match(mongo_client: MongoClient, match_id: str) -> bool:
    """Delete a match, its rounds and its throws. False if the match is unknown
    or another caller finished deleting it first."""
    match_repo = MatchRepository(mongo_client)
    if not await match_repo.start_delete(match_id):
        return False
    await _delete_match_children(mongo_client, [match_id])
    if not await match_repo.delete_match(match_id):
        return False
    logger.info("Cascade-deleted match %s", match_id)
    return True


async def delete_event(mongo_client: MongoClient, event_id: str, remember_bookings: bool = True) -> bool:
    """Delete an event with its matches, their rounds, and all its throws.
    False if the event is unknown. Its Bookings are remembered first, so a Sync
    or webhook at any point from here on doesn't create it again."""
    event_repo = EventRepository(mongo_client)
    event = await event_repo.get_event(event_id)
    if event and event.owner and remember_bookings:
        await DeletedBookingRepository(mongo_client).remember(event.owner, event.source, event.booking_ids())
    if not await event_repo.start_delete(event_id):
        return False
    match_repo = MatchRepository(mongo_client)
    match_ids = await match_repo.get_match_ids_by_event(event_id)
    await _delete_match_children(mongo_client, match_ids)
    await ThrowRepository(mongo_client).delete_throws_by_event(event_id)
    await match_repo.delete_matches_by_event(event_id)
    await event_repo.delete_event(event_id)
    logger.info("Cascade-deleted event %s (%d matches)", event_id, len(match_ids))
    return True


async def delete_owned_by(mongo_client: MongoClient, user_id: str) -> None:
    """Delete all of a User's Events, and their Matches outside any Event, with
    everything under them. Nothing is left to remember their Bookings for."""
    for event_id in await EventRepository(mongo_client).get_event_ids_by_owner(user_id):
        await delete_event(mongo_client, event_id, remember_bookings=False)
    for match_id in await MatchRepository(mongo_client).get_match_ids_outside_events(user_id):
        await delete_match(mongo_client, match_id)
    await DeletedBookingRepository(mongo_client).forget_all(user_id)
