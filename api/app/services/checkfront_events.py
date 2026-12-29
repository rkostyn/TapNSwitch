from datetime import UTC, datetime

from app.integrations.checkfront.models import CheckfrontBooking
from app.logger import get_logger
from app.models.event import Event, EventCreate
from app.models.floor import Floor
from app.repositories.deleted_booking_repository import DeletedBookingRepository
from app.repositories.event_repository import EventRepository
from app.repositories.throw_repository import ThrowRepository
from app.repositories.user_repository import UserRepository
from app.services import cascade
from app.services.event_filters import is_placeholder_event_doc
from app.services.floors import get_floor
from app.services.roster_edits import PlayersLockedError, merge_imported, require_players_open
from app.settings import CANCELLED_STATUSES, get_settings
from app.venue import suggested_arena_count

logger = get_logger(__name__)

CHECKFRONT_CREATED_BY = "checkfront"


def _configured_statuses() -> set[str]:
    return get_settings().accept_status_set


def _group_mode() -> str:
    return get_settings().checkfront_group_mode


def _lane_hints(booking: CheckfrontBooking, players: list[str], floor: Floor) -> dict:
    size = max(booking.qty, len(players))
    return {
        "checkfront_item_skus": booking.item_skus,
        "checkfront_qty": booking.qty,
        "suggested_arena_count": suggested_arena_count(size),
        "suggested_arena_ids": floor.guess(*booking.item_skus, booking.event_name),
    }


async def _update_imported(
    repo: EventRepository, event: Event, booking: CheckfrontBooking, fields: dict, floor: Floor
) -> Event | None:
    """Merge the booking's names into the roster, then store ``fields`` and
    lane hints sized for the result."""
    try:
        merged = await repo.update_roster(
            event.event_id, lambda roster, _late: merge_imported(roster, booking.player_names), require_players_open,
        )
    except PlayersLockedError:
        logger.info("Checkfront booking %s: players of event %s are locked, none added", booking.code, event.event_id)
        merged = await repo.get_event(event.event_id)
    if not merged:
        return None
    return await repo.update_event_fields(event.event_id, {**fields, **_lane_hints(booking, merged.players, floor)})


async def _imported_event(repo: EventRepository, booking: CheckfrontBooking, owner: str) -> Event | None:
    """The Event a Booking was imported into, if any."""
    event = await repo.get_event_by_checkfront_booking_id(booking.booking_id, owner)
    if event is None and booking.session_key and _group_mode() != "booking":
        event = await repo.get_event_by_checkfront_session_key(booking.session_key, owner)
        if event is not None and booking.booking_id not in event.checkfront_booking_ids:
            event = None
    return event


async def cancel_checkfront_booking(
    repo: EventRepository, booking: CheckfrontBooking, owner: str
) -> Event | None:
    """Flag the Event of a Booking cancelled in Checkfront, once every Booking
    merged into it (one session's) is cancelled. While no Throw is in it,
    it is also taken off its Arenas then. It stays open until Staff close it.
    A Booking that never became an Event: None."""
    event = await _imported_event(repo, booking, owner)
    if event is None:
        logger.info("Ignoring cancelled Checkfront booking %s: never imported", booking.code)
        return None
    if event.is_finished:
        return event
    fields: dict = {}
    cancelled = list(event.checkfront_cancelled_booking_ids)
    if booking.booking_id not in cancelled:
        cancelled.append(booking.booking_id)
        fields["checkfront_cancelled_booking_ids"] = cancelled
    merged = set(event.checkfront_booking_ids or [event.checkfront_booking_id])
    if not merged <= set(cancelled):
        logger.info("Checkfront booking %s cancelled; event %s keeps other bookings", booking.code, event.event_id)
        return await repo.update_event_fields(event.event_id, fields) if fields else event
    if event.booking_cancelled_at is None:
        fields["booking_cancelled_at"] = datetime.now(UTC)
    if event.arena_ids and not await ThrowRepository(repo.mongo_client).event_has_throws(event.event_id):
        fields["arena_ids"] = []
    if not fields:
        return event
    logger.info("Checkfront booking %s cancelled: flagging event %s", booking.code, event.event_id)
    return await repo.update_event_fields(event.event_id, fields)


async def _create_imported(
    repo: EventRepository, event_create: EventCreate, *, booking_id: str, owner: str, source: str, **fields
) -> Event | None:
    """Create the Event of a Booking. None if ``owner`` was removed or disabled
    while the Booking was being read: deleting a User may have looked for their
    Events before this one was stored, so it is taken out again here. The same
    goes for a Booking whose Event was deleted in the meantime. An Event that
    another import of the same Booking stored is left to that import."""
    event, created = await repo.create_checkfront_event(
        event_create, booking_id=booking_id, owner=owner, source=source, **fields
    )
    if not created:
        return event
    if await DeletedBookingRepository(repo.mongo_client).is_remembered(owner, source, booking_id):
        logger.info("Removing event %s: its Booking's Event was deleted during the import", event.event_id)
        await cascade.delete_event(repo.mongo_client, event.event_id)
        return None
    user = await UserRepository(repo.mongo_client).get_user_doc(owner)
    if user and not user.get("disabled"):
        return event
    logger.warning("Removing event %s: its User was removed or disabled during the import", event.event_id)
    await cascade.delete_event(repo.mongo_client, event.event_id, remember_bookings=False)
    return None


def is_placeholder_booking(booking: CheckfrontBooking) -> bool:
    return is_placeholder_event_doc(
        {
            "event_name": booking.event_name,
            "players": booking.player_names,
        }
    )


async def sync_checkfront_booking(
    repo: EventRepository,
    booking: CheckfrontBooking,
    owner: str,
    source: str = "checkfront",
    booking_system: str | None = None,
) -> Event | None:
    """Create or update the event for a booking on ``owner``'s floor. None when
    the booking is ignored."""
    floor = await get_floor(repo.mongo_client, owner)
    if is_placeholder_booking(booking):
        logger.info("Skipping Checkfront booking %s: placeholder item", booking.code)
        return None

    if booking.status in CANCELLED_STATUSES:
        return await cancel_checkfront_booking(repo, booking, owner)

    # Only Checkfront uses CHECKFRONT_ACCEPT_STATUSES. Other systems already
    # drop cancelled rows, and a list that leaves out PAID must not skip them.
    if source == "checkfront" and booking.status and booking.status not in _configured_statuses():
        logger.info("Skipping Checkfront booking %s: status %s", booking.code, booking.status)
        return None

    players = booking.player_names
    if not players:
        logger.info("Skipping Checkfront booking %s: no players", booking.code)
        return None

    if await DeletedBookingRepository(repo.mongo_client).is_remembered(owner, source, booking.booking_id):
        logger.info("Skipping Checkfront booking %s: its event was deleted", booking.code)
        return None

    # No Staff pick for a Booking: a new Event starts on the owner's default Ruleset
    ruleset = await UserRepository(repo.mongo_client).default_ruleset(owner)
    group_mode = _group_mode()
    if group_mode == "booking":
        existing = await repo.get_event_by_checkfront_booking_id(booking.booking_id, owner)
        if existing:
            if existing.is_finished:
                return existing
            fields: dict = {
                "event_name": booking.event_name,
                "checkfront_booking_code": booking.code,
            }
            if booking.start_date:
                fields["start_timestamp"] = booking.start_date
            return await _update_imported(repo, existing, booking, fields, floor)

        event_create = EventCreate(
            event_name=booking.event_name,
            players=players,
            start_timestamp=booking.start_date,
            ruleset=ruleset,
        )
        hints = _lane_hints(booking, players, floor)
        return await _create_imported(
            repo,
            event_create,
            booking_id=booking.booking_id,
            booking_code=booking.code,
            session_key=booking.session_key,
            item_skus=hints["checkfront_item_skus"],
            qty=hints["checkfront_qty"],
            suggested_count=hints["suggested_arena_count"],
            suggested_ids=hints["suggested_arena_ids"],
            owner=owner,
            source=source,
            booking_system=booking_system,
        )

    session_key = booking.session_key
    if session_key:
        existing = await repo.get_event_by_checkfront_session_key(session_key, owner)
        if existing:
            if existing.is_finished:
                return existing
            booking_ids = list(existing.checkfront_booking_ids or [])
            if booking.booking_id not in booking_ids:
                booking_ids.append(booking.booking_id)
            return await _update_imported(repo, existing, booking, {
                "event_name": booking.event_name,
                "checkfront_booking_ids": booking_ids,
                "checkfront_booking_code": booking.code,
            }, floor)

    existing = await repo.get_event_by_checkfront_booking_id(booking.booking_id, owner)
    if existing:
        if existing.is_finished:
            return existing
        return await _update_imported(repo, existing, booking, {
            "event_name": booking.event_name,
            "checkfront_booking_code": booking.code,
        }, floor)

    event_create = EventCreate(
        event_name=booking.event_name,
        players=players,
        start_timestamp=booking.start_date,
        ruleset=ruleset,
    )
    hints = _lane_hints(booking, players, floor)
    return await _create_imported(
        repo,
        event_create,
        booking_id=booking.booking_id,
        booking_code=booking.code,
        session_key=session_key,
        item_skus=hints["checkfront_item_skus"],
        qty=hints["checkfront_qty"],
        suggested_count=hints["suggested_arena_count"],
        suggested_ids=hints["suggested_arena_ids"],
        owner=owner,
        source=source,
        booking_system=booking_system,
    )
