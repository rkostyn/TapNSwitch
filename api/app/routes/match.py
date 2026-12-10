from fastapi import APIRouter, Depends, Header, HTTPException

from app.db.mongo import MongoClient
from app.dependencies import get_current_user, get_mongo_client, rate_limit
from app.logger import get_logger
from app.models.match import Match, MatchCreate, MatchRoundsUpdate
from app.models.throw import ThrowsGet
from app.repositories.event_repository import EventRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.throw_repository import ThrowRepository
from app.routes.guards import event_guard, held_match_guard, lock_holder, match_guard
from app.services import cascade
from app.services.access import owned_event
from app.services.event_stages import get_open_event
from app.services.match_guards import get_match_or_404, require_lock_holder
from app.services.match_results import update_match_winner
from app.services.tournament import compute_match_winner

logger = get_logger(__name__)

router = APIRouter(prefix="/match", tags=["Matches"])


@router.post("", response_model=Match)
async def create_match(
    body: MatchCreate,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    logger.info("Creating match for event %s", body.event_id)
    if body.event_id:
        await owned_event(mongo_client, body.event_id, current_user)
        event = await get_open_event(EventRepository(mongo_client), body.event_id)
        if event.is_locked and event.locked_by != current_user:
            raise HTTPException(status_code=423, detail="Event is locked by another user")
    else:
        event = None
    repo = MatchRepository(mongo_client)
    return await repo.create_match(body, event=event, owner=current_user)


@router.get("/event/{event_id}", response_model=list[Match], dependencies=[Depends(event_guard), Depends(rate_limit(60))])
async def get_matches_by_event(
    event_id: str,
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    logger.info("Fetching matches for event %s", event_id)
    repo = MatchRepository(mongo_client)
    return await repo.get_matches_by_event(event_id)


@router.get("/{match_id}", response_model=Match, dependencies=[Depends(match_guard), Depends(rate_limit(60))])
async def get_match(
    match_id: str,
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    logger.info("Fetching match %s", match_id)
    repo = MatchRepository(mongo_client)
    result = await repo.get_match(match_id)
    if not result:
        raise HTTPException(status_code=404, detail="Match not found")
    return result


@router.delete("/{match_id}", status_code=204, dependencies=[Depends(held_match_guard)])
async def delete_match(
    match_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    if not await cascade.delete_match(mongo_client, match_id):
        raise HTTPException(status_code=404, detail="Match not found")


@router.post("/{match_id}/finish", response_model=Match, dependencies=[Depends(held_match_guard)])
async def finish_match(
    match_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    repo = MatchRepository(mongo_client)
    existing = await get_match_or_404(repo, match_id)
    if existing.is_finished:
        raise HTTPException(status_code=423, detail="Match is already finished")

    throw_repo = ThrowRepository(mongo_client)
    throws = await throw_repo.get_throws_by_criteria(ThrowsGet(match_id=match_id))
    event = await EventRepository(mongo_client).get_event(existing.event_id) if existing.event_id else None
    winner = compute_match_winner(
        existing.player_1_id, existing.player_2_id, throws, event.tiebreakers if event else True,
    )
    if existing.match_type == "bracket" and winner is None:
        raise HTTPException(status_code=409, detail="Match is tied — adjust scoring before finishing")

    result = await repo.finish_match(match_id)
    if not result:
        raise HTTPException(status_code=423, detail="Match is already finished")
    await update_match_winner(mongo_client, existing)
    return await repo.get_match(match_id)


@router.post("/{match_id}/reopen", response_model=Match, dependencies=[Depends(held_match_guard)])
async def reopen_match(
    match_id: str,
    holder: str = Depends(lock_holder),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """Reopen a finished Match; the calling Client takes its Lock, as on opening one."""
    repo = MatchRepository(mongo_client)
    existing = await get_match_or_404(repo, match_id)
    if not existing.is_finished:
        raise HTTPException(status_code=409, detail="Match is not finished")
    result = await repo.reopen_match(match_id, holder)
    if not result:
        # Finished again or locked by another Client since the checks above
        current = await get_match_or_404(repo, match_id)
        require_lock_holder(current, holder)
        raise HTTPException(status_code=409, detail="Match is not finished")
    return result


@router.patch("/{match_id}/rounds", response_model=Match, dependencies=[Depends(held_match_guard)])
async def update_match_rounds(
    match_id: str,
    body: MatchRoundsUpdate,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    repo = MatchRepository(mongo_client)
    existing = await get_match_or_404(repo, match_id)
    if existing.is_finished:
        raise HTTPException(status_code=423, detail="Match is finished")
    return await repo.update_rounds_per_match(match_id, body.rounds_per_match)


@router.post("/{match_id}/lock", response_model=Match, dependencies=[Depends(match_guard)])
async def lock_match(
    match_id: str,
    force: bool = False,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    x_client_id: str | None = Header(default=None, alias="X-Client-ID", max_length=64),
):
    # Matches are locked per device (client id) so two iPads sharing a coach
    # login still conflict; username is the fallback for clients without an id.
    holder = x_client_id or current_user
    repo = MatchRepository(mongo_client)
    existing = await get_match_or_404(repo, match_id)
    if existing.is_locked and existing.locked_by == holder:
        return existing
    if force:
        logger.info("Force lock takeover on match %s by %s (was %s)", match_id, holder, existing.locked_by)
        return await repo.force_lock_match(match_id, holder)
    result = await repo.lock_match(match_id, holder)
    if not result:
        logger.warning("Lock attempt on already-locked match %s", match_id)
        raise HTTPException(
            status_code=423,
            detail={"message": "Match is already locked", "locked_by": existing.locked_by},
        )
    return result


@router.post("/{match_id}/unlock", response_model=Match, dependencies=[Depends(match_guard)])
async def unlock_match(
    match_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    x_client_id: str | None = Header(default=None, alias="X-Client-ID", max_length=64),
):
    holder = x_client_id or current_user
    repo = MatchRepository(mongo_client)
    await get_match_or_404(repo, match_id)
    result = await repo.unlock_match(match_id, holder)
    if not result:
        logger.warning("Unlock attempt failed for match %s — not locked by caller", match_id)
        raise HTTPException(status_code=403, detail="Match is locked by another device")
    return result
