import argparse
import asyncio
import json
import math
import time
from datetime import UTC, datetime
from typing import Any, Literal, cast

from sqlalchemy import select

from relaycore.config import settings
from relaycore.database import AsyncSessionLocal
from relaycore.models import EvaluationCase, EvaluationResult, EvaluationRun
from relaycore.routing import AgentName, RoutingStrategy, route_intent

AGENTS: tuple[AgentName, ...] = ("triage", "fraud", "account_resolution")
ALL_STRATEGIES: tuple[RoutingStrategy, ...] = ("single_agent", "rule_based", "adaptive")


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * p
    low = math.floor(idx)
    high = math.ceil(idx)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (idx - low)


def _compute_metrics(
    records: list[dict[str, Any]],
) -> dict[str, Any]:
    total = len(records)
    route_correct = sum(1 for r in records if r["route_correct"])
    tool_correct = sum(1 for r in records if r["tool_correct"])
    latencies = [float(r["route_latency_ms"]) for r in records]
    estimated_tokens = sum(int(r["context_tokens"]) for r in records)

    per_agent: dict[str, dict[str, float]] = {}
    for agent in AGENTS:
        tp = sum(
            1 for r in records if r["expected_agent"] == agent and r["predicted_agent"] == agent
        )
        fp = sum(
            1 for r in records if r["expected_agent"] != agent and r["predicted_agent"] == agent
        )
        fn = sum(
            1 for r in records if r["expected_agent"] == agent and r["predicted_agent"] != agent
        )
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2.0 * precision * recall) / (precision + recall) if (precision + recall) > 0 else 0.0
        per_agent[agent] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
        }

    macro_f1 = sum(metrics["f1"] for metrics in per_agent.values()) / len(AGENTS)
    mean_latency = sum(latencies) / total if total > 0 else 0.0
    p95_latency = _percentile(latencies, 0.95)

    return {
        "cases_evaluated": total,
        "route_accuracy": round(route_correct / total, 4) if total > 0 else 0.0,
        "tool_selection_accuracy": round(tool_correct / total, 4) if total > 0 else 0.0,
        "macro_f1": round(macro_f1, 4),
        "per_agent": per_agent,
        "mean_route_latency_ms": round(mean_latency, 4),
        "p95_route_latency_ms": round(p95_latency, 4),
        "estimated_context_tokens": estimated_tokens,
    }


async def run(
    strategy: RoutingStrategy,
    case_limit: int | None = None,
) -> dict[str, Any]:
    limit = case_limit if case_limit is not None else settings.evaluation_default_case_count

    async with AsyncSessionLocal() as db:
        stmt = select(EvaluationCase).order_by(EvaluationCase.case_key.asc()).limit(limit)
        cases = list((await db.execute(stmt)).scalars().all())

        eval_run = EvaluationRun(
            strategy=strategy,
            status="running",
            total_cases=len(cases),
            completed_cases=0,
            report={},
        )
        db.add(eval_run)
        await db.commit()
        run_id = eval_run.id

    try:
        records: list[dict[str, Any]] = []
        result_rows: list[EvaluationResult] = []
        for case in cases:
            previous_agent = cast(
                AgentName,
                (case.metadata_ or {}).get("previous_agent", "triage"),
            )
            start_ns = time.perf_counter_ns()
            decision = route_intent(
                transcript=case.transcript,
                strategy=strategy,
                previous_agent=previous_agent,
            )
            latency_ms = (time.perf_counter_ns() - start_ns) / 1_000_000.0
            context_tokens = math.ceil(len(case.transcript) / 4)

            route_ok = decision.agent == case.expected_agent
            tool_ok = decision.tool == case.expected_tool
            task_complete = route_ok and tool_ok and case.expected_task_complete

            records.append(
                {
                    "expected_agent": case.expected_agent,
                    "predicted_agent": decision.agent,
                    "route_correct": route_ok,
                    "tool_correct": tool_ok,
                    "route_latency_ms": latency_ms,
                    "context_tokens": context_tokens,
                }
            )
            result_rows.append(
                EvaluationResult(
                    run_id=run_id,
                    case_id=case.id,
                    predicted_agent=decision.agent,
                    predicted_tool=decision.tool,
                    route_correct=route_ok,
                    tool_correct=tool_ok,
                    task_complete=task_complete,
                    route_latency_ms=latency_ms,
                    context_tokens=context_tokens,
                )
            )

        report = {"strategy": strategy, **_compute_metrics(records)}

        async with AsyncSessionLocal() as db:
            async with db.begin():
                db.add_all(result_rows)
                persisted_run = (
                    await db.execute(select(EvaluationRun).where(EvaluationRun.id == run_id))
                ).scalar_one()
                persisted_run.completed_cases = len(result_rows)
                persisted_run.report = report
                persisted_run.status = "completed"
                persisted_run.completed_at = datetime.now(UTC)

        return {"run_id": str(run_id), **report}
    except Exception:
        async with AsyncSessionLocal() as db:
            async with db.begin():
                persisted_run = (
                    await db.execute(select(EvaluationRun).where(EvaluationRun.id == run_id))
                ).scalar_one_or_none()
                if persisted_run is not None:
                    persisted_run.status = "failed"
                    persisted_run.completed_at = datetime.now(UTC)
        raise


async def _run_cli(
    strategy: Literal["single_agent", "rule_based", "adaptive", "all"],
    case_limit: int,
) -> dict[str, Any]:
    strategies: tuple[RoutingStrategy, ...] = ALL_STRATEGIES if strategy == "all" else (strategy,)
    runs = [await run(strat, case_limit=case_limit) for strat in strategies]
    return {"runs": runs}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run RelayCore offline routing evaluation")
    parser.add_argument(
        "--strategy",
        choices=("single_agent", "rule_based", "adaptive", "all"),
        default="all",
    )
    parser.add_argument(
        "--case-limit",
        type=int,
        default=settings.evaluation_default_case_count,
    )
    args = parser.parse_args()
    output = asyncio.run(_run_cli(args.strategy, args.case_limit))
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
