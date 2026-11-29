"""The signed-in venue account's settings and floor (arenas and lanes)."""
from fastapi import APIRouter, Depends, HTTPException

from app.db.mongo import MongoClient
from app.dependencies import get_current_user, get_mongo_client
from app.models.floor import AccountUpdate, ArenaCreate, ArenaUpdate, Floor
from app.repositories.user_repository import UserRepository
from app.services import floors
from app.services.lane_status import tv_idle_minutes

router = APIRouter(tags=["Account"])


async def account_settings(mongo_client: MongoClient, user_id: str) -> dict:
    doc = await UserRepository(mongo_client).get_user_doc(user_id)
    if not doc:
        raise HTTPException(status_code=404, detail="User not found")
    return {
        "user_id": doc["user_id"],
        "user_name": doc["user_name"],
        "venue_name": doc.get("venue_name") or "",
        "tv_idle_minutes": await tv_idle_minutes(mongo_client, user_id),
        "is_admin": bool(doc.get("is_admin")),
    }


async def update_account(mongo_client: MongoClient, user_id: str, body: AccountUpdate) -> dict:
    repo = UserRepository(mongo_client)
    fields: dict = {}
    unset: tuple[str, ...] = ()
    if body.venue_name is not None:
        if body.venue_name.strip():
            fields["venue_name"] = body.venue_name.strip()
        else:
            unset = ("venue_name",)
    if body.tv_idle_minutes is not None:
        fields["tv_idle_minutes"] = body.tv_idle_minutes
    if fields or unset:
        await repo.update_fields(user_id, fields, unset=unset)
    return await account_settings(mongo_client, user_id)


@router.get("/account")
async def get_account(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await account_settings(mongo_client, current_user)


@router.put("/account")
async def put_account(
    body: AccountUpdate,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """Venue name and lane TV timeout."""
    return await update_account(mongo_client, current_user, body)


@router.get("/floor", response_model=Floor)
async def get_floor(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """The caller's arenas and lanes, with each lane's TV link UUID."""
    return await floors.get_floor(mongo_client, current_user)


@router.post("/floor/arenas", response_model=Floor)
async def add_arena(
    body: ArenaCreate,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await floors.add_arena(mongo_client, current_user, body.name, body.color, body.lanes)


@router.patch("/floor/arenas/{arena_id}", response_model=Floor)
async def update_arena(
    arena_id: str,
    body: ArenaUpdate,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await floors.update_arena(mongo_client, current_user, arena_id, body.name, body.color)


@router.delete("/floor/arenas/{arena_id}", response_model=Floor)
async def remove_arena(
    arena_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """Refused (409) while an open group is on the arena."""
    return await floors.remove_arena(mongo_client, current_user, arena_id)


@router.post("/floor/arenas/{arena_id}/lanes", response_model=Floor)
async def add_lane(
    arena_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await floors.add_lane(mongo_client, current_user, arena_id)


@router.delete("/floor/lanes/{lane_id}", response_model=Floor)
async def remove_lane(
    lane_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    return await floors.remove_lane(mongo_client, current_user, lane_id)


@router.post("/floor/lanes/{lane_id}/regenerate", response_model=Floor)
async def regenerate_lane(
    lane_id: str,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """A new TV link for the lane; the old link stops working."""
    await floors.regenerate_lane(mongo_client, current_user, lane_id)
    return await floors.get_floor(mongo_client, current_user)
