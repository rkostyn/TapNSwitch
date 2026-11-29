"""FastAPI dependencies that load a path's event, match, round or throw only
if it belongs to the signed-in account (``app.services.access``)."""
from fastapi import Depends

from app.db.mongo import MongoClient
from app.dependencies import get_current_user, get_mongo_client
from app.services import access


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
