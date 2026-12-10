import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Body, Depends, Header, HTTPException

from app.db.mongo import MongoClient
from app.dependencies import get_current_user, get_mongo_client, rate_limit
from app.logger import get_logger
from app.models.throw import Throw, ThrowGet, ThrowsGet, ThrowSubmit
from app.models.tie_breaker import TieBreakerThrow
from app.repositories.match_repository import MatchRepository
from app.repositories.throw_repository import ThrowRepository
from app.routes.guards import held_throw_guard, throw_guard
from app.services.access import owned_event, owned_match, owned_round
from app.services.errors import ConflictError
from app.services.match_guards import load_scorable_match
from app.services.match_results import update_match_winner
from app.services.throw_checks import TieBreakerPlace, check_throw

logger = get_logger(__name__)

router = APIRouter(
    prefix="/throw",
    tags=["Throws"],
)

@router.post("/submit", response_model=dict)
async def submit_throw(
    body: ThrowSubmit = Body(...),
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    x_client_id: str | None = Header(default=None, alias="X-Client-ID", max_length=64),
):
    logger.info("Throw submission for player: %s", body.player_id)
    holder = x_client_id or current_user
    owned = await owned_match(mongo_client, body.match_id, current_user)
    # A throw belongs to its match's event, whatever the client sent
    body.event_id = owned.event_id
    # Finished matches stay editable so coaches can correct scoring afterwards;
    # only a finished event freezes them for good.
    match = await load_scorable_match(mongo_client, body.match_id, holder, allow_finished=True)
    place = await check_throw(mongo_client, match, body)
    body.throw_id = None
    body.timestamp = None
    if place is not None:
        throw_id = await _add_tie_breaker_throw(mongo_client, body, place)
    else:
        r = ThrowRepository(mongo_client)
        success = await r.submit_throw(body)
        if not success:
            logger.error("Throw submission failed for player: %s", body.player_id)
            raise HTTPException(status_code=500, detail="Failed to submit throw")
        throw_id = success["throw_id"]
    logger.info("Throw submitted with ID: %s", throw_id)
    if match.is_finished:
        await update_match_winner(mongo_client, match.match_id)
    return {"throw_id": throw_id}


async def _add_tie_breaker_throw(mongo_client: MongoClient, body: ThrowSubmit, place: TieBreakerPlace) -> str:
    throw = TieBreakerThrow(
        throw_id=str(uuid.uuid4()),
        timestamp=datetime.now(UTC),
        player_id=body.player_id,
        points=body.points,
        clutch_called=bool(body.clutch_called),
        is_drop=bool(body.is_drop),
    )
    added = await MatchRepository(mongo_client).add_tie_breaker_throw(
        body.match_id, place.index, throw, phase=place.phase, opens=place.opens,
    )
    if not added:
        raise ConflictError("The Tie Breaker changed while this Throw was sent; reload the Match")
    return throw.throw_id


@router.get("/search", response_model=list[Throw], dependencies=[Depends(rate_limit(60))])
async def get_throws_by_criteria(
    throws_get: ThrowsGet = Depends(),
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """Throws of one of the caller's matches, rounds or events."""
    if not (throws_get.match_id or throws_get.round_id or throws_get.event_id):
        raise HTTPException(status_code=400, detail="Search by match_id, round_id or event_id")
    if throws_get.match_id:
        await owned_match(mongo_client, throws_get.match_id, current_user)
    if throws_get.round_id:
        await owned_round(mongo_client, throws_get.round_id, current_user)
    if throws_get.event_id:
        await owned_event(mongo_client, throws_get.event_id, current_user)
    logger.info("Searching throws with criteria: %s", throws_get.model_dump(exclude_none=True))
    r = ThrowRepository(mongo_client)
    throws = await r.get_throws_by_criteria(throws_get)
    logger.info("Found %d throws matching criteria", len(throws))
    return throws


@router.get("/{throw_id}", response_model=Throw, dependencies=[Depends(throw_guard), Depends(rate_limit(60))])
async def get_throw_by_id(throw_id: str, mongo_client: MongoClient = Depends(get_mongo_client)):
    logger.info("Fetching throw: %s", throw_id)
    throw_get = ThrowGet(throw_id=throw_id)
    r = ThrowRepository(mongo_client)
    throw = await r.get_throw_by_id(throw_get)
    if not throw:
        logger.warning("Throw not found: %s", throw_id)
        raise HTTPException(status_code=404, detail="Throw not found")
    return throw


@router.delete("/{throw_id}", status_code=204, dependencies=[Depends(held_throw_guard)])
async def delete_throw(
    throw_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    r = ThrowRepository(mongo_client)
    existing = await r.get_throw_by_id(ThrowGet(throw_id=throw_id))
    if not existing or not await r.delete_throw(throw_id):
        raise HTTPException(status_code=404, detail="Throw not found")
    # Keep the stored winner honest when scores change after the match ended
    match_repo = MatchRepository(mongo_client)
    match = await match_repo.get_match(existing.match_id)
    if match and match.is_finished:
        await update_match_winner(mongo_client, match.match_id)