"""Redis client singleton for refresh token storage."""
import hashlib
import logging
import os

import redis

logger = logging.getLogger(__name__)

_client: redis.Redis | None = None


def get_redis() -> redis.Redis:
    global _client
    if _client is None:
        url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
        _client = redis.Redis.from_url(url, decode_responses=True)
        logger.info("Redis client initialised url=%s", url)
    return _client


def init_redis(app=None) -> None:
    """Eagerly verify the Redis connection on app startup."""
    try:
        get_redis().ping()
        logger.info("Redis connection verified OK")
    except redis.exceptions.ConnectionError as exc:
        logger.warning("Redis not reachable at startup: %s", exc)


_REFRESH_PREFIX = "refresh:"
_PASSWORD_RESET_PREFIX = "password_reset:"


def store_refresh_token(token: str, user_id: int, ttl_seconds: int) -> None:
    """Store token -> user_id mapping in Redis with the given TTL."""
    get_redis().setex(f"{_REFRESH_PREFIX}{token}", ttl_seconds, str(user_id))
    logger.debug("Stored refresh token for user_id=%s ttl=%ss", user_id, ttl_seconds)


def get_user_id_by_refresh_token(token: str) -> int | None:
    """Return the user_id associated with token, or None if not found/expired."""
    value = get_redis().get(f"{_REFRESH_PREFIX}{token}")
    if value is None:
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def delete_refresh_token(token: str) -> None:
    """Revoke token by removing it from Redis."""
    get_redis().delete(f"{_REFRESH_PREFIX}{token}")
    logger.debug("Revoked refresh token")


_ROTATED_PREFIX = "refresh_rotated:"
# Pages fire several API calls at once. When the access token has just expired, the first call rotates the
# refresh token and the others still carry the old one for a moment; they are let through for this long.
ROTATION_GRACE_SECONDS = 30


def mark_refresh_token_rotated(token: str, user_id: int, ttl_seconds: int = ROTATION_GRACE_SECONDS) -> None:
    """Remember for a few seconds that this refresh token was just rotated, and for whom."""
    get_redis().setex(f"{_ROTATED_PREFIX}{token}", ttl_seconds, str(user_id))


def get_user_id_by_rotated_token(token: str) -> int | None:
    """User of a refresh token rotated within the grace window, else None."""
    value = get_redis().get(f"{_ROTATED_PREFIX}{token}")
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _password_reset_key(token: str) -> str:
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return f"{_PASSWORD_RESET_PREFIX}{digest}"


def store_password_reset_token(token: str, user_id: int, ttl_seconds: int = 15 * 60) -> None:
    """Store a hashed, purpose-bound password-reset token with a short TTL."""
    get_redis().setex(_password_reset_key(token), ttl_seconds, str(user_id))
    logger.debug("Stored password-reset token for user_id=%s ttl=%ss", user_id, ttl_seconds)


def consume_password_reset_token(token: str) -> int | None:
    """Atomically consume a reset token so it cannot be replayed."""
    value = get_redis().getdel(_password_reset_key(token))
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def delete_password_reset_token(token: str) -> None:
    get_redis().delete(_password_reset_key(token))
