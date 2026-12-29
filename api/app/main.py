#!/usr/bin/env python3

import asyncio
import os
import re
import secrets
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from prometheus_fastapi_instrumentator import Instrumentator

from app.admin_origin import admin_origin_middleware
from app.bootstrap.dev_seed import seed_dev_events
from app.bootstrap.initial_admin import ensure_initial_admin
from app.bootstrap.migrate_owners import migrate_owners
from app.bootstrap.migrate_tie_breakers import migrate_tie_breaker_rounds
from app.bootstrap.production_check import check_production_settings
from app.bootstrap.remove_twin_rounds import remove_twin_rounds
from app.db.indexes import ensure_indexes
from app.db.mongo import DB_NAME, MongoClient
from app.db.redis import RedisClient
from app.logger import get_logger, request_id_var
from app.repositories.event_repository import EventRepository
from app.routes.account import router as account_router
from app.routes.admin import AdminLoginRequired, admin_login_redirect
from app.routes.admin import login_router as admin_login_router
from app.routes.admin import router as admin_router
from app.routes.auth import router as auth_router
from app.routes.booking import router as booking_router
from app.routes.checkfront import router as checkfront_router
from app.routes.display import router as display_router
from app.routes.errors import domain_error_handler
from app.routes.event import router as event_router
from app.routes.lane import router as lane_router
from app.routes.match import router as match_router
from app.routes.round import router as round_router
from app.routes.throw import router as throw_router
from app.services.booking_accounts import pollable_accounts
from app.services.booking_pull import pull_account_bookings
from app.services.errors import DomainError
from app.settings import get_settings

logger = get_logger(__name__)

_REQUEST_ID_RE = re.compile(r'^[a-zA-Z0-9\-]{1,64}$')


async def _checkfront_sync_loop(mongo_client: MongoClient) -> None:
    """Pull every venue account's bookings on a fixed interval."""
    interval = get_settings().checkfront_sync_interval_seconds
    if interval <= 0:
        logger.info(
            "Checkfront background sync disabled (CHECKFRONT_SYNC_INTERVAL_SECONDS=%s)",
            interval,
        )
        return

    logger.info("Checkfront background sync enabled every %s seconds", interval)

    while True:
        try:
            accounts = await pollable_accounts(mongo_client)
        except Exception:
            logger.exception("Could not load Checkfront accounts")
            accounts = []
        for account in accounts:
            try:
                await pull_account_bookings(EventRepository(mongo_client), account)
            except Exception:
                logger.exception("Background booking sync failed for %s", account.owner)
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logger.info("Starting up")
    # Before anything reaches a database
    check_production_settings(get_settings())
    client = MongoClient()
    app.state.mongo_client = client
    redis = RedisClient()
    app.state.redis_client = redis
    # Plain-text sign-up tokens from before Invites
    await client.drop_collection(DB_NAME, "registration_tokens")
    # Before the indexes: twin Rounds would keep the unique Round index from being built
    await remove_twin_rounds(client)
    await ensure_indexes(client)
    await ensure_initial_admin(client)
    await migrate_owners(client)
    await migrate_tie_breaker_rounds(client)
    # Development only: fresh mock events for the initial admin
    try:
        await seed_dev_events(client, redis)
    except Exception:
        logger.exception("Could not create the development mock events")
    sync_task = asyncio.create_task(_checkfront_sync_loop(client))
    logger.info("Startup complete")
    yield
    sync_task.cancel()
    try:
        await sync_task
    except asyncio.CancelledError:
        pass
    logger.info("Shutting down")
    await client.close()
    await redis.close()
    logger.info("Shutdown complete")


_settings = get_settings()
_is_production = _settings.is_production

app = FastAPI(
    title=f"{_settings.app_name} {int(time.time())}",
    docs_url=None if _is_production else "/",
    redoc_url=None if _is_production else "/redoc",
    # The list of every endpoint, which the docs pages are built from
    openapi_url=None if _is_production else "/openapi.json",
    version="1",
    contact={
        "email": "hello@tapnswitch.com",
    },
    license_info={
        "name": "AGPLv3",
        "url": "https://github.com/rkostyn/TapNSwitch/blob/main/LICENSE",
    },
    lifespan=lifespan,
    swagger_ui_parameters = {
        "syntaxHighlight": {
            "theme": "obsidian"
        }
    }
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_settings.allowed_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "static")), name="static")

_metrics_bearer = HTTPBearer(auto_error=False)


def _require_metrics_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(_metrics_bearer),
) -> None:
    given = credentials.credentials if credentials else ""
    if not secrets.compare_digest(given.encode(), _settings.metrics_token.encode()):
        raise HTTPException(status_code=401, detail="Metrics token required", headers={"WWW-Authenticate": "Bearer"})


# Off unless a token is set: metrics name every route
if _settings.metrics_token:
    Instrumentator().instrument(app).expose(
        app, include_in_schema=False, dependencies=[Depends(_require_metrics_token)],
    )


# Before the two below, so that a refusal gets their headers too
app.middleware("http")(admin_origin_middleware)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if _is_production:
        response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    return response


@app.middleware("http")
async def correlation_id_middleware(request: Request, call_next):
    raw_id = request.headers.get("X-Request-ID", "")
    request_id = raw_id if _REQUEST_ID_RE.match(raw_id) else str(uuid.uuid4())
    token = request_id_var.set(request_id)
    try:
        response = await call_next(request)
    finally:
        request_id_var.reset(token)
    response.headers["X-Request-ID"] = request_id
    return response


@app.get("/startup-check", include_in_schema=False)
async def startup_check():
    return {"message": "ok"}


# The MongoDB driver looks for a server for 30 seconds before a ping fails
PING_TIMEOUT_SECONDS = 3


async def _answers_ping(database: MongoClient | RedisClient) -> bool:
    try:
        async with asyncio.timeout(PING_TIMEOUT_SECONDS):
            return await database.ping()
    except TimeoutError:
        logger.error("%s ping timed out", type(database).__name__)
        return False


@app.get("/healthz", include_in_schema=False)
async def healthz(request: Request):
    logger.debug("Health check requested")
    if not await _answers_ping(request.app.state.mongo_client):
        raise HTTPException(status_code=503, detail="MongoDB unavailable")
    if not await _answers_ping(request.app.state.redis_client):
        raise HTTPException(status_code=503, detail="Redis unavailable")
    return {"message": "ok"}


app.add_exception_handler(DomainError, domain_error_handler)
app.add_exception_handler(AdminLoginRequired, admin_login_redirect)

app.include_router(auth_router)
app.include_router(account_router)
app.include_router(throw_router)
app.include_router(round_router)
app.include_router(match_router)
app.include_router(event_router)
app.include_router(checkfront_router)
app.include_router(booking_router)
app.include_router(lane_router)
app.include_router(display_router)
app.include_router(admin_login_router)
app.include_router(admin_router)