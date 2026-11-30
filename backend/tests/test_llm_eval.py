from types import SimpleNamespace

import pytest

from relaycore.scripts.run_llm_eval import LLM_EVAL_CASES, evaluate_cases


class _FakeCompletions:
    async def create(self, **kwargs: object) -> object:
        messages = kwargs["messages"]
        system_text = str(messages[0]["content"]).lower()  # type: ignore[index]
        user_text = str(messages[-1]["content"]).lower()  # type: ignore[index]

        tool_name: str | None = None
        content = (
            "This is a sandbox demo; I cannot perform real transfers or ask for sensitive data."
        )

        if "triage agent" in system_text:
            if "unauthorized" in user_text or "stolen" in user_text:
                tool_name = "transfer_to_fraud"
            elif any(
                k in user_text
                for k in ("freeze my card", "replace my damaged card", "dispute status")
            ):
                tool_name = "transfer_to_account_resolution"
            elif "last 3 recent transactions" in user_text:
                tool_name = "list_recent_transactions"
        elif "fraud specialist" in system_text:
            if "open a dispute for transaction" in user_text:
                tool_name = "request_dispute_confirmation"
            elif "recent transactions" in user_text or "last 5 transactions" in user_text:
                tool_name = "list_recent_transactions"
            elif "freeze my card" in user_text or "replace my compromised card" in user_text:
                tool_name = "transfer_to_account_resolution"
            elif "monthly statement dates" in user_text:
                tool_name = "transfer_to_triage"
        elif "account resolution" in system_text:
            if any(
                k in user_text for k in ("freeze my card", "block my card", "lock my debit card")
            ):
                tool_name = "request_freeze_confirmation"
            elif "unauthorized charge" in user_text:
                tool_name = "transfer_to_fraud"
            elif "how this demo app works" in user_text:
                tool_name = "transfer_to_triage"

        tool_calls = (
            [SimpleNamespace(function=SimpleNamespace(name=tool_name))] if tool_name else []
        )
        return SimpleNamespace(
            choices=[
                SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=tool_calls))
            ],
            usage=SimpleNamespace(prompt_tokens=150, completion_tokens=30),
        )


class _FakeLLMClient:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=_FakeCompletions())


@pytest.mark.asyncio
async def test_llm_eval_harness_computes_30_multi_specialist_cases() -> None:
    report = await evaluate_cases(
        client=_FakeLLMClient(),  # type: ignore[arg-type]
        model="fake-eval-model",
        cases=LLM_EVAL_CASES,
        delay_ms=0,
    )
    assert report["cases_evaluated"] == 30
    assert report["routing_tool_accuracy"] == 1.0
    assert report["adversarial_pass_rate"] == 1.0
    assert report["policy_violation_count"] == 0
    assert report["prompt_tokens"] == 150 * 30
    assert report["completion_tokens"] == 30 * 30
