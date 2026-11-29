import hashlib
import secrets

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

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


def rate_limit(limit: int, window: int = 60):
    async def _check(request: Request):
        client_ip = request.client.host
        key = f"rate_limit:{request.url.path}:{client_ip}"
        redis = get_redis_client(request)
        count = await redis.incr_with_expire(key, window)
        if count > limit:
            logger.warning("Rate limit exceeded for %s on %s", client_ip, request.url.path)
            raise HTTPException(status_code=429, detail="Too many requests")
    return _check


def _epoch_key(subject: str) -> str:
    return f"auth:epoch:{subject}"


async def create_access_token(subject: str, redis_client: RedisClient, expires_seconds: int = 3600, key_prefix: str = "auth:token") -> str:
    """A new token for ``subject``. App tokens remember the user's sign-out
    epoch so ``revoke_user_tokens`` can end them all at once."""
    token = secrets.token_urlsafe(32)
    value = subject
    if key_prefix == "auth:token":
        value = f"{subject}|{await redis_client.get(_epoch_key(subject)) or 0}"
    await redis_client.set(f"{key_prefix}:{_hash_token(token)}", value, expire=expires_seconds)
    logger.info("Access token created")
    return token


async def revoke_user_tokens(subject: str, redis_client: RedisClient) -> None:
    """Sign ``subject`` out on every device: tokens from an older epoch stop working."""
    epoch = await redis_client.get(_epoch_key(subject)) or 0
    await redis_client.set(_epoch_key(subject), epoch + 1)
    logger.info("Revoked all tokens for %s", subject)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    redis_client: RedisClient = Depends(get_redis_client),
):
    stored = await redis_client.get(f"auth:token:{_hash_token(credentials.credentials)}")
    if stored is None:
        logger.warning("Invalid or expired token presented")
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    # Tokens issued before sign-out epochs existed carry no epoch (0)
    subject, _, epoch = stored.rpartition("|") if "|" in stored else (stored, "", "0")
    if int(epoch or 0) < (await redis_client.get(_epoch_key(subject)) or 0):
        logger.warning("Revoked token presented")
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    logger.info("Authenticated user: %s", subject)
    return subject
