import base64
import binascii
import functools
import secrets
import string
from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError

from app.db.mongo import DB_NAME
from app.db.redis import RedisClient
from app.dependencies import (
    ADMIN_TOKEN_PREFIX,
    TooManyRequests,
    create_access_token,
    forget_token,
    get_mongo_client,
    get_redis_client,
    limit_sign_ins,
    rate_limit,
    revoke_user_tokens,
    token_user,
    verify_sign_in,
)
from app.integrations.booking_feed import BookingFeedError
from app.integrations.checkfront.client import CheckfrontApiError
from app.integrations.tripworks.client import TripworksApiError
from app.logger import get_logger
from app.models.event import EventCreate
from app.models.floor import AccountUpdate, BookingSettings
from app.models.match import MatchCreate
from app.models.round import RoundCreate
from app.models.ruleset import DEFAULT_RULESET
from app.models.throw import ThrowSubmit
from app.models.user import UserDelete
from app.repositories.event_repository import EventRepository
from app.repositories.invite_repository import INVITE_LIFETIME, InviteRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.round_repository import RoundRepository
from app.repositories.throw_repository import ThrowRepository
from app.repositories.user_repository import UserRepository
from app.routes.account import update_account
from app.services import booking_accounts, cascade, checkfront_accounts
from app.services.floors import delete_floor, get_floor, regenerate_lane
from app.services.lane_status import tv_idle_minutes
from app.services.match_guards import require_valid_throw
from app.settings import get_settings
from app.templates import templates

logger = get_logger(__name__)

_COOKIE_NAME = "admin_session"


async def _get_admin_user(request: Request, redis_client: RedisClient, mongo_client) -> str | None:
    """The signed-in Admin's user id. The User is looked up on every request, so
    one who is demoted, disabled or gone is out of the admin panel at once."""
    token = request.cookies.get(_COOKIE_NAME)
    if not token:
        return None
    user = await token_user(token, redis_client, mongo_client, key_prefix=ADMIN_TOKEN_PREFIX)
    return user["user_id"] if user and user.get("is_admin") else None


class AdminLoginRequired(Exception):
    """Raised by ``require_admin_page``; answered with a redirect to the login page."""


async def admin_login_redirect(request: Request, exc: AdminLoginRequired) -> RedirectResponse:
    return RedirectResponse(url="/admin/login", status_code=302)


async def require_admin_page(
    request: Request,
    redis_client: RedisClient = Depends(get_redis_client),
    mongo_client=Depends(get_mongo_client),
) -> str:
    """Admin user for HTML pages; unauthenticated visitors go to the login page."""
    user = await _get_admin_user(request, redis_client, mongo_client)
    if not user:
        raise AdminLoginRequired()
    return user


async def require_admin_api(
    request: Request,
    redis_client: RedisClient = Depends(get_redis_client),
    mongo_client=Depends(get_mongo_client),
) -> str:
    """Admin user for JSON endpoints; unauthenticated callers get 401."""
    user = await _get_admin_user(request, redis_client, mongo_client)
    if not user:
        raise HTTPException(status_code=401, detail="Unauthorized")
    return user


# Login routes — no auth dependency
login_router = APIRouter(
    prefix="/admin",
    tags=["Admin"],
    default_response_class=HTMLResponse,
    include_in_schema=False,
)

router = APIRouter(
    prefix="/admin",
    tags=["Admin"],
    default_response_class=HTMLResponse,
    include_in_schema=False,
)


@login_router.get("/login")
async def get_login(request: Request):
    return templates.TemplateResponse(request=request, name="admin/login.html")


def _login_error(request: Request, error: str, status_code: int = 200):
    return templates.TemplateResponse(
        request=request, name="admin/login.html", context={"error": error}, status_code=status_code,
    )


_sign_in_ip_limit = rate_limit(10, 60)


@login_router.post("/login")
async def post_login(
    request: Request,
    credentials: str = Form(...),
    mongo_client=Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    try:
        await _sign_in_ip_limit(request)
        return await _sign_in(request, credentials, mongo_client, redis_client)
    except TooManyRequests:
        # The form was posted by a browser, so answer with the page, not JSON
        return _login_error(request, "Too many sign-in attempts. Wait a minute and try again.", 429)


async def _sign_in(request: Request, credentials: str, mongo_client, redis_client: RedisClient):
    try:
        decoded = base64.b64decode(credentials).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return _login_error(request, "Invalid credentials")

    if ":" not in decoded:
        return _login_error(request, "Invalid credentials")

    username, password = decoded.split(":", 1)
    await limit_sign_ins(username, redis_client)
    signed_in = await verify_sign_in(username, password, mongo_client, redis_client)
    if not signed_in:
        logger.warning("Failed admin login attempt")
        return _login_error(request, "Invalid username or password")

    user_id, epoch = signed_in
    if not await UserRepository(mongo_client).is_active_admin(user_id):
        logger.warning("Non-admin user attempted admin login: %s", username)
        return _login_error(request, "Invalid username or password")

    token = await create_access_token(user_id, epoch, redis_client, expires_seconds=3600, key_prefix=ADMIN_TOKEN_PREFIX)
    logger.info("Admin login successful for %s", username)
    response = RedirectResponse(url="/admin/", status_code=302)
    response.set_cookie(_COOKIE_NAME, token, httponly=True, samesite="strict", secure=True)
    return response


@router.get("/logout")
async def get_logout(request: Request, redis_client: RedisClient = Depends(get_redis_client)):
    token = request.cookies.get(_COOKIE_NAME)
    if token:
        await forget_token(token, redis_client, key_prefix=ADMIN_TOKEN_PREFIX)
    response = RedirectResponse(url="/admin/login", status_code=302)
    response.delete_cookie(_COOKIE_NAME)
    return response


@router.get("/")
async def get_admin(request: Request, _: str = Depends(require_admin_page)):
    return templates.TemplateResponse(request=request, name="admin/index.html")


_COLLECTION_ID_FIELD = {
    "events": "event_id",
    "matches": "match_id",
    "rounds": "round_id",
    "throws": "throw_id",
    "users": "user_id",
}


_PATCH_ALLOWLIST: dict[str, set[str]] = {
    "events":  {"event_name", "start_timestamp", "is_locked", "locked_by", "locked_at", "is_finished", "finished_at"},
    "matches": {"event_id", "player_1_id", "player_2_id", "sequence", "is_locked", "locked_by", "locked_at", "is_finished", "finished_at"},
    "rounds":  {"match_id", "player_1_id", "player_2_id", "sequence"},
    "throws":  {"match_id", "round_id", "player_id", "event_id", "points", "clutch_called", "is_drop", "timestamp"},
    # user_name is not editable: events and lanes belong to it
    # Events, floors and tokens refer to users by id, so the name can change
    "users":   {"user_name", "email", "venue_name"},
}

_REPO_DELETE = {
    "events":  lambda mc: functools.partial(cascade.delete_event, mc),
    "matches": lambda mc: functools.partial(cascade.delete_match, mc),
    "rounds":  lambda mc: RoundRepository(mc).delete_round,
    "throws":  lambda mc: ThrowRepository(mc).delete_throw,
}


@router.get("/users/create")
async def get_create_user(request: Request, _: str = Depends(require_admin_page)):
    return templates.TemplateResponse(request=request, name="admin/create_user.html")


@router.post("/users/create")
async def post_create_user(
    request: Request,
    _: str = Depends(require_admin_page),
    user_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(""),
    is_admin: str = Form("false"),
    mongo_client=Depends(get_mongo_client),
):
    generated_password = None
    if not password:
        alphabet = string.ascii_letters + string.digits + "!@#$%^&*"
        generated_password = "".join(secrets.choice(alphabet) for _ in range(16))
        password = generated_password

    repo = UserRepository(mongo_client)
    try:
        await repo.create_user_admin(user_name.strip(), email.strip(), password, is_admin=(is_admin == "true"))
    except ValueError as e:
        return templates.TemplateResponse(
            request=request,
            name="admin/create_user.html",
            context={"error": str(e), "user_name": user_name, "email": email},
        )

    if generated_password:
        return templates.TemplateResponse(
            request=request,
            name="admin/create_user.html",
            context={"generated_password": generated_password, "created_user_name": user_name.strip()},
        )

    return RedirectResponse(url="/admin/", status_code=302)


@router.get("/invites/create")
async def get_create_invite(request: Request, _: str = Depends(require_admin_page)):
    return templates.TemplateResponse(
        request=request, name="admin/create_invite.html", context={"lifetime_days": INVITE_LIFETIME.days},
    )


@router.post("/invites/create")
async def post_create_invite(
    request: Request,
    admin_user: str = Depends(require_admin_page),
    mongo_client=Depends(get_mongo_client),
):
    """Create an Invite and show its link, the only time it can be seen."""
    token = await InviteRepository(mongo_client).create(admin_user)
    return templates.TemplateResponse(
        request=request,
        name="admin/create_invite.html",
        context={"lifetime_days": INVITE_LIFETIME.days, "invite_url": _app_link(f"/invite/{token}")},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/events/create")
async def get_create_event(request: Request, _: str = Depends(require_admin_page)):
    return templates.TemplateResponse(request=request, name="admin/create_event.html")


@router.post("/events/create")
async def post_create_event(
    request: Request,
    admin_user: str = Depends(require_admin_page),
    event_name: str = Form(...),
    players: str = Form(...),
    start_timestamp: str = Form(""),
    mongo_client=Depends(get_mongo_client),
):
    ts = None
    if start_timestamp:
        try:
            ts = datetime.fromisoformat(start_timestamp)
        except ValueError:
            return templates.TemplateResponse(
                request=request,
                name="admin/create_event.html",
                context={"error": "Invalid timestamp format"},
            )

    player_list = [p.strip() for p in players.split(",") if p.strip()]
    repo = EventRepository(mongo_client)
    await repo.create_event(EventCreate(event_name=event_name.strip(), players=player_list, start_timestamp=ts), admin_user)
    return RedirectResponse(url="/admin/", status_code=302)


@router.post("/create/event")
async def admin_create_event(
    body: EventCreate,
    admin_user: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
):
    event = await EventRepository(mongo_client).create_event(body, admin_user)
    return JSONResponse(status_code=200, content={"event_id": event.event_id})


@router.post("/create/match")
async def admin_create_match(
    body: MatchCreate,
    _: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
):
    event = await EventRepository(mongo_client).get_event(body.event_id) if body.event_id else None
    match = await MatchRepository(mongo_client).create_match(body, event=event)
    return JSONResponse(status_code=200, content={"match_id": match.match_id})


@router.post("/create/round")
async def admin_create_round(
    body: RoundCreate,
    _: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
):
    round_ = await RoundRepository(mongo_client).create_round(body)
    return JSONResponse(status_code=200, content={"round_id": round_.round_id})


@router.post("/create/throw")
async def admin_create_throw(
    body: ThrowSubmit,
    _: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
):
    if body.tie_breaker_attempt is not None:
        return JSONResponse(status_code=422, content={"detail": "Score Tie Breaker Throws on the scoring screen"})
    match = await MatchRepository(mongo_client).get_match(body.match_id)
    ruleset = match.ruleset if match else DEFAULT_RULESET
    require_valid_throw(ruleset, body)
    if match and match.event_id and match.match_type == "swiss":
        await EventRepository(mongo_client).lock_players(match.event_id)
    result = await ThrowRepository(mongo_client).submit_throw(body)
    if result:
        return JSONResponse(status_code=200, content={"throw_id": result["throw_id"]})
    return JSONResponse(status_code=500, content={"detail": "Failed to submit throw"})


async def _stored_doc(mongo_client, collection: str, doc_id: str) -> dict | None:
    """The document as stored; a User's comes without its password hash."""
    if collection == "users":
        return await UserRepository(mongo_client).get_user_doc(doc_id)
    db_collection = await mongo_client.get_collection(DB_NAME, collection)
    return await db_collection.find_one({_COLLECTION_ID_FIELD[collection]: doc_id}, {"_id": 0})


@router.patch("/{collection}/{doc_id}")
async def patch_admin_doc(
    request: Request,
    collection: str,
    doc_id: str,
    _: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
):
    if collection not in _COLLECTION_ID_FIELD:
        return JSONResponse(status_code=404, content={"detail": "Unknown collection"})

    body = await request.json()
    id_field = _COLLECTION_ID_FIELD[collection]
    body = {k: v for k, v in body.items() if k in _PATCH_ALLOWLIST[collection]}

    if not body:
        return JSONResponse(status_code=400, content={"detail": "No fields to update"})

    existing = await _stored_doc(mongo_client, collection, doc_id)
    if not existing:
        return JSONResponse(status_code=404, content={"detail": "Document not found"})
    if collection == "users" and "user_name" in body:
        name = str(body["user_name"] or "").strip()
        clash = await UserRepository(mongo_client).get_user_doc_by_name(name)
        if not name or (clash and clash["user_id"] != doc_id):
            return JSONResponse(status_code=409, content={"detail": "That user name is taken"})
        body["user_name"] = name

    # Coerce ISO strings back to datetime for fields that were originally datetimes
    for key, value in body.items():
        if key in existing and isinstance(existing[key], datetime) and isinstance(value, str):
            try:
                body[key] = datetime.fromisoformat(value)
            except ValueError:
                pass

    db_collection = await mongo_client.get_collection(DB_NAME, collection)
    try:
        result = await db_collection.update_one({id_field: doc_id}, {"$set": body})
    except DuplicateKeyError:
        # Say, a closed Event put back into play on an Arena another Event has now
        return JSONResponse(status_code=409, content={"detail": "Another document already has one of these values"})
    if result.matched_count == 0:
        return JSONResponse(status_code=404, content={"detail": "Document not found"})
    return JSONResponse(status_code=200, content={"updated": result.modified_count})


@router.delete("/{collection}/{doc_id}", status_code=204)
async def delete_admin_doc(
    collection: str,
    doc_id: str,
    admin_user: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    if collection == "users":
        if doc_id == admin_user:
            raise HTTPException(status_code=409, detail="You cannot delete your own User")
        if not await _delete_user(mongo_client, redis_client, doc_id):
            return JSONResponse(status_code=404, content={"detail": "User not found"})
        return
    if collection not in _REPO_DELETE:
        return JSONResponse(status_code=404, content={"detail": "Unknown collection"})

    deleted = await _REPO_DELETE[collection](mongo_client)(doc_id)

    if not deleted:
        return JSONResponse(status_code=404, content={"detail": "Document not found"})


@router.get("/{collection}/{doc_id}")
async def get_admin_detail(
    request: Request,
    collection: str,
    doc_id: str,
    _: str = Depends(require_admin_page),
    mongo_client=Depends(get_mongo_client),
):
    if collection not in _COLLECTION_ID_FIELD:
        return templates.TemplateResponse(
            request=request,
            name="admin/detail.html",
            context={"error": f"Unknown collection: {collection}"},
            status_code=404,
        )

    id_field = _COLLECTION_ID_FIELD[collection]
    doc = await _stored_doc(mongo_client, collection, doc_id)

    if not doc:
        return templates.TemplateResponse(
            request=request,
            name="admin/detail.html",
            context={"error": f"Document not found in {collection}"},
            status_code=404,
        )

    context = {"collection": collection, "doc_id": doc_id, "id_field": id_field}
    if collection == "users":
        context["user_admin"] = await _user_admin_context(mongo_client, doc)
        # Booking credentials are summarised by the user controls, never shown raw
        doc = {k: v for k, v in doc.items() if k not in ("checkfront", "booking")}

    context["doc"] = doc
    context["doc_js"] = {k: v.isoformat() if isinstance(v, datetime) else v for k, v in doc.items()}
    return templates.TemplateResponse(request=request, name="admin/detail.html", context=context)


# ---------------------------------------------------------------------------
# User (venue account) controls
# ---------------------------------------------------------------------------

async def _delete_user(mongo_client, redis_client: RedisClient, user_id: str) -> bool:
    """Delete a User with everything they own. False if the User is unknown.

    They are locked out first and go last: nothing new can be made meanwhile,
    and if a step fails the User is still there to delete again."""
    repo = UserRepository(mongo_client)
    doc = await repo.get_user_doc(user_id)
    if not doc:
        return False
    await repo.update_fields(user_id, {"disabled": True})
    await revoke_user_tokens(user_id, redis_client)
    await cascade.delete_owned_by(mongo_client, user_id)
    await delete_floor(mongo_client, user_id)
    return await repo.delete_user(UserDelete(user_id=user_id, user_name=doc["user_name"], email=doc.get("email") or ""))


def _app_link(path: str) -> str:
    base = get_settings().app_url.rstrip("/")
    return f"{base}/#{path}" if base else f"/#{path}"


async def _user_admin_context(mongo_client, user_doc: dict) -> dict:
    """The user controls' values, from the User's stored document ``user_doc``."""
    repo = UserRepository(mongo_client)
    user_id = user_doc["user_id"]
    floor = await get_floor(mongo_client, user_id)
    links = [
        {"lane_id": lane.lane_id, "lane_uuid": lane.lane_uuid, "label": f"{arena.name} · {lane.label}"}
        for arena in floor.arenas for lane in arena.lanes
    ]
    return {
        "user_name": user_doc["user_name"],
        "venue_name": user_doc.get("venue_name") or "",
        "is_admin": bool(user_doc.get("is_admin")),
        "disabled": bool(user_doc.get("disabled")),
        "tv_idle_minutes": await tv_idle_minutes(mongo_client, user_id),
        "checkfront": checkfront_accounts.summary(user_doc),
        "booking": booking_accounts.summary(user_doc),
        "webhook_path": f"/integrations/checkfront/webhook/{user_id}",
        "lanes": [{**link, "url": _app_link(f"/tv/{link['lane_uuid']}")} for link in links],
        "is_last_admin": bool(user_doc.get("is_admin")) and await repo.count_active_admins() <= 1,
        "secrets_key_set": bool(get_settings().secrets_key),
    }


async def _user_doc_or_404(mongo_client, user_id: str) -> dict:
    doc = await UserRepository(mongo_client).get_user_doc(user_id)
    if not doc:
        raise HTTPException(status_code=404, detail="User not found")
    return doc


class PasswordSet(BaseModel):
    password: str = Field(min_length=8, max_length=256)


class FlagsSet(BaseModel):
    is_admin: bool | None = None
    disabled: bool | None = None


class VenueSet(BaseModel):
    venue_name: str = Field(max_length=128)
    tv_idle_minutes: int | None = Field(default=None, ge=0, le=1440)


class CheckfrontSet(BaseModel):
    api_url: str = Field(default="", max_length=512)
    api_key: str = Field(default="", max_length=256)
    api_secret: str = Field(default="", max_length=256)
    player_field_keys: str = Field(default="", max_length=512)
    new_webhook_key: bool = False


@router.post("/users/{user_id}/password", response_class=JSONResponse)
async def admin_set_password(
    user_id: str,
    body: PasswordSet,
    _: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    doc = await _user_doc_or_404(mongo_client, user_id)
    await UserRepository(mongo_client).set_password(user_id, body.password)
    # A new password ends the sessions signed in with the old one
    await revoke_user_tokens(user_id, redis_client)
    logger.info("Admin set the password for %s", doc["user_name"])
    return {"ok": True}


@router.post("/users/{user_id}/flags", response_class=JSONResponse)
async def admin_set_flags(
    user_id: str,
    body: FlagsSet,
    admin_user: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    repo = UserRepository(mongo_client)
    doc = await _user_doc_or_404(mongo_client, user_id)
    losing_admin = doc.get("is_admin") and not doc.get("disabled") and (body.is_admin is False or body.disabled is True)
    if losing_admin and user_id == admin_user:
        raise HTTPException(status_code=409, detail="You cannot remove your own admin access")
    if losing_admin and await repo.count_active_admins() <= 1:
        raise HTTPException(status_code=409, detail="This is the last admin")
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if fields:
        await repo.update_fields(user_id, fields)
    # Also on losing admin, so making them an Admin again can't revive an old admin session
    if body.disabled or (doc.get("is_admin") and body.is_admin is False):
        await revoke_user_tokens(user_id, redis_client)
    logger.info("Admin %s set %s on %s", admin_user, fields, doc["user_name"])
    return {"ok": True}


@router.post("/users/{user_id}/signout", response_class=JSONResponse)
async def admin_sign_out_everywhere(
    user_id: str,
    _: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
    redis_client: RedisClient = Depends(get_redis_client),
):
    await _user_doc_or_404(mongo_client, user_id)
    await revoke_user_tokens(user_id, redis_client)
    return {"ok": True}


@router.post("/users/{user_id}/venue", response_class=JSONResponse)
async def admin_set_venue(
    user_id: str,
    body: VenueSet,
    _: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
):
    await _user_doc_or_404(mongo_client, user_id)
    await update_account(mongo_client, user_id, AccountUpdate(**body.model_dump()))
    return {"ok": True}


@router.put("/users/{user_id}/checkfront", response_class=JSONResponse)
async def admin_set_checkfront(
    user_id: str,
    body: CheckfrontSet,
    _: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
):
    """Store the Venue's Checkfront credentials. A field left out, or a blank key
    or secret, keeps the stored one. A webhook key is generated the first time (or on request) and
    returned once."""
    return await checkfront_accounts.save(mongo_client, user_id, body.model_dump(exclude_unset=True))


@router.delete("/users/{user_id}/checkfront", response_class=JSONResponse)
async def admin_clear_checkfront(
    user_id: str,
    _: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
):
    await checkfront_accounts.clear(mongo_client, user_id)
    return {"ok": True}


@router.post("/users/{user_id}/checkfront/test", response_class=JSONResponse)
async def admin_test_checkfront(
    user_id: str,
    _: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
):
    """Try the stored credentials by listing today's bookings."""
    try:
        count = await checkfront_accounts.test_connection(mongo_client, user_id)
    except CheckfrontApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"ok": True, "bookings_today": count}


@router.put("/users/{user_id}/booking", response_class=JSONResponse)
async def admin_set_booking(
    user_id: str,
    body: BookingSettings,
    _: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
):
    """Store the Venue's booking system name and API details. A field left out, or
    a blank key or secret, keeps the stored one."""
    await _user_doc_or_404(mongo_client, user_id)
    return await booking_accounts.save(mongo_client, user_id, body.model_dump(exclude_unset=True))


@router.delete("/users/{user_id}/booking", response_class=JSONResponse)
async def admin_clear_booking(
    user_id: str,
    _: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
):
    await booking_accounts.clear(mongo_client, user_id)
    return {"ok": True}


@router.post("/users/{user_id}/booking/test", response_class=JSONResponse)
async def admin_test_booking(
    user_id: str,
    _: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
):
    try:
        count = await booking_accounts.test_connection(mongo_client, user_id)
    except (CheckfrontApiError, TripworksApiError, BookingFeedError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"ok": True, "bookings_today": count}


@router.post("/users/{user_id}/lanes/{lane_id}/regenerate", response_class=JSONResponse)
async def admin_regenerate_lane(
    user_id: str,
    lane_id: str,
    _: str = Depends(require_admin_api),
    mongo_client=Depends(get_mongo_client),
):
    """Give a lane a new TV link; the old link stops working."""
    await _user_doc_or_404(mongo_client, user_id)
    lane_uuid = await regenerate_lane(mongo_client, user_id, lane_id)
    return {"lane_uuid": lane_uuid, "url": _app_link(f"/tv/{lane_uuid}")}