import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Body, Depends, HTTPException

from app.db.mongo import MongoClient
from app.dependencies import get_current_user, get_mongo_client, rate_limit
from app.logger import get_logger
from app.models.match import Match
from app.models.throw import Throw, ThrowEdit, ThrowGet, ThrowsGet, ThrowSubmit
from app.models.tie_breaker import TieBreakerThrow
from app.repositories.event_repository import EventRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.throw_repository import ThrowRepository
from app.routes.guards import held_throw_guard, lock_holder, throw_guard
from app.services.access import owned_event, owned_match, owned_round
from app.services.errors import ConflictError
from app.services.match_guards import load_scorable_match
from app.services.match_results import require_winner_kept, update_match_winner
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
    holder: str = Depends(lock_holder),
):
    logger.info("Throw submission for player: %s", body.player_id)
    owned = await owned_match(mongo_client, body.match_id, current_user)
    # A throw belongs to its match's event, whatever the client sent
    body.event_id = owned.event_id
    # Finished matches stay editable so coaches can correct scoring afterwards;
    # only a finished event freezes them for good.
    match = await load_scorable_match(mongo_client, body.match_id, holder, allow_finished=True)
    # The client-minted throw_id is kept as the idempotency key; the time is the server's
    body.timestamp = None
    if body.tie_breaker_attempt is not None:
        throw_id = await _add_tie_breaker_throw(mongo_client, match, body)
    else:
        # A retried submit is checked in the place it already holds
        await check_throw(mongo_client, match, body, replacing=body.throw_id)
        await require_winner_kept(
            mongo_client, match, lambda throws: [t for t in throws if t.throw_id != body.throw_id] + [body],
        )
        # Before the Throw is stored, so a Player can't be added in between
        if match.event_id and match.match_type == "swiss":
            await EventRepository(mongo_client).lock_players(match.event_id)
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


def _stored_tie_breaker_throw(match: Match, throw_id: str | None) -> str | None:
    if throw_id is None:
        return None
    found = any(t.throw_id == throw_id for attempt in match.tie_breaker for t in attempt.throws)
    return throw_id if found else None


async def _add_tie_breaker_throw(mongo_client: MongoClient, match: Match, body: ThrowSubmit) -> str:
    """Store a Tie Breaker Throw in its attempt on ``match``. Idempotent on the
    client-minted ``throw_id``. When another Throw changed the Tie Breaker
    between the check and the write (the other Player opening the attempt),
    it is checked again against the stored Tie Breaker, once."""
    throw = TieBreakerThrow(
        throw_id=body.throw_id or str(uuid.uuid4()),
        timestamp=datetime.now(UTC),
        player_id=body.player_id,
        points=body.points,
        clutch_called=bool(body.clutch_called),
        is_drop=bool(body.is_drop),
    )
    repo = MatchRepository(mongo_client)
    for _ in range(2):
        if stored := _stored_tie_breaker_throw(match, body.throw_id):
            logger.info("Tie Breaker throw already stored: %s", stored)
            return stored
        place: TieBreakerPlace = await check_throw(mongo_client, match, body)
        if await repo.add_tie_breaker_throw(match.match_id, place.index, throw, phase=place.phase, opens=place.opens):
            return throw.throw_id
        match = await repo.get_match(match.match_id) or match
    raise ConflictError("The Tie Breaker changed while this Throw was sent; reload the Match")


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


@router.put("/{throw_id}", response_model=Throw)
async def edit_throw(
    body: ThrowEdit,
    throw: Throw = Depends(held_throw_guard),
    holder: str = Depends(lock_holder),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """Replace a Throw's score in one write. The Throw keeps its id, Player,
    Round and place, and the new score is checked as a submit would be."""
    match = await load_scorable_match(mongo_client, throw.match_id, holder, allow_finished=True)
    edited = ThrowSubmit(**{**throw.model_dump(), **body.model_dump()})
    # Checked in its own place: the Throw it replaces is not a neighbour
    await check_throw(mongo_client, match, edited, replacing=throw.throw_id)
    await require_winner_kept(
        mongo_client, match, lambda throws: [edited if t.throw_id == throw.throw_id else t for t in throws],
    )
    updated = await ThrowRepository(mongo_client).edit_throw(throw.throw_id, body)
    if not updated:
        raise HTTPException(status_code=404, detail="Throw not found")
    if match.is_finished:
        await update_match_winner(mongo_client, match.match_id)
    return updated


@router.delete("/{throw_id}", status_code=204, dependencies=[Depends(held_throw_guard)])
async def delete_throw(
    throw_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    r = ThrowRepository(mongo_client)
    existing = await r.get_throw_by_id(ThrowGet(throw_id=throw_id))
    if not existing:
        raise HTTPException(status_code=404, detail="Throw not found")
    match_repo = MatchRepository(mongo_client)
    match = await match_repo.get_match(existing.match_id)
    if match:
        await require_winner_kept(mongo_client, match, lambda throws: [t for t in throws if t.throw_id != throw_id])
    if not await r.delete_throw(throw_id):
        raise HTTPException(status_code=404, detail="Throw not found")
    # Keep the stored winner honest when scores change after the match ended
    if match and match.is_finished:
        await update_match_winner(mongo_client, match.match_id)