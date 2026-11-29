from fastapi import APIRouter, Depends, HTTPException

from app.db.mongo import MongoClient
from app.db.redis import RedisClient
from app.dependencies import get_current_user, get_mongo_client, get_redis_client, rate_limit
from app.logger import get_logger
from app.models.event import Event
from app.models.lane import ArenaAssign, LaneBoard, Venue
from app.repositories.event_repository import EventRepository
from app.services.lanes import ArenaOccupiedError, assign_event_arenas, build_lane_board, venue_layout

logger = get_logger(__name__)

router = APIRouter(tags=["Lanes"])


@router.get(
    "/venue",
    response_model=Venue,
    # TV links belong to an account's floor, never the public layout
    response_model_exclude={"arenas": {"__all__": {"lanes": {"__all__": {"lane_uuid"}}}}},
    dependencies=[Depends(rate_limit(60))],
)
async def get_venue():
    """The venue's arenas and lanes. Public: the layout is static, not live data."""
    return venue_layout()


@router.get("/lanes", response_model=LaneBoard)
async def get_lane_board(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """The caller's floor."""
    repo = EventRepository(mongo_client)
    return await build_lane_board(repo, current_user)


@router.put("/event/{event_id}/arenas", response_model=Event)
async def set_event_arenas(
    event_id: str,
    body: ArenaAssign,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    repo = EventRepository(mongo_client)
    event = await repo.get_event(event_id)
    if not event or event.owner != current_user:
        raise HTTPException(status_code=404, detail="Event not found")
    if event.is_finished:
        raise HTTPException(status_code=423, detail="Event is finished")
    try:
        updated = await assign_event_arenas(repo, redis_client, event, body.arena_ids)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ArenaOccupiedError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "message": str(exc),
                "arena_id": exc.arena_id,
                "event_id": exc.event.event_id,
                "event_name": exc.event.event_name,
            },
        ) from exc
    logger.info("Event %s assigned to arenas %s", event_id, updated.arena_ids)
    return updated
