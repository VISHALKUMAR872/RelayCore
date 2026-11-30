import re
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from relaycore import api as api_module
from relaycore import main as main_module
from relaycore.config import settings
from relaycore.models import Customer, EvaluationRun
from relaycore.repositories import append_event, create_call
from relaycore.scripts.seed_demo import DEMO_CUSTOMER_ID


class _FakeAccessToken:
    def __init__(self, _api_key: str, _api_secret: str) -> None:
        pass

    def with_identity(self, _identity: str) -> "_FakeAccessToken":
        return self

    def with_name(self, _name: str) -> "_FakeAccessToken":
        return self

    def with_grants(self, _grants: object) -> "_FakeAccessToken":
        return self

    def with_ttl(self, _ttl: object) -> "_FakeAccessToken":
        return self

    def with_room_config(self, _config: object) -> "_FakeAccessToken":
        return self

    def to_jwt(self) -> str:
        return "mocked.livekit.jwt"


async def _ensure_demo_customer(db: AsyncSession) -> Customer:
    existing = await db.get(Customer, DEMO_CUSTOMER_ID)
    if existing is not None:
        return existing
    customer = Customer(
        id=DEMO_CUSTOMER_ID,
        external_ref="DEMO-CUSTOMER-001",
        display_name="Asha Demo",
        masked_phone="+91-98XXXXXX42",
    )
    db.add(customer)
    await db.flush()
    return customer


@pytest.mark.asyncio
async def test_health_endpoints(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live = await api_client.get("/health/live")
    assert live.status_code == 200
    assert live.json() == {"status": "ok"}

    async def _true() -> bool:
        return True

    async def _false() -> bool:
        return False

    monkeypatch.setattr(main_module, "ping_database", _true)
    monkeypatch.setattr(main_module, "ping_redis", _true)
    ready = await api_client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready", "database": True, "redis": True}

    monkeypatch.setattr(main_module, "ping_redis", _false)
    not_ready = await api_client.get("/health/ready")
    assert not_ready.status_code == 503


@pytest.mark.asyncio
async def test_auth_key_enforcement(api_client: AsyncClient) -> None:
    missing = await api_client.get("/api/v1/customers/demo")
    assert missing.status_code == 401
    assert missing.json()["code"] == "UNAUTHORIZED"

    wrong = await api_client.get(
        "/api/v1/customers/demo",
        headers={"X-RelayCore-Demo-Key": "wrong-key"},
    )
    assert wrong.status_code == 401
    assert wrong.json()["code"] == "UNAUTHORIZED"


@pytest.mark.asyncio
async def test_customer_token_calls_events_metrics_and_evaluation(
    api_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = await _ensure_demo_customer(db_session)
    headers = {"X-RelayCore-Demo-Key": settings.relaycore_demo_api_key}

    cust_resp = await api_client.get("/api/v1/customers/demo", headers=headers)
    assert cust_resp.status_code == 200
    assert cust_resp.json()["id"] == str(customer.id)

    class _PassThroughRateRedis:
        async def eval(self, *_args: object) -> int:
            return 1

    monkeypatch.setattr(api_module, "redis_client", _PassThroughRateRedis())
    monkeypatch.setattr(api_module.livekit_api, "AccessToken", _FakeAccessToken)
    token_resp = await api_client.post(
        "/api/v1/voice/token",
        headers=headers,
        json={"customer_id": str(customer.id)},
    )
    assert token_resp.status_code == 201
    token_data = token_resp.json()
    assert token_data["participant_token"] == "mocked.livekit.jwt"
    assert re.match(r"^relaycore-[0-9a-f]{32}$", token_data["room_name"])

    # Wrong customer returns 404
    wrong_cust = await api_client.post(
        "/api/v1/voice/token",
        headers=headers,
        json={"customer_id": str(uuid4())},
    )
    assert wrong_cust.status_code == 404

    # Create a call with two events to verify pagination and detail
    call = await create_call(db_session, customer.id, f"relaycore-{uuid4().hex}")
    await append_event(db_session, call.id, "transcript", "user", "triage", "First turn", {})
    await append_event(db_session, call.id, "transcript", "assistant", "triage", "Second turn", {})

    calls_resp = await api_client.get("/api/v1/calls?limit=20", headers=headers)
    assert calls_resp.status_code == 200
    assert calls_resp.json()["total"] >= 1

    detail_resp = await api_client.get(f"/api/v1/calls/{call.id}", headers=headers)
    assert detail_resp.status_code == 200
    assert len(detail_resp.json()["events"]) == 2

    page1 = await api_client.get(
        f"/api/v1/calls/{call.id}/events?after_seq=0&limit=1", headers=headers
    )
    assert page1.status_code == 200
    assert page1.json()["next_after_seq"] == 1

    page2 = await api_client.get(
        f"/api/v1/calls/{call.id}/events?after_seq=1&limit=10", headers=headers
    )
    assert page2.status_code == 200
    assert len(page2.json()["items"]) == 1
    assert page2.json()["items"][0]["seq"] == 2

    telemetry_resp = await api_client.get(f"/api/v1/calls/{call.id}/telemetry", headers=headers)
    assert telemetry_resp.status_code == 200
    assert "latency_samples" in telemetry_resp.json()
    assert "tool_executions" in telemetry_resp.json()

    metrics_resp = await api_client.get("/api/v1/dashboard/metrics", headers=headers)
    assert metrics_resp.status_code == 200
    metrics = metrics_resp.json()
    assert metrics["handoff_success_rate"] >= 0.0
    assert metrics["pii_redaction_count"] >= 0

    await db_session.execute(delete(EvaluationRun))
    await db_session.flush()
    eval_resp = await api_client.get("/api/v1/evaluations/latest", headers=headers)
    assert eval_resp.status_code == 404


@pytest.mark.asyncio
async def test_voice_token_rate_limit_returns_429_per_forwarded_ip(
    api_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer = await _ensure_demo_customer(db_session)
    headers_ip_a = {
        "X-RelayCore-Demo-Key": settings.relaycore_demo_api_key,
        "X-Forwarded-For": "203.0.113.10, 172.18.0.5",
    }
    headers_ip_b = {
        "X-RelayCore-Demo-Key": settings.relaycore_demo_api_key,
        "X-Forwarded-For": "203.0.113.20",
    }

    counts: dict[str, int] = {}

    class _PerIpRateRedis:
        async def eval(self, _script: str, _numkeys: int, key: str, _ttl: str) -> int:
            counts[key] = counts.get(key, 0) + 1
            return counts[key]

    monkeypatch.setattr(api_module, "redis_client", _PerIpRateRedis())
    monkeypatch.setattr(api_module.livekit_api, "AccessToken", _FakeAccessToken)

    counts["ratelimit:voice_token:203.0.113.10"] = api_module.VOICE_TOKEN_RATE_LIMIT
    resp_a = await api_client.post(
        "/api/v1/voice/token",
        headers=headers_ip_a,
        json={"customer_id": str(customer.id)},
    )
    assert resp_a.status_code == 429
    assert resp_a.json()["code"] == "RATE_LIMITED"

    # Different forwarded client IP is unaffected
    resp_b = await api_client.post(
        "/api/v1/voice/token",
        headers=headers_ip_b,
        json={"customer_id": str(customer.id)},
    )
    assert resp_b.status_code == 201
