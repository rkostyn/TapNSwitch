"""Import today's groups from whatever booking system the venue has connected."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.db.mongo import MongoClient
from app.dependencies import get_current_user, get_mongo_client
from app.integrations.checkfront.client import CheckfrontApiError
from app.integrations.tripworks.client import TripworksApiError
from app.models.event import Event
from app.repositories.event_repository import EventRepository
from app.services.booking_accounts import account_for, as_checkfront
from app.services.checkfront_pull import pull_checkfront_bookings
from app.services.tripworks_pull import pull_tripworks_bookings
from app.settings import get_settings

router = APIRouter(prefix="/integrations/booking", tags=["Booking"])


class BookingSyncResponse(BaseModel):
    synced: int
    skipped: int
    failed: int
    events: list[Event]


class BookingStatusResponse(BaseModel):
    configured: bool
    supported: bool
    system: str = ""
    system_name: str = ""
    poll_enabled: bool
    sync_interval_seconds: int
    api_url: str | None = None
    group_mode: str


@router.get("/status", response_model=BookingStatusResponse)
async def booking_status(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    settings = get_settings()
    account = await account_for(mongo_client, current_user)
    interval = settings.checkfront_sync_interval_seconds
    configured = bool(account and account.api_configured)
    supported = bool(account and account.supported)
    return BookingStatusResponse(
        configured=configured,
        supported=supported,
        system=account.system if account else "",
        system_name=account.system_name if account else "",
        poll_enabled=configured and supported and interval > 0,
        sync_interval_seconds=interval,
        api_url=(account.api_url if account else None) or None,
        group_mode="booking" if account and account.system == "tripworks" else settings.checkfront_group_mode,
    )


@router.post("/sync", response_model=BookingSyncResponse)
async def booking_sync(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    account = await account_for(mongo_client, current_user)
    if account is None or not account.system:
        raise HTTPException(status_code=503, detail="Booking API credentials are not configured for this account")
    if not account.supported:
        raise HTTPException(
            status_code=409,
            detail=f"{account.system_name} is saved. TapNSwitch does not import that system yet.",
        )
    if not account.api_configured:
        raise HTTPException(status_code=503, detail="Booking API credentials are not configured for this account")
    repo = EventRepository(mongo_client)
    try:
        if account.system == "tripworks":
            result = await pull_tripworks_bookings(repo, account=account)
        else:
            result = await pull_checkfront_bookings(repo, account=as_checkfront(account))
    except (CheckfrontApiError, TripworksApiError) as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc
    return BookingSyncResponse(
        synced=result.synced, skipped=result.skipped, failed=result.failed, events=result.events
    )
