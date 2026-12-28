import hashlib
import secrets

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.client_ip import client_ip
from app.db.mongo import MongoClient
from app.db.redis import RedisClient
from app.logger import get_logger
from app.token_hash import token_hash

logger = get_logger(__name__)

bearer_scheme = HTTPBearer()


def get_mongo_client(request: Request) -> MongoClient:
    return request.app.state.mongo_client


def get_redis_client(request: Request) -> RedisClient:
    return request.app.state.redis_client


class TooManyRequests(HTTPException):
    def __init__(self):
        super().__init__(status_code=429, detail="Too many requests")


async def _count_request(redis: RedisClient, key: str, who: str, limit: int, window: int) -> None:
    """Count a request against ``key``; refuse it once there are more than ``limit`` in a window."""
    if await redis.incr_with_expire(f"rate_limit:{key}", window) > limit:
        logger.warning("Rate limit exceeded for %s", who)
        raise TooManyRequests()


def rate_limit(limit: int, window: int = 60):
    """Limit a route per client IP."""
    async def _check(request: Request):
        # Not request.url: it is built from the Host header, which the caller chooses
        path, ip = request.scope["path"], client_ip(request)
        await _count_request(get_redis_client(request), f"{path}:{ip}", f"{ip} on {path!r}", limit, window)
    return _check


async def limit_sign_ins(username: str, redis_client: RedisClient) -> None:
    """Limit sign-ins per username, from any address, with one count for the app
    and the admin panel. Call it before looking the User up, so an unknown name
    is limited the same way. Names are compared exactly, as the lookup does."""
    name_hash = hashlib.sha256(username.encode()).hexdigest()
    await _count_request(redis_client, f"sign-in:{name_hash}", "sign-in with one username", 10, 60)


async def verify_sign_in(
    username: str, password: str, mongo_client: MongoClient, redis_client: RedisClient,
) -> tuple[str, int] | None:
    """The id of the User who signs in with these, and the sign-out epoch for
    their token; None if they don't match an enabled User. The epoch is read
    before the password is checked, so a password reset or a sign-out everywhere
    while the sign-in is under way ends its session too."""
    from app.repositories.user_repository import UserRepository

    repo = UserRepository(mongo_client)
    user = await repo.get_user_doc_by_name(username)
    epoch = await sign_out_epoch(user["user_id"], redis_client) if user else 0
    user_id = await repo.verify_user_id(username, password)
    # Another id: the name went to someone else meanwhile, so the epoch isn't theirs
    return (user_id, epoch) if user_id and user and user_id == user["user_id"] else None


# Tokens name their user by id ("uid:<user_id>"), so a renamed user stays
# signed in. Tokens from before then hold the user name.
_ID_PREFIX = "uid:"


async def _subject_user(stored: str, mongo_client: MongoClient) -> dict | None:
    """The User a stored token value (without its epoch) names, if they still exist."""
    from app.repositories.user_repository import UserRepository

    repo = UserRepository(mongo_client)
    if stored.startswith(_ID_PREFIX):
        return await repo.get_user_doc(stored[len(_ID_PREFIX):])
    return await repo.get_user_doc_by_name(stored)


def _epoch_key(subject: str) -> str:
    return f"auth:epoch:{subject}"


async def sign_out_epoch(subject: str, redis_client: RedisClient) -> int:
    """How many times ``subject`` was signed out everywhere: tokens from an older epoch don't work."""
    return await redis_client.get(_epoch_key(subject)) or 0


_APP_TOKEN_PREFIX = "auth:token"
ADMIN_TOKEN_PREFIX = "auth:admin_token"


# How long a token still works once a refresh has replaced it, in case the reply was lost
REPLACED_TOKEN_SECONDS = 60


async def create_access_token(
    subject: str, epoch: int, redis_client: RedisClient, expires_seconds: int = 3600, key_prefix: str = _APP_TOKEN_PREFIX,
) -> str:
    """A new token for ``subject``. It remembers the user's sign-out ``epoch`` so
    ``revoke_user_tokens`` can end all their app and admin sessions at once. Pass
    the epoch from before the check that let them in, not the one after it."""
    token = secrets.token_urlsafe(32)
    await redis_client.set(f"{key_prefix}:{token_hash(token)}", f"{_ID_PREFIX}{subject}|{epoch}", expire=expires_seconds)
    logger.info("Access token created")
    return token


async def replace_access_token(token: str, subject: str, redis_client: RedisClient, expires_seconds: int) -> str | None:
    """A new app token for ``subject`` in place of ``token``, which stops working
    within REPLACED_TOKEN_SECONDS. None if ``token`` is already gone.

    The new token keeps the old one's epoch, so signing out everywhere while a
    refresh is under way ends it too."""
    key = f"{_APP_TOKEN_PREFIX}:{token_hash(token)}"
    stored = await redis_client.get(key)
    if stored is None:
        return None
    _, epoch = _split_epoch(stored)
    new_token = await create_access_token(subject, epoch, redis_client, expires_seconds)
    await redis_client.shorten(key, REPLACED_TOKEN_SECONDS)
    return new_token


async def token_epoch(token: str, redis_client: RedisClient) -> int | None:
    """The sign-out epoch an app token was made in, or None if it is gone."""
    stored = await redis_client.get(f"{_APP_TOKEN_PREFIX}:{token_hash(token)}")
    return None if stored is None else _split_epoch(stored)[1]


async def forget_token(token: str, redis_client: RedisClient, key_prefix: str = _APP_TOKEN_PREFIX) -> None:
    """End the one session ``token`` is for."""
    await redis_client.delete(f"{key_prefix}:{token_hash(token)}")


def _split_epoch(stored: str) -> tuple[str, int]:
    """A stored token value's subject and sign-out epoch. Tokens issued before
    epochs existed carry none (0)."""
    name, separator, epoch = stored.rpartition("|")
    return (name, int(epoch or 0)) if separator else (stored, 0)


async def revoke_user_tokens(subject: str, redis_client: RedisClient) -> None:
    """Sign ``subject`` out everywhere: app and admin tokens from an older epoch stop working."""
    await redis_client.incr(_epoch_key(subject))
    logger.info("Revoked all tokens for %s", subject)


async def token_user(
    token: str, redis_client: RedisClient, mongo_client: MongoClient, key_prefix: str = _APP_TOKEN_PREFIX,
) -> dict | None:
    """The User ``token`` signs in, or None once it has expired or been revoked,
    or the User is disabled or no longer exists."""
    stored = await redis_client.get(f"{key_prefix}:{token_hash(token)}")
    if stored is None:
        return None
    subject, epoch = _split_epoch(stored)
    user = await _subject_user(subject, mongo_client)
    if not user or user.get("disabled") or epoch < await sign_out_epoch(user["user_id"], redis_client):
        logger.warning("Revoked token presented")
        return None
    return user


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    redis_client: RedisClient = Depends(get_redis_client),
    mongo_client: MongoClient = Depends(get_mongo_client),
) -> str:
    """The signed-in user's id."""
    user = await token_user(credentials.credentials, redis_client, mongo_client)
    if user is None:
        logger.warning("Invalid or expired token presented")
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    logger.info("Authenticated user: %s", user["user_id"])
    return user["user_id"]
