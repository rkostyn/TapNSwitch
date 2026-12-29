"""The signed-in venue account's settings and floor (arenas and lanes)."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.db.mongo import DB_NAME, MongoClient
from app.db.redis import RedisClient
from app.dependencies import (
    bearer_scheme,
    create_access_token,
    get_current_user,
    get_mongo_client,
    get_redis_client,
    rate_limit,
    revoke_user_tokens,
    token_epoch,
)
from app.integrations.booking_feed import BookingFeedError
from app.integrations.checkfront.client import CheckfrontApiError
from app.integrations.tripworks.client import TripworksApiError
from app.models.auth import TokenResponse
from app.models.floor import (
    AccountUpdate,
    ArenaCreate,
    ArenaUpdate,
    BookingSettings,
    CheckfrontSettings,
    Floor,
    PasswordChange,
)
from app.models.ruleset import ruleset_or_default
from app.repositories.user_repository import UserRepository
from app.routes.auth import TOKEN_TTL_SECONDS
from app.services import booking_accounts, checkfront_accounts, floors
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
        "default_ruleset": ruleset_or_default(doc.get("default_ruleset")),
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
    if body.default_ruleset is not None:
        fields["default_ruleset"] = body.default_ruleset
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
    """Venue name, lane TV timeout and default Ruleset."""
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


# ---------------------------------------------------------------------------
# The account's own Checkfront credentials
# ---------------------------------------------------------------------------

async def _checkfront_summary(mongo_client: MongoClient, user_id: str) -> dict:
    collection = await mongo_client.get_collection(DB_NAME, "users")
    doc = await collection.find_one({"user_id": user_id}, {"_id": 0, "password_hash": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="User not found")
    return {
        **checkfront_accounts.summary(doc),
        # The API path; the app puts the API's address in front of it
        "webhook_path": f"/integrations/checkfront/webhook/{user_id}",
    }


@router.get("/account/checkfront")
async def get_checkfront(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """The User's Checkfront settings, without its API key, secret or webhook key."""
    return await _checkfront_summary(mongo_client, current_user)


@router.put("/account/checkfront")
async def put_checkfront(
    body: CheckfrontSettings,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """Store the User's credentials. A field left out, or a blank key or secret,
    keeps the stored one. A webhook key is made the first time, or on request, and returned only then."""
    created = await checkfront_accounts.save(mongo_client, current_user, body.model_dump(exclude_unset=True))
    return {**await _checkfront_summary(mongo_client, current_user), **created}


@router.delete("/account/checkfront")
async def delete_checkfront(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    await checkfront_accounts.clear(mongo_client, current_user)
    return await _checkfront_summary(mongo_client, current_user)


@router.post("/account/checkfront/test")
async def test_checkfront(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """Try the stored credentials by listing today's bookings."""
    try:
        count = await checkfront_accounts.test_connection(mongo_client, current_user)
    except CheckfrontApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"ok": True, "bookings_today": count}


# ---------------------------------------------------------------------------
# The User's booking system (Checkfront, TripWorks, or a name to keep)
# ---------------------------------------------------------------------------

async def _booking_summary(mongo_client: MongoClient, user_id: str) -> dict:
    collection = await mongo_client.get_collection(DB_NAME, "users")
    doc = await collection.find_one({"user_id": user_id}, {"_id": 0, "password_hash": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="User not found")
    return {
        **booking_accounts.summary(doc),
        "webhook_path": f"/integrations/checkfront/webhook/{user_id}",
    }


@router.get("/account/booking")
async def get_booking(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """The User's booking system and API details, without its API key or secret."""
    return await _booking_summary(mongo_client, current_user)


@router.put("/account/booking")
async def put_booking(
    body: BookingSettings,
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """Store the system name and credentials. A field left out, or a blank key or
    secret, keeps the stored one."""
    created = await booking_accounts.save(mongo_client, current_user, body.model_dump(exclude_unset=True))
    return {**await _booking_summary(mongo_client, current_user), **created}


@router.delete("/account/booking")
async def delete_booking(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    await booking_accounts.clear(mongo_client, current_user)
    return await _booking_summary(mongo_client, current_user)


@router.post("/account/booking/test")
async def test_booking(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """Try the stored credentials against today's bookings."""
    try:
        count = await booking_accounts.test_connection(mongo_client, current_user)
    except (CheckfrontApiError, TripworksApiError, BookingFeedError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"ok": True, "bookings_today": count}


# ---------------------------------------------------------------------------
# The account's own password
# ---------------------------------------------------------------------------

@router.put("/account/password", response_model=TokenResponse, dependencies=[Depends(rate_limit(10, 60))])
async def change_password(
    body: PasswordChange,
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    """Change the caller's password. The current one must match (403). Every
    other device is signed out; the reply is a fresh token for this one."""
    epoch = await token_epoch(credentials.credentials, redis_client)
    if epoch is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    if not await UserRepository(mongo_client).change_password(current_user, body.current_password, body.new_password):
        raise HTTPException(status_code=403, detail="The current password is wrong")
    await revoke_user_tokens(current_user, redis_client)
    # Good after this change's own sign-out, but not after another one meanwhile
    token = await create_access_token(current_user, epoch + 1, redis_client, TOKEN_TTL_SECONDS)
    return TokenResponse(access_token=token, expires_in=TOKEN_TTL_SECONDS)
