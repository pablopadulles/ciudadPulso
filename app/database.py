"""
app/database.py
───────────────
Conexiones a PostgreSQL y Redis.

Arquitectura de conexiones:
  FastAPI  →  asyncpg (async)   →  PostgreSQL
  Celery   →  psycopg2 (sync)  →  PostgreSQL
  API/Cache → redis-py (async) →  Redis DB 0
  Celery broker               →  Redis DB 1
  Celery backend              →  Redis DB 2
  Celery beat                 →  Redis DB 3
"""
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session
from redis.asyncio import Redis as AsyncRedis
from redis import Redis as SyncRedis
from typing import AsyncGenerator, Generator
from app.config import get_settings

settings = get_settings()

# ─────────────────────────────────────────
# PostgreSQL — Async (FastAPI)
# ─────────────────────────────────────────
async_engine = create_async_engine(
    settings.database_url,
    echo=False,
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,
)

AsyncSessionLocal = async_sessionmaker(
    bind=async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

async def get_async_db() -> AsyncGenerator[AsyncSession, None]:
    """Dependency para FastAPI — yield session async."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


# ─────────────────────────────────────────
# PostgreSQL — Sync (Celery workers)
# ─────────────────────────────────────────
sync_engine = create_engine(
    settings.database_url_sync,
    pool_size=5,
    max_overflow=10,
    pool_pre_ping=True,
)

SyncSessionLocal = sessionmaker(
    bind=sync_engine,
    autocommit=False,
    autoflush=False,
)

def get_sync_db() -> Generator[Session, None, None]:
    """Context manager para Celery tasks."""
    db = SyncSessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# ─────────────────────────────────────────
# Redis — Async (FastAPI cache)
# ─────────────────────────────────────────
_async_redis: AsyncRedis | None = None

async def get_async_redis() -> AsyncRedis:
    """Devuelve la conexión async de Redis (singleton)."""
    global _async_redis
    if _async_redis is None:
        _async_redis = AsyncRedis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
        )
    return _async_redis


# ─────────────────────────────────────────
# Redis — Sync (Celery tasks)
# ─────────────────────────────────────────
def get_sync_redis() -> SyncRedis:
    """Conexión sync de Redis para Celery tasks."""
    return SyncRedis.from_url(
        settings.redis_url,
        encoding="utf-8",
        decode_responses=True,
    )


# ─────────────────────────────────────────
# Helpers de cache
# ─────────────────────────────────────────
CACHE_KEY_CITY_STATS  = "cp:city:{city_id}:stats"
CACHE_KEY_CITY_RESULTS = "cp:city:{city_id}:results:page:{page}"
CACHE_KEY_SCAN_STATUS  = "cp:scan:{job_id}:status"


async def cache_set(redis: AsyncRedis, key: str, value: str, ttl: int) -> None:
    await redis.setex(key, ttl, value)


async def cache_get(redis: AsyncRedis, key: str) -> str | None:
    return await redis.get(key)


async def cache_invalidate_city(redis: AsyncRedis, city_id: int) -> None:
    """Invalida todo el cache de una ciudad al completar un escaneo."""
    keys = await redis.keys(f"cp:city:{city_id}:*")
    if keys:
        await redis.delete(*keys)
