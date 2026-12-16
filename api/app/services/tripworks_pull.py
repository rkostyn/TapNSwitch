from dataclasses import dataclass, field
from datetime import datetime

from app.integrations.tripworks.client import TripworksApiClient, TripworksApiError
from app.integrations.tripworks.manifest import manifest_order_to_booking
from app.logger import get_logger
from app.models.event import Event
from app.repositories.event_repository import EventRepository
from app.services.checkfront_events import sync_checkfront_booking
from app.settings import get_settings

logger = get_logger(__name__)


@dataclass
class TripworksPullResult:
    synced: int = 0
    skipped: int = 0
    failed: int = 0
    events: list[Event] = field(default_factory=list)


def venue_today() -> str:
    return datetime.now(get_settings().venue_tz).date().isoformat()


async def pull_tripworks_bookings(
    repo: EventRepository,
    *,
    account,
    on_date: str | None = None,
    client: TripworksApiClient | None = None,
) -> TripworksPullResult:
    """Import one venue's TripWorks manifest for a day onto that venue's floor."""
    api = client or TripworksApiClient.from_account(account)
    if api is None:
        raise TripworksApiError("TripWorks API credentials are not configured")

    day = on_date or venue_today()
    result = TripworksPullResult()
    try:
        orders = await api.list_manifest(on_date=day)
    except TripworksApiError:
        logger.exception("Failed to list the TripWorks manifest for %s", day)
        raise

    for order in orders:
        booking = manifest_order_to_booking(order, account.player_field_keys if account else None)
        if booking is None:
            result.skipped += 1
            continue
        try:
            event = await sync_checkfront_booking(
                repo,
                booking,
                account.owner if account else None,
                source="tripworks",
                booking_system=(account.system_name if account else None) or "TripWorks",
            )
        except Exception:
            logger.exception("Failed to sync TripWorks booking %s", booking.code)
            result.failed += 1
            continue
        if event is None:
            result.skipped += 1
            continue
        result.synced += 1
        result.events.append(event)

    logger.info(
        "TripWorks pull complete: synced=%d skipped=%d failed=%d",
        result.synced,
        result.skipped,
        result.failed,
    )
    return result
