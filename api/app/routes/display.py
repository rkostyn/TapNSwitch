"""Lane TVs. A TV is a deep link to one lane (``/tv/{lane_uuid}``); it waits for
the API to push that lane's state over server-sent events. The scoring iPad
publishes the live match to its lane with ``PUT /tv/lane/{lane_id}``."""
import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.db.mongo import MongoClient
from app.db.redis import RedisClient
from app.dependencies import get_current_user, get_mongo_client, get_redis_client, rate_limit
from app.models.tv import TvSnapshot
from app.services.floors import get_floor, resolve_lane
from app.services.lane_status import SNAPSHOT_TTL_SECONDS, lane_state, snapshot_key, stamp_snapshot

router = APIRouter(tags=["Display"])

# How often a TV stream re-checks its lane, and how often it sends a keep-alive
STREAM_POLL_SECONDS = 1.0
STREAM_HEARTBEAT_SECONDS = 15.0
# Waits before each retry of a failed link lookup; only when all fail is the link gone
RESOLVE_RETRY_SECONDS = (0.5, 1.0, 2.0)
MAX_SNAPSHOT_BYTES = 32_000


async def _check_lane(mongo_client: MongoClient, owner: str, lane_id: str) -> None:
    if not (await get_floor(mongo_client, owner)).lane(lane_id):
        raise HTTPException(status_code=404, detail="Unknown lane")


@router.put("/tv/lane/{lane_id}")
async def publish_lane(
    lane_id: str,
    body: TvSnapshot,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    """The scoring iPad publishes the match on its lane. The lane's TV falls
    back to "waiting for match" once the score stops changing for the
    account's TV timeout."""
    await _check_lane(mongo_client, current_user, lane_id)
    snapshot = body.model_dump()
    if len(json.dumps(snapshot)) > MAX_SNAPSHOT_BYTES:
        raise HTTPException(status_code=413, detail="Snapshot too large")
    key = snapshot_key(current_user, lane_id)
    stored = stamp_snapshot(snapshot, await redis_client.get(key))
    await redis_client.set(key, stored, expire=SNAPSHOT_TTL_SECONDS)
    return {"ok": True}


@router.delete("/tv/lane/{lane_id}", status_code=204)
async def clear_lane(
    lane_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    await _check_lane(mongo_client, current_user, lane_id)
    await redis_client.delete(snapshot_key(current_user, lane_id))


@router.get("/lanes/{lane_id}/state")
async def get_own_lane_state(
    lane_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    """A lane of the caller's floor: what is on it and what is next (scoreboard)."""
    await _check_lane(mongo_client, current_user, lane_id)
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


async def _still_linked(mongo_client: MongoClient, lane_uuid: str) -> bool:
    """Whether a TV link still resolves, retrying a failed lookup with backoff
    so a momentary miss doesn't end the TV's stream."""
    for wait in (*RESOLVE_RETRY_SECONDS, None):
        if await resolve_lane(mongo_client, lane_uuid):
            return True
        if wait is not None:
            await asyncio.sleep(wait)
    return False


async def lane_events(mongo_client: MongoClient, redis_client: RedisClient, link: dict, is_disconnected):
    """The SSE body for one lane TV: a ``data:`` event whenever the lane's state
    changes, a comment as keep-alive, and ``gone`` once the link is regenerated
    or its lane removed."""
    yield "retry: 3000\n\n"
    last = None
    quiet = 0.0
    while not await is_disconnected():
        if not await _still_linked(mongo_client, link["lane_uuid"]):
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
