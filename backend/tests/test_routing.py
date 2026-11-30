import pytest

from relaycore.routing import AgentName, route_intent
from relaycore.scripts.seed_demo import EVALUATION_CORPUS


@pytest.mark.parametrize(
    "case",
    EVALUATION_CORPUS,
    ids=[case["case_key"] for case in EVALUATION_CORPUS],
)
def test_single_agent_always_routes_to_triage(case: dict[str, object]) -> None:
    result = route_intent(
        transcript=str(case["transcript"]),
        strategy="single_agent",
        previous_agent=case["previous_agent"],  # type: ignore[arg-type]
    )
    assert result.agent == "triage"
    assert result.tool is None
    assert result.confidence == 1.0
    assert result.reason_code == "baseline_single_agent"


@pytest.mark.parametrize(
    "case",
    EVALUATION_CORPUS,
    ids=[case["case_key"] for case in EVALUATION_CORPUS],
)
def test_adaptive_matches_expected_corpus(case: dict[str, object]) -> None:
    prev: AgentName = case["previous_agent"]  # type: ignore[assignment]
    result = route_intent(
        transcript=str(case["transcript"]),
        strategy="adaptive",
        previous_agent=prev,
    )
    assert result.agent == case["expected_agent"]
    assert result.tool == case["expected_tool"]


def test_fraud_precedence_over_account_phrases() -> None:
    transcript = "I see an unauthorized transaction; please freeze my card immediately."
    rule_res = route_intent(transcript, strategy="rule_based", previous_agent="triage")
    adapt_res = route_intent(transcript, strategy="adaptive", previous_agent="triage")

    assert rule_res.agent == "fraud"
    assert rule_res.tool == "transfer_to_fraud"
    assert rule_res.reason_code == "fraud_phrase"
    assert adapt_res.agent == "fraud"
    assert adapt_res.tool == "transfer_to_fraud"


def test_adaptive_keeps_specialist_on_continuation_unlike_rule_based() -> None:
    transcript = "Can you repeat the amount you just mentioned?"
    rule_res = route_intent(transcript, strategy="rule_based", previous_agent="fraud")
    adapt_res = route_intent(transcript, strategy="adaptive", previous_agent="fraud")

    assert rule_res.agent == "triage"
    assert rule_res.tool == "transfer_to_triage"
    assert adapt_res.agent == "fraud"
    assert adapt_res.tool is None
    assert adapt_res.reason_code == "continuation_kept"
