import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from relaycore.config import settings
from relaycore.database import get_db
from relaycore.main import app


class FakeAsyncRedis:
    """In-memory async Redis fake implementing exact TTL, GETDEL, and atomic confirmation Lua."""

    def __init__(self) -> None:
        self._store: dict[str, tuple[str, float | None]] = {}

    def _evict_if_expired(self, key: str) -> None:
        item = self._store.get(key)
        if item is None:
            return
        _value, expires_at = item
        if expires_at is not None and time.monotonic() >= expires_at:
            self._store.pop(key, None)

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        expires_at = time.monotonic() + ex if ex is not None else None
        self._store[key] = (value, expires_at)
        return True

    async def get(self, key: str) -> str | None:
        self._evict_if_expired(key)
        item = self._store.get(key)
        return item[0] if item is not None else None

    async def getdel(self, key: str) -> str | None:
        self._evict_if_expired(key)
        item = self._store.pop(key, None)
        return item[0] if item is not None else None

    async def delete(self, *keys: str) -> int:
        deleted = 0
        for key in keys:
            if self._store.pop(key, None) is not None:
                deleted += 1
        return deleted

    async def exists(self, key: str) -> int:
        self._evict_if_expired(key)
        return 1 if key in self._store else 0

    async def expire_now(self, key: str) -> None:
        if key in self._store:
            value, _ = self._store[key]
            self._store[key] = (value, time.monotonic() - 1.0)

    async def eval(
        self,
        _script: str,
        numkeys: int,
        *keys_and_args: Any,
    ) -> int:
        pending_key = str(keys_and_args[0])
        confirmed_key = str(keys_and_args[1])
        expected_raw = str(keys_and_args[numkeys])
        ttl = int(keys_and_args[numkeys + 1])

        current = await self.get(pending_key)
        if current is None or current != expected_raw:
            return 0
        await self.delete(pending_key)
        await self.set(confirmed_key, "1", ex=ttl)
        return 1


@dataclass
class _FakeEmbeddingDatum:
    embedding: list[float]


@dataclass
class _FakeEmbeddingResponse:
    data: list[_FakeEmbeddingDatum]


class _FakeEmbeddingsAPI:
    def __init__(self, dimensions: int = 1536, fail: bool = False) -> None:
        self._dimensions = dimensions
        self._fail = fail
        self.seen_inputs: list[str] = []

    async def create(
        self, model: str, input: str, dimensions: int | None = None
    ) -> _FakeEmbeddingResponse:
        self.seen_inputs.append(input)
        if self._fail:
            raise RuntimeError("Simulated embedding provider outage")
        seed = sum(ord(ch) for ch in input) % 97
        vec = [((seed + idx) % 100) / 100.0 for idx in range(self._dimensions)]
        return _FakeEmbeddingResponse(data=[_FakeEmbeddingDatum(embedding=vec)])


class FakeAsyncOpenAI:
    def __init__(self, dimensions: int = 1536, fail: bool = False) -> None:
        self.embeddings = _FakeEmbeddingsAPI(dimensions=dimensions, fail=fail)


@pytest.fixture
def fake_redis() -> FakeAsyncRedis:
    return FakeAsyncRedis()


@pytest.fixture
def fake_openai() -> FakeAsyncOpenAI:
    return FakeAsyncOpenAI(dimensions=1536)


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    test_engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    async with test_engine.connect() as conn:
        transaction = await conn.begin()
        session_factory = async_sessionmaker(
            bind=conn,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
            join_transaction_mode="create_savepoint",
        )
        async with session_factory() as session:
            try:
                yield session
            finally:
                await session.close()
        await transaction.rollback()
    await test_engine.dispose()


@pytest_asyncio.fixture
async def api_client(db_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            yield client
    finally:
        app.dependency_overrides.clear()
