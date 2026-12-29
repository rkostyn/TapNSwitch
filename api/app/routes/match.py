from fastapi import APIRouter, Depends, HTTPException

from app.db.mongo import MongoClient
from app.dependencies import get_current_user, get_mongo_client, rate_limit
from app.logger import get_logger
from app.models.match import Match, MatchCreate, MatchRoundsUpdate
from app.models.throw import ThrowEdit, ThrowSubmit
from app.repositories.event_repository import EventRepository
from app.repositories.match_repository import MatchRepository
from app.routes.guards import event_guard, held_match_guard, lock_holder, match_guard
from app.services import cascade
from app.services.access import owned_event
from app.services.errors import ConflictError, LockedError, NotFoundError
from app.services.event_stages import get_open_event
from app.services.match_guards import get_match_or_404, load_scorable_match, require_lock_holder, require_score_writer
from app.services.match_results import (
    WINNER_MOVED_ON,
    decide_match_winner,
    event_of,
    require_decided,
    update_match_winner,
    winner_moved_on,
)
from app.services.throw_checks import check_throw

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


@router.delete("/{match_id}", status_code=204)
async def delete_match(
    match_id: str,
    match: Match = Depends(held_match_guard),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    if await winner_moved_on(mongo_client, match):
        raise ConflictError(f"{WINNER_MOVED_ON}, so the Match is kept")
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

    await require_decided(mongo_client, existing)
    winner = await decide_match_winner(mongo_client, existing)
    if existing.match_type == "bracket" and winner is None:
        raise HTTPException(status_code=409, detail="Match is tied — adjust scoring before finishing")

    result = await repo.finish_match(match_id)
    if not result:
        raise HTTPException(status_code=423, detail="Match is already finished")
    await update_match_winner(mongo_client, match_id)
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
    if await winner_moved_on(mongo_client, existing):
        raise ConflictError(f"{WINNER_MOVED_ON}, so the Match can't be reopened")
    event = await event_of(mongo_client, existing)
    if event and event.is_finished:
        raise LockedError("Event is finished")
    result = await repo.reopen_match(match_id, holder)
    if not result:
        # Finished again or locked by another Client since the checks above
        current = await get_match_or_404(repo, match_id)
        require_lock_holder(current, holder)
        raise HTTPException(status_code=409, detail="Match is not finished")
    return result


@router.put("/{match_id}/tie-breaker/{throw_id}", response_model=Match, dependencies=[Depends(match_guard)])
async def edit_tie_breaker_throw(
    match_id: str,
    throw_id: str,
    body: ThrowEdit,
    holder: str = Depends(lock_holder),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """Replace the score of a Throw in the Tie Breaker's latest attempt, until
    the Match is finished. The Throw keeps its id, Player and place, and the
    new score is checked as a submit would be."""
    match = await load_scorable_match(mongo_client, match_id, holder, allow_finished=False)
    places = [
        (index, position, throw)
        for index, attempt in enumerate(match.tie_breaker)
        for position, throw in enumerate(attempt.throws)
        if throw.throw_id == throw_id
    ]
    if not places:
        raise NotFoundError("Throw not found")
    index, position, throw = places[0]
    edited = ThrowSubmit(
        **body.model_dump(), throw_id=throw_id, player_id=throw.player_id, match_id=match_id,
        tie_breaker_attempt=index + 1,
    )
    await check_throw(mongo_client, match, edited, replacing=throw_id)
    repo = MatchRepository(mongo_client)
    if not await repo.edit_tie_breaker_throw(match_id, index, position, throw_id, body, holder=holder):
        require_score_writer(await get_match_or_404(repo, match_id), holder)
        raise ConflictError("The Tie Breaker changed while this Throw was sent; reload the Match")
    return await repo.get_match(match_id)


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
    mongo_client: MongoClient = Depends(get_mongo_client),
    holder: str = Depends(lock_holder),
):
    # Matches are locked per Client (``lock_holder``) so two iPads sharing a
    # venue login still conflict.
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
    mongo_client: MongoClient = Depends(get_mongo_client),
    holder: str = Depends(lock_holder),
):
    repo = MatchRepository(mongo_client)
    await get_match_or_404(repo, match_id)
    result = await repo.unlock_match(match_id, holder)
    if not result:
        logger.warning("Unlock attempt failed for match %s — not locked by caller", match_id)
        raise HTTPException(status_code=403, detail="Match is locked by another device")
    return result
