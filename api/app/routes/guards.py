"""FastAPI dependencies that load a path's event, match, round or throw only
if it belongs to the signed-in account (``app.services.access``). The
``held_*`` guards also refuse a Client while another Client holds the Match's
Lock: every route that changes a Match, its Rounds or its Throws uses one."""
from fastapi import Depends, Header

from app.db.mongo import MongoClient
from app.dependencies import get_current_user, get_mongo_client
from app.models.match import Match
from app.models.round import Round
from app.models.throw import Throw
from app.repositories.match_repository import MatchRepository
from app.services import access
from app.services.match_guards import require_lock_holder


async def event_guard(
    event_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await access.owned_event(mongo_client, event_id, current_user)


async def match_guard(
    match_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await access.owned_match(mongo_client, match_id, current_user)


async def round_guard(
    round_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await access.owned_round(mongo_client, round_id, current_user)


async def throw_guard(
    throw_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await access.owned_throw(mongo_client, throw_id, current_user)


def lock_holder(
    current_user: str = Depends(get_current_user),
    x_client_id: str | None = Header(default=None, alias="X-Client-ID", max_length=64),
) -> str:
    """The caller as a Lock holder: its Client id, else its username."""
    return x_client_id or current_user


async def held_match_guard(
    match: Match = Depends(match_guard),
    holder: str = Depends(lock_holder),
) -> Match:
    """``match_guard``, and no other Client holds the Match's Lock (423)."""
    require_lock_holder(match, holder)
    return match


async def held_round_guard(
    round_: Round = Depends(round_guard),
    holder: str = Depends(lock_holder),
    mongo_client: MongoClient = Depends(get_mongo_client),
) -> Round:
    """``round_guard``, and no other Client holds its Match's Lock (423)."""
    await _require_lock_holder_of(mongo_client, round_.match_id, holder)
    return round_


async def held_throw_guard(
    throw: Throw = Depends(throw_guard),
    holder: str = Depends(lock_holder),
    mongo_client: MongoClient = Depends(get_mongo_client),
) -> Throw:
    """``throw_guard``, and no other Client holds its Match's Lock (423)."""
    await _require_lock_holder_of(mongo_client, throw.match_id, holder)
    return throw


async def _require_lock_holder_of(mongo_client: MongoClient, match_id: str, holder: str) -> None:
    # The owned_* check above already proved the Match exists
    match = await MatchRepository(mongo_client).get_match(match_id)
    if match:
        require_lock_holder(match, holder)
