import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from livekit import api as livekit_api
from sqlalchemy.ext.asyncio import AsyncSession

from relaycore.config import settings
from relaycore.database import get_db
from relaycore.models import Customer
from relaycore.redis_client import redis_client
from relaycore.repositories import (
    create_call,
    get_call_events,
    get_call_for_customer,
    get_call_telemetry,
    get_dashboard_metrics,
    get_demo_customer,
    get_latest_evaluation,
    list_calls_for_customer,
)
from relaycore.schemas import (
    CallDetail,
    CallListResponse,
    CallSummary,
    CallTelemetryResponse,
    ConversationEventResponse,
    CreateVoiceTokenRequest,
    CreateVoiceTokenResponse,
    CustomerSummary,
    DashboardMetrics,
    EvaluationLatestResponse,
    EventListResponse,
    LatencySampleResponse,
    ToolExecutionResponse,
)

router = APIRouter(prefix="/api/v1")


def _api_error(status_code: int, detail: str, code: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"detail": detail, "code": code},
    )


async def require_demo_key(
    x_relaycore_demo_key: Annotated[str | None, Header()] = None,
) -> None:
    if x_relaycore_demo_key is None or not secrets.compare_digest(
        x_relaycore_demo_key,
        settings.relaycore_demo_api_key,
    ):
        raise _api_error(
            status.HTTP_401_UNAUTHORIZED,
            "Invalid or missing demo API key",
            "UNAUTHORIZED",
        )


VOICE_TOKEN_RATE_LIMIT = 10
VOICE_TOKEN_RATE_WINDOW_SECONDS = 60

_RATE_LIMIT_LUA = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
end
return count
"""


def _extract_client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for", "").strip()
    if forwarded_for:
        first_ip = forwarded_for.split(",")[0].strip()
        if first_ip:
            return first_ip
    return request.client.host if request.client else "unknown"


async def enforce_voice_token_rate_limit(request: Request) -> None:
    client_ip = _extract_client_ip(request)
    key = f"ratelimit:voice_token:{client_ip}"
    try:
        count = int(
            await redis_client.eval(
                _RATE_LIMIT_LUA,
                1,
                key,
                str(VOICE_TOKEN_RATE_WINDOW_SECONDS),
            )
        )
    except Exception:
        return
    if count > VOICE_TOKEN_RATE_LIMIT:
        raise _api_error(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many voice session requests. Please wait a minute and retry.",
            "RATE_LIMITED",
        )


async def get_demo_customer_or_404(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Customer:
    customer = await get_demo_customer(db)
    if customer is None:
        raise _api_error(
            status.HTTP_404_NOT_FOUND,
            "Demo customer not found",
            "CUSTOMER_NOT_FOUND",
        )
    return customer


@router.get(
    "/customers/demo",
    response_model=CustomerSummary,
    dependencies=[Depends(require_demo_key)],
)
async def get_demo_customer_endpoint(
    customer: Annotated[Customer, Depends(get_demo_customer_or_404)],
) -> CustomerSummary:
    return CustomerSummary.model_validate(customer)


@router.post(
    "/voice/token",
    response_model=CreateVoiceTokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_demo_key), Depends(enforce_voice_token_rate_limit)],
)
async def create_voice_token_endpoint(
    request: CreateVoiceTokenRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    demo_customer: Annotated[Customer, Depends(get_demo_customer_or_404)],
) -> CreateVoiceTokenResponse:
    if request.customer_id != demo_customer.id:
        raise _api_error(
            status.HTTP_404_NOT_FOUND,
            "Customer not found",
            "CUSTOMER_NOT_FOUND",
        )

    call_id = uuid4()
    room_name = f"{settings.livekit_room_prefix}-{call_id.hex}"
    identity = f"customer-{demo_customer.id.hex[:12]}"
    ttl = timedelta(seconds=settings.livekit_token_ttl_seconds)
    expires_at = datetime.now(UTC) + ttl

    try:
        await create_call(
            db=db,
            customer_id=demo_customer.id,
            room_name=room_name,
            call_id=call_id,
        )
        token = (
            livekit_api.AccessToken(
                settings.livekit_api_key,
                settings.livekit_api_secret,
            )
            .with_identity(identity)
            .with_name("RelayCore Demo Caller")
            .with_grants(
                livekit_api.VideoGrants(
                    room_join=True,
                    room=room_name,
                    can_publish=True,
                    can_subscribe=True,
                )
            )
            .with_ttl(ttl)
            .with_room_config(
                livekit_api.RoomConfiguration(
                    agents=[livekit_api.RoomAgentDispatch(agent_name=settings.livekit_agent_name)]
                )
            )
            .to_jwt()
        )
        await db.commit()
    except Exception:
        await db.rollback()
        raise _api_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Voice token provider unavailable",
            "VOICE_PROVIDER_UNAVAILABLE",
        ) from None

    return CreateVoiceTokenResponse(
        call_id=call_id,
        room_name=room_name,
        livekit_url=settings.livekit_url,
        participant_token=token,
        expires_at=expires_at,
    )


@router.get(
    "/calls",
    response_model=CallListResponse,
    dependencies=[Depends(require_demo_key)],
)
async def list_calls_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    demo_customer: Annotated[Customer, Depends(get_demo_customer_or_404)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> CallListResponse:
    calls, total = await list_calls_for_customer(db, demo_customer.id, limit=limit)
    return CallListResponse(
        items=[CallSummary.model_validate(call) for call in calls],
        total=total,
    )


@router.get(
    "/calls/{call_id}",
    response_model=CallDetail,
    dependencies=[Depends(require_demo_key)],
)
async def get_call_endpoint(
    call_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    demo_customer: Annotated[Customer, Depends(get_demo_customer_or_404)],
) -> CallDetail:
    call = await get_call_for_customer(db, call_id, demo_customer.id)
    if call is None:
        raise _api_error(
            status.HTTP_404_NOT_FOUND,
            "Call not found",
            "CALL_NOT_FOUND",
        )
    events, _ = await get_call_events(db, call.id, after_seq=0, limit=200)
    return CallDetail(
        id=call.id,
        customer_id=call.customer_id,
        room_name=call.room_name,
        status=call.status,  # type: ignore[arg-type]
        active_agent=call.active_agent,  # type: ignore[arg-type]
        started_at=call.started_at,
        ended_at=call.ended_at,
        created_at=call.created_at,
        handoff_count=call.handoff_count,
        events=[ConversationEventResponse.model_validate(evt) for evt in events],
    )


@router.get(
    "/calls/{call_id}/events",
    response_model=EventListResponse,
    dependencies=[Depends(require_demo_key)],
)
async def get_call_events_endpoint(
    call_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    demo_customer: Annotated[Customer, Depends(get_demo_customer_or_404)],
    after_seq: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> EventListResponse:
    call = await get_call_for_customer(db, call_id, demo_customer.id)
    if call is None:
        raise _api_error(
            status.HTTP_404_NOT_FOUND,
            "Call not found",
            "CALL_NOT_FOUND",
        )
    events, next_after_seq = await get_call_events(db, call.id, after_seq=after_seq, limit=limit)
    return EventListResponse(
        items=[ConversationEventResponse.model_validate(evt) for evt in events],
        next_after_seq=next_after_seq,
    )


@router.get(
    "/calls/{call_id}/telemetry",
    response_model=CallTelemetryResponse,
    dependencies=[Depends(require_demo_key)],
)
async def get_call_telemetry_endpoint(
    call_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    demo_customer: Annotated[Customer, Depends(get_demo_customer_or_404)],
) -> CallTelemetryResponse:
    call = await get_call_for_customer(db, call_id, demo_customer.id)
    if call is None:
        raise _api_error(
            status.HTTP_404_NOT_FOUND,
            "Call not found",
            "CALL_NOT_FOUND",
        )
    samples, tools = await get_call_telemetry(db, call.id)
    return CallTelemetryResponse(
        latency_samples=[LatencySampleResponse.model_validate(s) for s in samples],
        tool_executions=[ToolExecutionResponse.model_validate(t) for t in tools],
    )


@router.get(
    "/dashboard/metrics",
    response_model=DashboardMetrics,
    dependencies=[Depends(require_demo_key)],
)
async def get_dashboard_metrics_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    demo_customer: Annotated[Customer, Depends(get_demo_customer_or_404)],
) -> DashboardMetrics:
    try:
        metrics = await get_dashboard_metrics(db, demo_customer.id)
    except Exception:
        raise _api_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Metrics backend unavailable",
            "METRICS_UNAVAILABLE",
        ) from None
    return DashboardMetrics(**metrics)


@router.get(
    "/evaluations/latest",
    response_model=EvaluationLatestResponse,
    dependencies=[Depends(require_demo_key)],
)
async def get_latest_evaluation_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> EvaluationLatestResponse:
    run = await get_latest_evaluation(db)
    if run is None:
        raise _api_error(
            status.HTTP_404_NOT_FOUND,
            "No completed evaluation run found",
            "EVALUATION_NOT_FOUND",
        )
    return EvaluationLatestResponse(
        run_id=run.id,
        strategy=run.strategy,
        status=run.status,
        report=run.report,
        started_at=run.started_at,
        completed_at=run.completed_at,
    )
