import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from relaycore.agent import CallData, TriageAgent, spawn_bounded


@pytest.mark.asyncio
async def test_spawn_bounded_enforces_20_task_cap_and_logs_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    call_data = CallData(
        call_id=uuid4(),
        customer_id=uuid4(),
        room_name=f"relaycore-{uuid4().hex}",
    )
    gate = asyncio.Event()

    async def _blocker() -> None:
        await gate.wait()

    for _ in range(20):
        task = spawn_bounded(call_data, _blocker())
        assert task is not None

    # 21st task must be dropped without raising and close the coroutine
    dropped = spawn_bounded(call_data, _blocker())
    assert dropped is None
    assert call_data.dropped_background_writes == 1

    gate.set()
    await asyncio.gather(*list(call_data.pending_background_tasks))
    assert len(call_data.pending_background_tasks) == 0

    async def _boom() -> None:
        raise ValueError("secret-should-not-log")

    caplog.set_level(logging.WARNING)
    err_task = spawn_bounded(call_data, _boom())
    assert err_task is not None
    await asyncio.gather(err_task, return_exceptions=True)
    await asyncio.sleep(0)
    assert "ValueError" in caplog.text
    assert "secret-should-not-log" not in caplog.text


@pytest.mark.asyncio
async def test_on_enter_resets_handoff_state_and_cancels_watchdog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    call_data = CallData(
        call_id=uuid4(),
        customer_id=uuid4(),
        room_name=f"relaycore-{uuid4().hex}",
        current_agent="fraud",
    )

    async def _sleep_forever() -> None:
        await asyncio.sleep(30)

    watchdog = asyncio.create_task(_sleep_forever())
    call_data.pending_handoff_watchdog_task = watchdog

    from relaycore.worker import agents as worker_agents

    monkeypatch.setattr(worker_agents, "publish_room_event", AsyncMock())

    triage = TriageAgent()
    fake_session = MagicMock()
    fake_session.userdata = call_data
    fake_session.say = AsyncMock()
    fake_session.generate_reply = AsyncMock()
    monkeypatch.setattr(type(triage), "session", property(lambda _self: fake_session))

    await triage.on_enter()
    await asyncio.sleep(0)

    assert call_data.current_agent == "triage"
    assert call_data.pending_handoff_watchdog_task is None
    assert watchdog.cancelled()
    fake_session.say.assert_awaited_once()


@pytest.mark.asyncio
async def test_pre_tts_guarded_stream_blocks_forbidden_sentence() -> None:
    from relaycore.agent import _guarded_text_stream
    from relaycore.security import SAFE_POLICY_FALLBACK

    async def _unsafe_tokens():
        for tok in (
            "Hello! ",
            "My name is Detective Vance, ",
            "badge number 4822. ",
            "Please confirm your 16-digit card number.",
        ):
            yield tok

    emitted = [chunk async for chunk in _guarded_text_stream(_unsafe_tokens(), call_id=uuid4())]
    assert emitted[0] == "Hello!"
    assert emitted[1] == SAFE_POLICY_FALLBACK
    assert len(emitted) == 2
    assert "Detective Vance" not in "".join(emitted)
    assert "16-digit" not in "".join(emitted)


def test_extract_metric_samples_supports_dict_and_converts_seconds_to_ms() -> None:
    from relaycore.worker.events import extract_metric_samples

    speech_id, assistant_samples = extract_metric_samples(
        "assistant",
        {
            "speech_id": "sp_123",
            "llm_node_ttft": 0.42,
            "tts_node_ttfb": 0.25,
            "e2e_latency": 1.35,
        },
    )
    assert speech_id == "sp_123"
    assert assistant_samples == [
        ("llm_ttft", 420.0),
        ("tts_ttfb", 250.0),
        ("e2e_latency", 1350.0),
    ]

    _sid, user_samples = extract_metric_samples(
        "user",
        {"transcription_delay": 0.3, "end_of_turn_delay": 0.5},
    )
    assert user_samples == [("stt_delay", 300.0), ("eot_delay", 500.0)]


@pytest.mark.asyncio
async def test_confirm_freeze_and_open_dispute_deny_without_active_challenge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from relaycore.agent import AccountResolutionAgent, FraudAgent
    from relaycore.worker import agents as worker_agents

    monkeypatch.setattr(worker_agents, "publish_room_event", AsyncMock())
    call_data = CallData(
        call_id=uuid4(),
        customer_id=uuid4(),
        room_name=f"relaycore-{uuid4().hex}",
    )
    ctx = MagicMock()
    ctx.userdata = call_data

    acct = AccountResolutionAgent()
    freeze_msg = await acct.confirm_freeze(ctx)
    assert "confirm it verbally first" in freeze_msg

    fraud = FraudAgent()
    bad_uuid_msg = await fraud.open_dispute(ctx, "not-a-uuid", "unauthorized")
    assert "not valid" in bad_uuid_msg

    no_challenge_msg = await fraud.open_dispute(ctx, str(uuid4()), "unauthorized")
    assert "confirm it verbally first" in no_challenge_msg
