import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.db.mongo import MongoClient
from app.dependencies import get_current_user, get_mongo_client, rate_limit
from app.integrations.checkfront.client import CheckfrontApiClient, CheckfrontApiError
from app.integrations.checkfront.parser import parse_checkfront_body
from app.logger import get_logger
from app.models.event import Event
from app.repositories.event_repository import EventRepository
from app.services.checkfront_accounts import (
    CheckfrontAccount,
    account_for,
    checkfront_owner_id,
)
from app.services.checkfront_events import sync_checkfront_booking
from app.services.checkfront_pull import pull_checkfront_bookings
from app.settings import get_settings

logger = get_logger(__name__)

router = APIRouter(prefix="/integrations/checkfront", tags=["Checkfront"])


class CheckfrontSyncResponse(BaseModel):
    synced: int
    skipped: int
    failed: int
    events: list[Event]


class CheckfrontStatusResponse(BaseModel):
    configured: bool
    poll_enabled: bool
    sync_interval_seconds: int
    api_url: str | None = None
    group_mode: str


def _check_webhook_key(request: Request, expected: str) -> None:
    provided = (request.headers.get("X-Checkfront-Webhook-Key") or "").strip()
    if not provided:
        auth = (request.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            provided = auth[7:].strip()
    if not secrets.compare_digest(provided.encode(), expected.encode()):
        logger.warning("Invalid Checkfront webhook key presented")
        raise HTTPException(status_code=401, detail="Invalid webhook key")


async def _handle_webhook(request: Request, mongo_client: MongoClient, account: CheckfrontAccount | None):
    raw_body = await request.body()
    keys = (account.player_field_keys if account else None) or get_settings().player_field_key_list
    booking = parse_checkfront_body(raw_body, player_field_keys=keys)
    if booking is None:
        raise HTTPException(status_code=400, detail="Unable to parse Checkfront booking payload")

    owner = account.owner if account else None
    event = await sync_checkfront_booking(EventRepository(mongo_client), booking, owner)
    if event is None:
        return JSONResponse(status_code=202, content={"detail": "Booking ignored", "booking_code": booking.code})
    logger.info("Synced Checkfront booking %s to event %s (%s) with %d players",
                booking.code, event.event_id, event.owner, len(event.players))
    return event


@router.post("/webhook", response_model=Event)
async def checkfront_webhook(request: Request, mongo_client: MongoClient = Depends(get_mongo_client)):
    """Legacy single-venue webhook: CHECKFRONT_WEBHOOK_SECRET, events for CHECKFRONT_OWNER."""
    expected = get_settings().checkfront_webhook_secret
    if not expected:
        logger.error("CHECKFRONT_WEBHOOK_SECRET is not configured")
        raise HTTPException(status_code=503, detail="Checkfront integration is not configured")
    _check_webhook_key(request, expected)
    owner = await checkfront_owner_id(mongo_client)
    account = CheckfrontAccount(owner=owner, player_field_keys=get_settings().player_field_key_list) if owner else None
    return await _handle_webhook(request, mongo_client, account)


@router.post("/webhook/{user_id}", response_model=Event, dependencies=[Depends(rate_limit(120))])
async def checkfront_user_webhook(
    user_id: str,
    request: Request,
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """A venue's own webhook. The key is shown once in the admin panel."""
    account = await account_for(mongo_client, user_id)
    if account is None or not account.webhook_key:
        raise HTTPException(status_code=404, detail="Checkfront webhook not configured")
    _check_webhook_key(request, account.webhook_key)
    return await _handle_webhook(request, mongo_client, account)


@router.get("/status", response_model=CheckfrontStatusResponse)
async def checkfront_status(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    settings = get_settings()
    account = await account_for(mongo_client, current_user)
    interval = settings.checkfront_sync_interval_seconds
    configured = bool(account and account.api_configured)
    return CheckfrontStatusResponse(
        configured=configured,
        poll_enabled=configured and interval > 0,
        sync_interval_seconds=interval,
        api_url=(account.api_url if account else None) or None,
        group_mode=settings.checkfront_group_mode,
    )


@router.post("/sync", response_model=CheckfrontSyncResponse)
async def checkfront_sync(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    account = await account_for(mongo_client, current_user)
    if CheckfrontApiClient.from_account(account) is None:
        raise HTTPException(status_code=503, detail="Checkfront API credentials are not configured for this account")
    try:
        result = await pull_checkfront_bookings(EventRepository(mongo_client), account=account)
    except CheckfrontApiError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc
    return CheckfrontSyncResponse(synced=result.synced, skipped=result.skipped, failed=result.failed, events=result.events)
