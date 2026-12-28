"""Pull today's Bookings from the booking system a Venue named."""
from dataclasses import dataclass, field
from datetime import date, datetime

from app.integrations.booking_feed import BookingFeedClient, BookingFeedError, row_to_booking
from app.logger import get_logger
from app.models.event import Event
from app.repositories.event_repository import EventRepository
from app.services.booking_accounts import as_checkfront
from app.services.checkfront_events import sync_checkfront_booking
from app.services.checkfront_pull import CheckfrontPullResult, pull_checkfront_bookings
from app.services.tripworks_pull import TripworksPullResult, pull_tripworks_bookings, venue_today
from app.settings import get_settings

logger = get_logger(__name__)


def on_venue_day(booking, day: date) -> bool:
    """True when the Booking starts on ``day`` in the Venue's timezone.

    A row with no start time is not today's Booking. Importing it would date
    the Event to now and put it on the Floor.
    """
    start = getattr(booking, "start_date", None)
    if not isinstance(start, datetime):
        return False
    zone = get_settings().venue_tz
    if start.tzinfo is None:
        start = start.replace(tzinfo=zone)
    else:
        start = start.astimezone(zone)
    return start.date() == day


@dataclass
class GenericPullResult:
    synced: int = 0
    skipped: int = 0
    failed: int = 0
    events: list[Event] = field(default_factory=list)


async def pull_generic_bookings(repo: EventRepository, *, account) -> GenericPullResult:
    client = BookingFeedClient.from_account(account)
    if client is None:
        raise BookingFeedError("Booking API credentials are not configured")
    try:
        rows = await client.list_bookings()
    except BookingFeedError:
        logger.exception("Failed to list bookings for %s", account.system_name)
        raise

    result = GenericPullResult()
    label = account.system_name or "Booking"
    day = date.fromisoformat(venue_today())
    for row in rows:
        booking = row_to_booking(row, account.player_field_keys)
        if booking is None or not on_venue_day(booking, day):
            result.skipped += 1
            continue
        try:
            event = await sync_checkfront_booking(
                repo,
                booking,
                account.owner,
                source="booking",
                booking_system=label,
            )
        except Exception:
            logger.exception("Failed to sync %s booking %s", label, booking.code)
            result.failed += 1
            continue
        if event is None:
            result.skipped += 1
            continue
        result.synced += 1
        result.events.append(event)
    logger.info(
        "%s pull complete: synced=%d skipped=%d failed=%d",
        label,
        result.synced,
        result.skipped,
        result.failed,
    )
    return result


async def pull_account_bookings(repo: EventRepository, account) -> CheckfrontPullResult | TripworksPullResult | GenericPullResult:
    """Checkfront and TripWorks use their own APIs. Every other name uses the saved URL."""
    if account.system == "checkfront":
        return await pull_checkfront_bookings(repo, account=as_checkfront(account))
    if account.system == "tripworks":
        return await pull_tripworks_bookings(repo, account=account)
    return await pull_generic_bookings(repo, account=account)
