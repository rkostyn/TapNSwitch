from app.integrations.checkfront.models import CheckfrontBooking
from app.logger import get_logger
from app.models.event import Event, EventCreate
from app.models.floor import Floor
from app.repositories.event_repository import EventRepository
from app.repositories.user_repository import UserRepository
from app.services.event_filters import is_placeholder_event_doc
from app.services.floors import get_floor
from app.services.roster_edits import merge_imported
from app.settings import get_settings
from app.venue import default_floor, suggested_arena_count

logger = get_logger(__name__)

CHECKFRONT_CREATED_BY = "checkfront"


def _configured_statuses() -> set[str]:
    return get_settings().accept_status_set


def _group_mode() -> str:
    return get_settings().checkfront_group_mode


def _lane_hints(booking: CheckfrontBooking, players: list[str], floor: Floor | None = None) -> dict:
    size = max(booking.qty, len(players))
    return {
        "checkfront_item_skus": booking.item_skus,
        "checkfront_qty": booking.qty,
        "suggested_arena_count": suggested_arena_count(size),
        "suggested_arena_ids": (floor or default_floor()).guess(*booking.item_skus, booking.event_name),
    }


async def _update_imported(
    repo: EventRepository, event: Event, booking: CheckfrontBooking, fields: dict, floor: Floor | None
) -> Event | None:
    """Merge the booking's names into the roster, then store ``fields`` and
    lane hints sized for the result."""
    merged = await repo.update_roster(
        event.event_id, lambda roster, _late: merge_imported(roster, booking.player_names)
    )
    if not merged:
        return None
    return await repo.update_event_fields(event.event_id, {**fields, **_lane_hints(booking, merged.players, floor)})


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
    owner: str | None = None,
    source: str = "checkfront",
    booking_system: str | None = None,
) -> Event | None:
    """Create or update the event for a booking on ``owner``'s floor (None: the
    legacy CHECKFRONT_OWNER, unscoped lookups)."""
    floor = await get_floor(repo.mongo_client, owner) if owner else None
    if is_placeholder_booking(booking):
        logger.info("Skipping Checkfront booking %s: placeholder item", booking.code)
        return None

    # Only Checkfront uses CHECKFRONT_ACCEPT_STATUSES. Other systems already
    # drop cancelled rows, and a list that leaves out PAID must not skip them.
    if source == "checkfront" and booking.status and booking.status not in _configured_statuses():
        logger.info("Skipping Checkfront booking %s: status %s", booking.code, booking.status)
        return None

    players = booking.player_names
    if not players:
        logger.info("Skipping Checkfront booking %s: no players", booking.code)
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
        return await repo.create_checkfront_event(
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
    return await repo.create_checkfront_event(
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
