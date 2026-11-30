"""Shared rate limiter: Redis when configured, in-process memory for local development."""

from functools import lru_cache

from limits import parse
from limits.aio.storage import MemoryStorage, RedisStorage, Storage
from limits.aio.strategies import MovingWindowRateLimiter

from app.config import get_settings
from app.errors import RateLimitError


@lru_cache
def _limiter() -> MovingWindowRateLimiter:
    redis_url = get_settings().redis_url
    storage: Storage = (
        RedisStorage(f"async+{redis_url}", implementation="redispy", key_prefix="param")
        if redis_url
        else MemoryStorage()
    )
    return MovingWindowRateLimiter(storage)


async def try_acquire(limit: str, *key: str) -> bool:
    return await _limiter().hit(parse(limit), *key)


async def release(limit: str, *key: str) -> None:
    await _limiter().clear(parse(limit), *key)


async def enforce(limit: str, *key: str) -> None:
    if not await try_acquire(limit, *key):
        raise RateLimitError
