"""FastAPI dependencies that load a path's event, match, round or throw only
if it belongs to the signed-in User (``app.services.access``). The
``held_*`` guards also refuse a Client while another Client holds the Match's
Lock, and a change to a finished Match's Rounds or Throws by a Client not
holding its Lock: every route that changes a Match, its Rounds or its Throws
uses one."""
from fastapi import Depends, Header

from app.db.mongo import MongoClient
from app.dependencies import get_current_user, get_mongo_client
from app.models.match import Match
from app.models.round import Round
from app.models.throw import Throw
from app.services import access
from app.services.match_guards import require_lock_holder, require_score_writer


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
    round_id: str,
    current_user: str = Depends(get_current_user),
    holder: str = Depends(lock_holder),
    mongo_client: MongoClient = Depends(get_mongo_client),
) -> Round:
    """``round_guard``, and the caller may change its Match's scores
    (``require_score_writer``, 423)."""
    round_, match = await access.owned_round_and_match(mongo_client, round_id, current_user)
    require_score_writer(match, holder)
    return round_


async def held_throw_guard(
    throw_id: str,
    current_user: str = Depends(get_current_user),
    holder: str = Depends(lock_holder),
    mongo_client: MongoClient = Depends(get_mongo_client),
) -> Throw:
    """``throw_guard``, and the caller may change its Match's scores
    (``require_score_writer``, 423)."""
    throw, match = await access.owned_throw_and_match(mongo_client, throw_id, current_user)
    require_score_writer(match, holder)
    return throw
