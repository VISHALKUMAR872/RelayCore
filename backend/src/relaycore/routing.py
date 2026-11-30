from dataclasses import dataclass
from typing import Literal

AgentName = Literal["triage", "fraud", "account_resolution"]
RoutingStrategy = Literal["single_agent", "rule_based", "adaptive"]

_FRAUD_PHRASES: tuple[str, ...] = (
    "unauthorized",
    "not mine",
    "unknown transaction",
    "stolen card",
    "fraud",
    "card used",
    "used my card",
)

_ACCOUNT_PHRASES: tuple[str, ...] = (
    "freeze",
    "block my card",
    "dispute status",
    "open dispute",
    "replace card",
    "replace my card",
)

_AGENT_TRANSFER_TOOLS: dict[AgentName, str] = {
    "fraud": "transfer_to_fraud",
    "account_resolution": "transfer_to_account_resolution",
    "triage": "transfer_to_triage",
}


@dataclass(frozen=True)
class RouteResult:
    agent: AgentName
    tool: str | None
    confidence: float
    reason_code: str


def _tool_for_transition(target: AgentName, previous_agent: AgentName) -> str | None:
    if target == previous_agent:
        return None
    return _AGENT_TRANSFER_TOOLS[target]


def route_intent(
    transcript: str,
    strategy: RoutingStrategy,
    previous_agent: AgentName = "triage",
) -> RouteResult:
    if strategy == "single_agent":
        return RouteResult(
            agent="triage",
            tool=None,
            confidence=1.0,
            reason_code="baseline_single_agent",
        )

    normalized = " ".join(transcript.casefold().split())
    has_fraud = any(phrase in normalized for phrase in _FRAUD_PHRASES)
    has_account = any(phrase in normalized for phrase in _ACCOUNT_PHRASES)

    if has_fraud:
        target: AgentName = "fraud"
        confidence = 0.95
        reason_code = "fraud_phrase"
    elif has_account:
        target = "account_resolution"
        confidence = 0.95
        reason_code = "account_phrase"
    else:
        if strategy == "adaptive" and previous_agent != "triage":
            return RouteResult(
                agent=previous_agent,
                tool=None,
                confidence=0.55,
                reason_code="continuation_kept",
            )
        target = "triage"
        confidence = 0.55
        reason_code = "fallback"

    return RouteResult(
        agent=target,
        tool=_tool_for_transition(target, previous_agent),
        confidence=confidence,
        reason_code=reason_code,
    )
