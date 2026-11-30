import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from openai import AsyncOpenAI
from sqlalchemy.ext.asyncio import AsyncSession

from relaycore.config import settings
from relaycore.repositories import create_memory_item, search_memory_items
from relaycore.security import redact_text

logger = logging.getLogger(__name__)

_REDACTION_MARKER_RE = re.compile(r"\[REDACTED_(?:CONFIRMATION|EMAIL|SSN|CARD|PHONE)\]")
_BOILERPLATE_PREFIXES: tuple[str, ...] = (
    "hello, welcome to relaycore",
    "i am the relaycore",
    "i'm the relaycore",
    "connecting you with",
    "transferring you to",
    "returning you to",
    "for your security in this sandbox demo",
    "please say",
    "let's try",
)


def _resolve_embedding_model() -> str:
    if settings.openai_api_key.startswith("sk-"):
        return settings.embedding_model
    return "gemini-embedding-001"


def _is_boilerplate_episode(text: str) -> bool:
    lowered = text.strip().casefold()
    return any(lowered.startswith(prefix) for prefix in _BOILERPLATE_PREFIXES)


class MemoryService:
    def __init__(self, db: AsyncSession, openai_client: AsyncOpenAI) -> None:
        self._db = db
        self._openai = openai_client

    async def embed(self, text: str) -> list[float]:
        response = await self._openai.embeddings.create(
            model=_resolve_embedding_model(),
            input=text,
            dimensions=settings.embedding_dimensions,
        )
        embedding = list(response.data[0].embedding)
        if len(embedding) != settings.embedding_dimensions:
            raise ValueError(
                f"Expected embedding dimension {settings.embedding_dimensions}, "
                f"got {len(embedding)}"
            )
        return embedding

    async def retrieve(
        self,
        customer_id: UUID,
        query: str,
        limit: int,
        max_distance: float = 0.45,
        timeout_seconds: float = 0.3,
    ) -> list[str]:
        trace_id = uuid4().hex
        redacted = redact_text(query).redacted_text.strip()
        if not redacted:
            return []

        try:
            query_embedding = await asyncio.wait_for(
                self.embed(redacted),
                timeout=timeout_seconds,
            )
        except Exception as exc:
            logger.warning(
                "Memory retrieval embedding failed: provider=embeddings error=%s trace_id=%s",
                type(exc).__name__,
                trace_id,
            )
            return []

        capped_limit = max(1, min(limit, settings.max_memory_results))
        items = await search_memory_items(
            db=self._db,
            customer_id=customer_id,
            query_embedding=query_embedding,
            limit=capped_limit,
            now=datetime.now(UTC),
            max_distance=max_distance,
        )
        return [item.content_redacted for item in items]

    async def store_turn(
        self,
        customer_id: UUID,
        call_id: UUID,
        text: str,
        importance: int = 3,
        memory_kind: str = "episode",
    ) -> None:
        trace_id = uuid4().hex
        redacted = redact_text(text).redacted_text.strip()
        if len(redacted) < 20:
            return

        if memory_kind == "episode" and _is_boilerplate_episode(redacted):
            return

        stripped_markers = _REDACTION_MARKER_RE.sub("", redacted).strip(" .,;:!?-_")
        if not stripped_markers:
            return

        try:
            embedding = await self.embed(redacted)
        except Exception as exc:
            logger.warning(
                "Memory store embedding failed: provider=embeddings error=%s trace_id=%s",
                type(exc).__name__,
                trace_id,
            )
            return

        expires_at = datetime.now(UTC) + timedelta(days=settings.memory_retention_days)
        clamped_importance = max(1, min(importance, 5))
        await create_memory_item(
            db=self._db,
            customer_id=customer_id,
            source_call_id=call_id,
            memory_kind=memory_kind,
            content_redacted=redacted,
            embedding=embedding,
            importance=clamped_importance,
            expires_at=expires_at,
        )

    async def store_case_fact(
        self,
        customer_id: UUID,
        call_id: UUID,
        fact: str,
    ) -> None:
        await self.store_turn(
            customer_id=customer_id,
            call_id=call_id,
            text=fact,
            importance=5,
            memory_kind="case_fact",
        )
