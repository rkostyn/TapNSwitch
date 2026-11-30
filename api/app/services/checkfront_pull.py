from dataclasses import dataclass, field

from app.integrations.checkfront.client import CheckfrontApiClient, CheckfrontApiError
from app.integrations.checkfront.parser import parse_checkfront_payload
from app.logger import get_logger
from app.models.event import Event
from app.repositories.event_repository import EventRepository
from app.services.checkfront_events import sync_checkfront_booking
from app.settings import get_settings

logger = get_logger(__name__)


@dataclass
class CheckfrontPullResult:
    synced: int = 0
    skipped: int = 0
    failed: int = 0
    events: list[Event] = field(default_factory=list)


async def pull_checkfront_bookings(
    repo: EventRepository,
    *,
    client: CheckfrontApiClient | None = None,
    start_date: str = "today",
    account=None,
) -> CheckfrontPullResult:
    """Import ``account``'s bookings onto its owner's floor. Without an account
    (tests, legacy) the environment credentials and field keys are used."""
    api = client or (CheckfrontApiClient.from_account(account) if account else CheckfrontApiClient.from_env())
    if api is None:
        raise CheckfrontApiError("Checkfront API credentials are not configured")

    result = CheckfrontPullResult()
    settings = get_settings()
    owner = account.owner if account else None
    player_field_keys = (account.player_field_keys if account else None) or settings.player_field_key_list
    fetch_detail = settings.checkfront_pull_fetch_detail

    try:
        index_entries = await api.list_bookings(start_date=start_date)
    except CheckfrontApiError:
        logger.exception("Failed to list Checkfront bookings for %s", start_date)
        raise

    for entry in index_entries:
        booking_id = str(entry.get("booking_id") or "").strip()
        if not booking_id:
            result.failed += 1
            continue
        booking_code = str(entry.get("code") or "").strip() or None

        index_payload = {"booking/index": {booking_id: entry}}
        index_booking = parse_checkfront_payload(index_payload, player_field_keys=player_field_keys)
        payload = index_payload
        if fetch_detail:
            try:
                payload = await api.get_booking(booking_id, code=booking_code)
            except CheckfrontApiError:
                logger.warning("Falling back to index data for Checkfront booking %s", booking_id)
                payload = index_payload

        booking = parse_checkfront_payload(payload, player_field_keys=player_field_keys)
        if booking is None:
            booking = index_booking
        elif index_booking:
            if not booking.customer_name and index_booking.customer_name:
                booking.customer_name = index_booking.customer_name
            if not booking.extra_player_names and index_booking.extra_player_names:
                booking.extra_player_names = index_booking.extra_player_names
            if booking.start_date is None and index_booking.start_date is not None:
                booking.start_date = index_booking.start_date
            if not booking.item_skus and index_booking.item_skus:
                booking.item_skus = index_booking.item_skus
        if booking is None:
            logger.info("Skipping Checkfront booking %s: could not parse", booking_id)
            result.skipped += 1
            continue

        try:
            event = await sync_checkfront_booking(repo, booking, owner)
        except Exception:
            logger.exception("Failed to sync Checkfront booking %s", booking.code)
            result.failed += 1
            continue

        if event is None:
            result.skipped += 1
            continue

        result.synced += 1
        result.events.append(event)

    logger.info(
        "Checkfront pull complete: synced=%d skipped=%d failed=%d",
        result.synced,
        result.skipped,
        result.failed,
    )
    return result
