
import base64
import binascii
import hashlib

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.db.mongo import MongoClient
from app.db.redis import RedisClient
from app.dependencies import (
    bearer_scheme,
    create_access_token,
    get_current_user,
    get_mongo_client,
    get_redis_client,
    limit_sign_ins,
    rate_limit,
    replace_access_token,
    verify_sign_in,
)
from app.logger import get_logger
from app.models.auth import LoginRequest, RegisterRequest, RegisterResponse, TokenResponse
from app.models.user import User, UserCreate
from app.repositories.invite_repository import InviteRepository
from app.repositories.user_repository import UserRepository

logger = get_logger(__name__)


router = APIRouter(
    prefix="/auth",
    tags=["Auth"],
)

# Tokens are valid for one week; clients silently refresh once they pass 12 hours
TOKEN_TTL_SECONDS = 604800

@router.post("/register", response_model=RegisterResponse, dependencies=[Depends(rate_limit(5, 60))])
async def register(body: RegisterRequest = Body(...), mongo_client: MongoClient = Depends(get_mongo_client)):
    """Create a User from an Invite, which works once."""
    logger.info("Register attempt")
    invites = InviteRepository(mongo_client)
    users = UserRepository(mongo_client)
    # Claimed before the User is created, so two registrations at once can't share it
    invite = await invites.claim(body.invite)
    if not invite or not await users.is_active_admin(invite["created_by"]):
        logger.warning("Registration refused: unknown, used or expired Invite, or its creator is no longer an Admin")
        raise HTTPException(
            status_code=400,
            detail="This Invite is not valid: it has expired or was already used. Ask for a new Invite.",
        )
    try:
        user = await users.create_user(
            UserCreate(user_name=body.username, email=body.email, password=body.password)
        )
    except Exception as e:
        # No User came of it, so the Invite can be tried again
        await invites.restore(invite)
        logger.warning("Registration failed: %s", e)
        if isinstance(e, ValueError):
            raise HTTPException(status_code=400, detail=str(e)) from e
        raise
    logger.info("User registered successfully")
    return RegisterResponse(user_id=user.user_id, username=user.user_name, email=user.email)


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(rate_limit(10, 60))])
async def login(body: LoginRequest, mongo_client: MongoClient = Depends(get_mongo_client), redis_client: RedisClient = Depends(get_redis_client)):
    """
    The body of the request should contain your username and password, base64 encoded together. For example: "username:password | base64"
    """
    try:
        decoded = base64.b64decode(body.credentials).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        logger.warning("Login attempt with malformed base64 credentials")
        raise HTTPException(status_code=400, detail="Invalid base64 credentials") from None

    if ":" not in decoded:
        logger.warning("Login attempt with missing credentials separator")
        raise HTTPException(status_code=400, detail="Credentials must be user:pass")

    username, password = decoded.split(":", 1)
    logger.info("Login attempt")
    await limit_sign_ins(username, redis_client)
    signed_in = await verify_sign_in(username, password, mongo_client, redis_client)
    if not signed_in:
        logger.warning("Failed login attempt")
        raise HTTPException(status_code=401, detail="Invalid username or password")

    user_id, epoch = signed_in
    token = await create_access_token(user_id, epoch, redis_client, TOKEN_TTL_SECONDS)
    logger.info("Login successful")
    return TokenResponse(access_token=token, expires_in=TOKEN_TTL_SECONDS)


@router.post("/refresh", response_model=TokenResponse, dependencies=[Depends(rate_limit(10, 60))])
async def refresh(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    current_user: str = Depends(get_current_user),
    redis_client: RedisClient = Depends(get_redis_client),
):
    """
    Issue a fresh token in place of the presented one, which keeps working for
    another 60 seconds so a lost reply or an in-flight request is not cut off.
    """
    token = await replace_access_token(credentials.credentials, current_user, redis_client, TOKEN_TTL_SECONDS)
    if token is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    logger.info("Token refreshed for %s", current_user)
    return TokenResponse(access_token=token, expires_in=TOKEN_TTL_SECONDS)


@router.post("/logout")
async def logout(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    redis_client: RedisClient = Depends(get_redis_client),
):
    await redis_client.delete(f"auth:token:{hashlib.sha256(credentials.credentials.encode()).hexdigest()}")
    logger.info("User logged out")
    return {"message": "ok"}


@router.get("/user", response_model=User)
async def get_user(
    current_user: str = Depends(get_current_user),
    mongo_client: MongoClient = Depends(get_mongo_client),
):
    """
    Retrieve information about the currently authenticated user
    """
    repo = UserRepository(mongo_client)
    user = await repo.get_user_by_id(current_user)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user