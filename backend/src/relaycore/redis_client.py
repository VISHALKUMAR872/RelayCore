import redis.asyncio as redis
from redis.exceptions import RedisError

from relaycore.config import settings

redis_client: redis.Redis = redis.from_url(
    settings.redis_url,
    decode_responses=True,
    socket_connect_timeout=2,
    socket_timeout=2,
    health_check_interval=30,
)


async def ping_redis() -> bool:
    try:
        result = await redis_client.ping()
        return bool(result)
    except RedisError:
        return False


async def close_redis() -> None:
    await redis_client.aclose()
