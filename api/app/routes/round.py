from fastapi import APIRouter, Depends, Header, HTTPException

from app.db.mongo import MongoClient
from app.dependencies import get_current_user, get_mongo_client, rate_limit
from app.logger import get_logger
from app.models.round import Round, RoundCreate
from app.repositories.match_repository import MatchRepository
from app.repositories.round_repository import RoundRepository
from app.routes.guards import held_round_guard, match_guard, round_guard
from app.services.access import owned_match
from app.services.errors import InvalidError
from app.services.match_guards import load_scorable_match
from app.services.match_results import require_winner_kept

logger = get_logger(__name__)

router = APIRouter(prefix="/round", tags=["Rounds"])


@router.post("", response_model=Round)
async def create_round(
    body: RoundCreate,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    x_client_id: str | None = Header(default=None, alias="X-Client-ID", max_length=64),
):
    logger.info("Creating round for match %s", body.match_id)
    holder = x_client_id or current_user
    await owned_match(mongo_client, body.match_id, current_user)
    match = await load_scorable_match(mongo_client, body.match_id, holder, allow_finished=False)
    if body.sequence > match.rounds_per_match:
        raise InvalidError(
            f"This Match has {match.rounds_per_match} Rounds; a level Match goes to a Tie Breaker, not another Round"
        )
    repo = RoundRepository(mongo_client)
    return await repo.create_round(body)


@router.get("/match/{match_id}", response_model=list[Round], dependencies=[Depends(match_guard), Depends(rate_limit(60))])
async def get_rounds_by_match(
    match_id: str,
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    logger.info("Fetching rounds for match %s", match_id)
    repo = RoundRepository(mongo_client)
    return await repo.get_rounds_by_match(match_id)


@router.get("/{round_id}", response_model=Round, dependencies=[Depends(round_guard), Depends(rate_limit(60))])
async def get_round(
    round_id: str,
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    logger.info("Fetching round %s", round_id)
    repo = RoundRepository(mongo_client)
    result = await repo.get_round(round_id)
    if not result:
        raise HTTPException(status_code=404, detail="Round not found")
    return result


@router.delete("/{round_id}", status_code=204)
async def delete_round(
    round_id: str,
    round_: Round = Depends(held_round_guard),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    match = await MatchRepository(mongo_client).get_match(round_.match_id)
    if match:
        await require_winner_kept(mongo_client, match, lambda throws: [t for t in throws if t.round_id != round_id])
    repo = RoundRepository(mongo_client)
    if not await repo.delete_round(round_id):
        raise HTTPException(status_code=404, detail="Round not found")


@router.post("/{round_id}/lock", response_model=Round, dependencies=[Depends(round_guard)])
async def lock_round(
    round_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    repo = RoundRepository(mongo_client)
    existing = await repo.get_round(round_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Round not found")
    result = await repo.lock_round(round_id, current_user)
    if not result:
        logger.warning("Lock attempt on already-locked round %s", round_id)
        raise HTTPException(status_code=423, detail="Round is already locked")
    return result


@router.post("/{round_id}/unlock", response_model=Round, dependencies=[Depends(round_guard)])
async def unlock_round(
    round_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    repo = RoundRepository(mongo_client)
    existing = await repo.get_round(round_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Round not found")
    result = await repo.unlock_round(round_id, current_user)
    if not result:
        logger.warning("Unlock attempt failed for round %s — not locked by caller", round_id)
        raise HTTPException(status_code=403, detail="Round is locked by another user")
    return result
