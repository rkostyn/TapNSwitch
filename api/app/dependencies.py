import hashlib
import secrets

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.client_ip import client_ip
from app.db.mongo import MongoClient
from app.db.redis import RedisClient
from app.logger import get_logger

logger = get_logger(__name__)

bearer_scheme = HTTPBearer()


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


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


_APP_TOKEN_PREFIX = "auth:token"
ADMIN_TOKEN_PREFIX = "auth:admin_token"


# How long a token still works once a refresh has replaced it, in case the reply was lost
REPLACED_TOKEN_SECONDS = 60


async def create_access_token(
    subject: str, redis_client: RedisClient, expires_seconds: int = 3600, key_prefix: str = _APP_TOKEN_PREFIX,
) -> str:
    """A new token for ``subject``. It remembers the user's sign-out epoch so
    ``revoke_user_tokens`` can end all their app and admin sessions at once."""
    epoch = await redis_client.get(_epoch_key(subject)) or 0
    return await _store_new_token(subject, epoch, redis_client, expires_seconds, key_prefix)


async def _store_new_token(subject: str, epoch: int, redis_client: RedisClient, expires_seconds: int, key_prefix: str) -> str:
    token = secrets.token_urlsafe(32)
    await redis_client.set(f"{key_prefix}:{_hash_token(token)}", f"{_ID_PREFIX}{subject}|{epoch}", expire=expires_seconds)
    logger.info("Access token created")
    return token


async def replace_access_token(token: str, subject: str, redis_client: RedisClient, expires_seconds: int) -> str | None:
    """A new app token for ``subject`` in place of ``token``, which stops working
    within REPLACED_TOKEN_SECONDS. None if ``token`` is already gone.

    The new token keeps the old one's epoch, so signing out everywhere while a
    refresh is under way ends it too."""
    key = f"{_APP_TOKEN_PREFIX}:{_hash_token(token)}"
    stored = await redis_client.get(key)
    if stored is None:
        return None
    _, epoch = _split_epoch(stored)
    new_token = await _store_new_token(subject, epoch, redis_client, expires_seconds, _APP_TOKEN_PREFIX)
    await redis_client.shorten(key, REPLACED_TOKEN_SECONDS)
    return new_token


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
    stored = await redis_client.get(f"{key_prefix}:{_hash_token(token)}")
    if stored is None:
        return None
    subject, epoch = _split_epoch(stored)
    user = await _subject_user(subject, mongo_client)
    if not user or user.get("disabled") or epoch < (await redis_client.get(_epoch_key(user["user_id"])) or 0):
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
