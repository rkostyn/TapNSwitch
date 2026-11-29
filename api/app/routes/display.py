"""Lane TVs. A TV is a deep link to one lane (``/tv/{lane_uuid}``); it waits for
the API to push that lane's state over server-sent events. The scoring iPad
publishes the live match to its lane with ``PUT /tv/lane/{lane_id}``."""
import asyncio
import json

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.db.mongo import MongoClient
from app.db.redis import RedisClient
from app.dependencies import get_current_user, get_mongo_client, get_redis_client, rate_limit
from app.services.floors import ALL_LANE_IDS, lane_links, resolve_lane
from app.services.lane_status import SNAPSHOT_TTL_SECONDS, lane_state, snapshot_key

router = APIRouter(tags=["Display"])

# How often a TV stream re-checks its lane, and how often it sends a keep-alive
STREAM_POLL_SECONDS = 1.0
STREAM_HEARTBEAT_SECONDS = 15.0
MAX_SNAPSHOT_BYTES = 32_000


def _check_lane(lane_id: str) -> None:
    if lane_id not in ALL_LANE_IDS:
        raise HTTPException(status_code=404, detail="Unknown lane")


@router.put("/tv/lane/{lane_id}")
async def publish_lane(
    lane_id: str,
    snapshot: dict = Body(...),
    current_user: str = Depends(get_current_user),
    redis_client: RedisClient = Depends(get_redis_client),
):
    """The scoring iPad publishes the match on its lane."""
    _check_lane(lane_id)
    if len(json.dumps(snapshot)) > MAX_SNAPSHOT_BYTES:
        raise HTTPException(status_code=413, detail="Snapshot too large")
    await redis_client.set(snapshot_key(current_user, lane_id), snapshot, expire=SNAPSHOT_TTL_SECONDS)
    return {"ok": True}


@router.delete("/tv/lane/{lane_id}", status_code=204)
async def clear_lane(
    lane_id: str,
    current_user: str = Depends(get_current_user),
    redis_client: RedisClient = Depends(get_redis_client),
):
    _check_lane(lane_id)
    await redis_client.delete(snapshot_key(current_user, lane_id))


@router.get("/lanes/links")
async def get_lane_links(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """The TV link (UUID) of every lane on the caller's floor."""
    return await lane_links(mongo_client, current_user)


@router.get("/lanes/{lane_id}/state")
async def get_own_lane_state(
    lane_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    """A lane of the caller's floor: what is on it and what is next (scoreboard)."""
    _check_lane(lane_id)
    return await lane_state(mongo_client, redis_client, current_user, lane_id)


async def _resolve(mongo_client: MongoClient, lane_uuid: str) -> dict:
    link = await resolve_lane(mongo_client, lane_uuid)
    if not link:
        raise HTTPException(status_code=404, detail="Unknown TV link")
    return link


@router.get("/tv/{lane_uuid}", dependencies=[Depends(rate_limit(60))])
async def get_tv_state(
    lane_uuid: str,
    mongo_client: MongoClient = Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    """A lane TV's current state. Public: the UUID is the link. TVs normally
    use the stream below; this is the fallback."""
    link = await _resolve(mongo_client, lane_uuid)
    return await lane_state(mongo_client, redis_client, link["owner"], link["lane_id"])


async def lane_events(mongo_client: MongoClient, redis_client: RedisClient, link: dict, is_disconnected):
    """The SSE body for one lane TV: a ``data:`` event whenever the lane's state
    changes, a comment as keep-alive, and ``gone`` once the link is regenerated."""
    yield "retry: 3000\n\n"
    last = None
    quiet = 0.0
    while not await is_disconnected():
        if not await resolve_lane(mongo_client, link["lane_uuid"]):
            yield "event: gone\ndata: {}\n\n"
            return
        body = json.dumps(await lane_state(mongo_client, redis_client, link["owner"], link["lane_id"]), default=str)
        if body != last:
            yield f"data: {body}\n\n"
            last, quiet = body, 0.0
        elif quiet >= STREAM_HEARTBEAT_SECONDS:
            yield ": keep-alive\n\n"
            quiet = 0.0
        await asyncio.sleep(STREAM_POLL_SECONDS)
        quiet += STREAM_POLL_SECONDS


@router.get("/tv/{lane_uuid}/stream")
async def stream_tv_state(
    lane_uuid: str,
    request: Request,
    mongo_client: MongoClient = Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    """Server-sent events: the lane's state whenever it changes."""
    link = await _resolve(mongo_client, lane_uuid)
    return StreamingResponse(
        lane_events(mongo_client, redis_client, link, request.is_disconnected),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
