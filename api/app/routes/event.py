from datetime import date as date_type
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query

from app.db.mongo import MongoClient
from app.db.redis import RedisClient
from app.dependencies import get_current_user, get_mongo_client, get_redis_client, rate_limit
from app.logger import get_logger
from app.models.event import (
    BracketGenerate,
    Event,
    EventCreate,
    EventTypeUpdate,
    LateUpdate,
    PlayerAdd,
    PlayerRename,
    SwissConfigUpdate,
    SwissStanding,
)
from app.models.match import Match
from app.repositories.event_repository import EventRepository
from app.routes.guards import event_guard
from app.services import cascade, event_stages, roster
from app.services.errors import ConflictError
from app.services.event_board import event_board
from app.services.event_filters import venue_timezone
from app.services.lanes import ArenaOccupiedError, assign_event_arenas

logger = get_logger(__name__)

router = APIRouter(prefix="/event", tags=["Events"])


@router.post("", response_model=Event)
async def create_event(
    body: EventCreate,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    logger.info("Creating event")
    repo = EventRepository(mongo_client)
    event = await repo.create_event(body, current_user)
    if not body.arena_ids:
        return event
    # Put the group on its colors in the same request; if one is taken (or
    # unknown) the event is not kept, so the form can just be sent again
    try:
        return await assign_event_arenas(repo, redis_client, event, body.arena_ids)
    except ArenaOccupiedError as exc:
        await cascade.delete_event(mongo_client, event.event_id)
        raise HTTPException(
            status_code=409,
            detail={"message": str(exc), "arena_id": exc.arena_id, "event_name": exc.event.event_name},
        ) from exc
    except ConflictError:
        await cascade.delete_event(mongo_client, event.event_id)
        raise
    except ValueError as exc:
        await cascade.delete_event(mongo_client, event.event_id)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("", response_model=list[Event])
async def list_events(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    date: date_type | None = Query(
        default=None,
        description="Booking date (YYYY-MM-DD) in venue timezone; defaults to today",
    ),
    q: str | None = Query(default=None, min_length=1, max_length=128, description="Search name, code, or player"),
):
    booking_date = date or datetime.now(venue_timezone()).date()
    logger.info("Listing events for user %s on %s (q=%s)", current_user, booking_date, q)
    repo = EventRepository(mongo_client)
    return await repo.get_events_by_user(current_user, booking_date=booking_date, search=q)


@router.get("/checkfront/active", response_model=list[Event])
async def list_active_checkfront_events(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    date: date_type | None = Query(
        default=None,
        description="Booking date (YYYY-MM-DD) in venue timezone; defaults to today",
    ),
    q: str | None = Query(default=None, min_length=1, max_length=128, description="Search name, code, or player"),
):
    """Open Checkfront-imported groups for today's floor — used for the group picker."""
    booking_date = date or datetime.now(venue_timezone()).date()
    repo = EventRepository(mongo_client)
    return await repo.get_active_checkfront_events(
        booking_date=booking_date, search=q, owner=current_user
    )


@router.get("/{event_id}", response_model=Event, dependencies=[Depends(event_guard), Depends(rate_limit(60))])
async def get_event(event: Event = Depends(event_guard)):
    return event


@router.delete("/{event_id}", status_code=204, dependencies=[Depends(event_guard)])
async def delete_event(
    event_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    if not await cascade.delete_event(mongo_client, event_id):
        raise HTTPException(status_code=404, detail="Event not found")


@router.post("/{event_id}/finish", response_model=Event, dependencies=[Depends(event_guard)])
async def finish_event(
    event_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    repo = EventRepository(mongo_client)
    existing = await repo.get_event(event_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Event not found")
    if existing.is_finished:
        raise HTTPException(status_code=423, detail="Event is already finished")
    result = await repo.finish_event(event_id)
    if not result:
        raise HTTPException(status_code=423, detail="Event is already finished")
    return result


@router.post("/{event_id}/player", response_model=Event, dependencies=[Depends(event_guard)])
async def add_player(
    event_id: str,
    body: PlayerAdd,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """The name of a Removed Player answers 409 with who was ``removed``, unless ``as_new``."""
    return await roster.add_player(mongo_client, event_id, body.player_name, body.as_new)


@router.patch("/{event_id}/player/{player_id}", response_model=Event, dependencies=[Depends(event_guard)])
async def rename_player(
    event_id: str,
    player_id: str,
    body: PlayerRename,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await roster.rename_player(mongo_client, event_id, player_id, body.player_name)


@router.put("/{event_id}/player/{player_id}/late", response_model=Event, dependencies=[Depends(event_guard)])
async def set_player_late(
    event_id: str,
    player_id: str,
    body: LateUpdate,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await roster.set_player_late(mongo_client, event_id, player_id, body.late)


@router.post("/{event_id}/player/{player_id}/leave", response_model=Event, dependencies=[Depends(event_guard)])
async def player_leaves(
    event_id: str,
    player_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await roster.player_leaves(mongo_client, event_id, player_id)


@router.post("/{event_id}/player/{player_id}/return", response_model=Event, dependencies=[Depends(event_guard)])
async def return_player(
    event_id: str,
    player_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await roster.return_player(mongo_client, event_id, player_id)


@router.delete("/{event_id}/player/{player_id}", response_model=Event, dependencies=[Depends(event_guard)])
async def remove_player(
    event_id: str,
    player_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await roster.remove_player(mongo_client, event_id, player_id)


@router.put("/{event_id}/type", response_model=Event, dependencies=[Depends(event_guard)])
async def set_event_type(
    event_id: str,
    body: EventTypeUpdate,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await event_stages.set_event_type(mongo_client, event_id, body.event_type)


@router.put("/{event_id}/swiss-config", response_model=Event, dependencies=[Depends(event_guard)])
async def update_swiss_config(
    event_id: str,
    body: SwissConfigUpdate,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await event_stages.update_swiss_config(mongo_client, event_id, body.model_dump(exclude_none=True))


@router.post("/{event_id}/swiss/generate", response_model=list[Match], dependencies=[Depends(event_guard)])
async def generate_swiss_matches(
    event_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    return await event_stages.generate_swiss_matches(mongo_client, event_id, redis_client=redis_client)


@router.post("/{event_id}/swiss/next-round", response_model=list[Match], dependencies=[Depends(event_guard)])
async def pair_next_swiss_round(
    event_id: str,
    force: bool = False,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    """Pair the next swiss round from the results so far. 409 while the current
    round has unfinished matches (unless ``force``), or once all rounds are paired."""
    return await event_stages.pair_next_swiss_round(mongo_client, event_id, force, redis_client=redis_client)


@router.post("/{event_id}/swiss/scores", response_model=list[SwissStanding], dependencies=[Depends(event_guard)])
async def generate_swiss_scores(
    event_id: str,
    force: bool = False,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """409, with how many are ``unfinished``, while a Pool Play Match is (unless ``force``)."""
    return await event_stages.generate_swiss_standings(mongo_client, event_id, force)


@router.get("/{event_id}/standings", response_model=list[SwissStanding], dependencies=[Depends(event_guard), Depends(rate_limit(60))])
async def get_standings(
    event_id: str,
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await event_stages.get_standings(mongo_client, event_id)


@router.post("/{event_id}/bracket/generate", response_model=list[Match], dependencies=[Depends(event_guard)])
async def generate_bracket(
    event_id: str,
    body: BracketGenerate,
    force: bool = False,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    """409, with how many are ``unfinished``, while a Pool Play Match is (unless ``force``)."""
    return await event_stages.generate_bracket(
        mongo_client, event_id, body.rounds_per_match, body.players, body.finals_rounds_per_match, force,
        redis_client=redis_client,
    )


@router.get("/{event_id}/bracket", response_model=list[Match], dependencies=[Depends(event_guard), Depends(rate_limit(60))])
async def get_bracket(
    event_id: str,
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await event_stages.get_bracket(mongo_client, event_id)


@router.get("/{event_id}/board", dependencies=[Depends(rate_limit(60))])
async def get_event_board(
    event_id: str,
    mongo_client: MongoClient = Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    """Public tournament board: each lane's match and who is on deck, plus standings."""
    return await event_board(mongo_client, redis_client, event_id)


@router.post("/{event_id}/lock", response_model=Event, dependencies=[Depends(event_guard)])
async def lock_event(
    event_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    repo = EventRepository(mongo_client)
    existing = await repo.get_event(event_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Event not found")
    result = await repo.lock_event(event_id, current_user)
    if not result:
        logger.warning("Lock attempt on already-locked event %s", event_id)
        raise HTTPException(status_code=423, detail="Event is already locked")
    return result


@router.post("/{event_id}/unlock", response_model=Event, dependencies=[Depends(event_guard)])
async def unlock_event(
    event_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    repo = EventRepository(mongo_client)
    existing = await repo.get_event(event_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Event not found")
    result = await repo.unlock_event(event_id, current_user)
    if not result:
        logger.warning("Unlock attempt failed for event %s — not locked by caller", event_id)
        raise HTTPException(status_code=403, detail="Event is locked by another user")
    return result
