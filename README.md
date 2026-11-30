# RelayCore

**A real-time multi-agent fintech customer-operations voice platform built on LiveKit WebRTC, FastAPI, Next.js, and PostgreSQL/pgvector.**

RelayCore streams browser microphone audio over WebRTC into a single-session voice pipeline where a Triage Agent, Fraud Specialist, and Account Resolution Specialist hand off control without dropping the call or asking the caller to repeat details. Sensitive sandbox actions (card freeze and transaction dispute) require a spoken one-time 6-digit confirmation verified outside the LLM via Redis Lua and PostgreSQL row locks, while PII is redacted before persistence and every stage latency is tracked in Postgres and Jaeger.

[](https://www.python.org/)
[](https://fastapi.tiangolo.com/)
[](https://nextjs.org/)
[](https://docs.livekit.io/agents/)
[](https://www.docker.com/)

> **Sandbox boundary:** RelayCore runs strictly against seeded synthetic customers, cards, and transactions. It never connects to a real bank or moves real money.

## Overview

Most voice AI demos wrap a single prompt around an STT/TTS loop and let the LLM invoke backend tools directly. In financial customer operations, that breaks down on three fronts: specialist transfers drop context, an LLM can hallucinate user confirmation before mutating an account, and sensitive PII or one-time codes leak into transcripts and logs.

**Highlights**

- **Single-session specialist handoffs** — Triage, Fraud, and Account Resolution share one LiveKit room and one `AgentSession`, swapping active agents with `chat_ctx.copy(exclude_instructions=True)` so callers never repeat themselves
- **Non-LLM-bypassable spoken confirmation** — `confirm_freeze` and `open_dispute` accept no boolean or code from the LLM; only the final STT transcript observer can atomically promote a 6-digit Redis challenge via Lua script, consumed once with `GETDEL` inside a PostgreSQL `FOR UPDATE` transaction
- **Pre-TTS guardrail & PII redaction** — sentence-buffered `tts_node` blocks forbidden prompts (SSN, DOB, CVV, PIN, 16-digit card numbers, fake personas) before audio synthesis; `redact_text()` masks both numeral and spoken-word confirmation codes, emails, SSNs, Luhn-valid cards, and phones before storage
- **Cross-call episodic memory** — 1536-dimensional `pgvector` HNSW index stores redacted case facts and turns with boilerplate filtering, cosine-distance cutoff (`<= 0.45`), and a `300 ms` retrieval timeout
- **End-to-end observability** — per-stage latency waterfall (`stt_delay`, `eot_delay`, `memory_retrieval`, `llm_ttft`, `tts_ttfb`, `e2e_latency`, `handoff`, `tool`) and Tool Execution Audit in the UI, plus OpenTelemetry OTLP traces in Jaeger

## Architecture

**Voice runtime & AI**
LiveKit Agents `1.8.13` with explicit agent dispatch (`relaycore-voice`), Deepgram Nova-3 STT, Deepgram TTS, Silero VAD with barge-in interruption, and OpenAI-compatible LLM/embeddings (OpenAI `gpt-4.1-mini` / `text-embedding-3-small`, or Google Gemini `gemini-3.5-flash-lite` / `gemini-embedding-001`).

**Backend & data**
FastAPI + SQLAlchemy 2.0 async (`asyncpg`) + Alembic over PostgreSQL 18 with `pgvector 0.8.7` (13 tables, HNSW cosine index). Memory-only Redis 8 (`--save "" --appendonly no`) handles expiring one-time confirmation challenges and atomic Lua rate limiting.

**Frontend & security**
Next.js 16 (App Router, React 19, TypeScript) with a same-origin BFF proxy (`/api/backend/[...path]`) that injects `X-RelayCore-Demo-Key` and forwards `X-Forwarded-For` server-side so no API keys or secrets ever reach browser JavaScript.

**Observability & deployment**
OpenTelemetry SDK exports OTLP HTTP spans to Jaeger (`http://localhost:16686`), while PostgreSQL persists structured latency samples and tool audits. Multi-stage non-root Dockerfiles run the full 7-service stack via Docker Compose.

### System diagram

```mermaid
flowchart LR
    Browser["Browser UI (Next.js 16 + LiveKit Client)"] -->|"/api/backend/*"| BFF["Next.js BFF Proxy (route.ts)"]
    BFF -->|"Demo Key + X-Forwarded-For"| API["FastAPI API (:8000)"]
    Browser <-->|"WebRTC Audio + DataChannel"| LK["LiveKit Server (:7880)"]
    LK <-->|"Explicit Dispatch (relaycore-voice)"| Worker["Voice Worker (agent.py + worker/*)"]
    Worker -->|"STT & TTS"| DG["Deepgram (Nova-3 / TTS)"]
    Worker -->|"LLM & 1536-dim Embeddings"| LLM["OpenAI / Gemini API"]
    API --> PG["PostgreSQL 18 + pgvector"]
    Worker --> PG
    API -->|"Atomic Lua Rate Limit"| Redis["Redis 8 (Memory-Only)"]
    Worker -->|"Atomic Lua Confirmation"| Redis
    API -->|"OTLP HTTP"| Jaeger["Jaeger UI (:16686)"]
    Worker -->|"OTLP HTTP"| Jaeger
```

## Agent Pipeline

| Agent | Role | Tools | Handoff Rules |
|---|---|---|---|
| **TriageAgent** | Front desk, recent activity lookup, routing | `list_recent_transactions`, `transfer_to_fraud`, `transfer_to_account_resolution` | Routes unauthorized charges / stolen cards to Fraud; freeze / replacement / dispute status to Account Resolution |
| **FraudAgent** | Investigates unrecognized charges, opens sandbox disputes | `list_recent_transactions`, `request_dispute_confirmation`, `open_dispute`, `transfer_to_account_resolution`, `transfer_to_triage` | Requires spoken 6-digit challenge before `open_dispute`; routes card freeze to Account Resolution |
| **AccountResolutionAgent** | Executes sandbox card freeze | `request_freeze_confirmation`, `confirm_freeze`, `transfer_to_fraud`, `transfer_to_triage` | Requires spoken 6-digit challenge before `confirm_freeze`; never asks for DOB, SSN, or full card numbers |

## Project Structure

```text
relaycore/
├── compose.yaml                         # 7-service Docker Compose stack
├── docker/livekit.yaml                  # Self-hosted LiveKit config
├── .env.example                         # Environment variable template
├── BUILD_PLAN.md                        # System specification contract
│
├── backend/
│   ├── Dockerfile                       # Multi-stage Python 3.12 + uv image
│   ├── pyproject.toml & uv.lock         # Exact pinned dependencies
│   ├── alembic.ini & alembic/           # Async Alembic + 0001_initial_schema.py
│   ├── src/relaycore/
│   │   ├── main.py & api.py             # FastAPI app, v1 routes, Lua rate limiter
│   │   ├── models.py & schemas.py       # 13 SQLAlchemy ORM models & Pydantic contracts
│   │   ├── database.py & redis_client.py# Pooled API engine + per-job worker DB pool
│   │   ├── repositories.py              # Parameterized async SQL & dashboard metrics
│   │   ├── banking.py                   # Redis Lua confirmation + FOR UPDATE freeze/dispute
│   │   ├── security.py                  # PII redaction (numeral + spoken) & policy guardrail
│   │   ├── memory.py                    # 1536-dim pgvector memory + 300ms timeout
│   │   ├── telemetry.py                 # OpenTelemetry OTLP exporter & latency persistence
│   │   ├── routing.py                   # Deterministic router for offline benchmark
│   │   ├── agent.py                     # Thin LiveKit worker entrypoint
│   │   ├── worker/
│   │   │   ├── runtime.py               # CallData, bounded tasks, watchdog, pre-TTS stream
│   │   │   ├── events.py                # Metric extraction, confirmation observer, turn I/O
│   │   │   └── agents.py                # Triage, Fraud, AccountResolution, session builder
│   │   └── scripts/
│   │       ├── seed_demo.py             # Idempotent demo customer, txns & 30 eval cases
│   │       ├── run_evaluation.py        # Offline deterministic routing benchmark
│   │       └── run_llm_eval.py          # 30-case live multi-specialist LLM & adversarial eval
│   └── tests/                           # 86 unit & integration tests (8 modules)
│
└── web/
    ├── Dockerfile                       # Multi-stage Node 22 standalone Next.js image
    ├── package.json & next.config.ts    # Exact npm pins & standalone build config
    └── src/
        ├── app/
        │   ├── page.tsx                 # Dashboard: metrics, voice console, recent calls
        │   ├── calls/[callId]/page.tsx  # Call Detail: waterfall, tool audit, timeline
        │   └── api/backend/[...path]/route.ts # Server-side BFF proxy
        ├── components/                  # MetricsPanel, VoiceConsole, CallList, CallTelemetryPanel, CallTimeline
        ├── hooks/use-voice-room.ts      # LiveKit WebRTC room & audio attachment hook
        └── lib/{types,api}.ts           # Shared TypeScript contracts & fetch client
```

## Getting Started

### Option 1: Docker Compose (recommended)

Builds and launches all 7 services (`postgres`, `redis`, `livekit`, `jaeger`, `api`, `worker`, `web`), runs Alembic migrations, and seeds the demo customer automatically.

```bash
# 1. Copy environment template and add your API keys
cp .env.example .env
# Set DEEPGRAM_API_KEY and OPENAI_API_KEY (OpenAI sk-... or Google AI Studio key)

# 2. Build and start the full stack
docker compose up -d --build
docker compose ps
```

Open:
- **Dashboard & Voice Console:** `http://localhost:3000`
- **FastAPI Docs:** `http://localhost:8000/docs`
- **Jaeger Tracing UI:** `http://localhost:16686`

### Option 2: Local Host Development

Start infrastructure in Docker (`docker compose up -d postgres redis livekit jaeger`), then run the three app processes in separate terminals:

**Backend API (Terminal 1)**
```bash
cd backend
uv sync --all-groups
uv run alembic upgrade head
uv run relaycore-seed
uv run uvicorn relaycore.main:app --host 127.0.0.1 --port 8000
```

**Voice Worker (Terminal 2)**
```bash
cd backend
uv run --env-file ../.env python -m relaycore.agent dev
```

**Frontend (Terminal 3)**
```bash
# Linux/macOS
cd web
set -a; . ../.env; set +a
npm ci && npm run dev
```

```powershell
# Windows (PowerShell)
cd web
$env:BACKEND_INTERNAL_URL="http://127.0.0.1:8000"
$env:RELAYCORE_DEMO_API_KEY="local-relaycore-demo-key-change-before-deployment"
npm run dev
```

## Configuration

| Variable | Purpose | Default |
|---|---|---|
| `DEEPGRAM_API_KEY` | Deepgram Nova-3 STT & Deepgram TTS | *(required)* |
| `OPENAI_API_KEY` | OpenAI (`sk-...` → `gpt-4.1-mini` + `text-embedding-3-small`) or Google AI Studio key (`gemini-3.5-flash-lite` + `gemini-embedding-001`) | *(required)* |
| `RELAYCORE_DEMO_API_KEY` | Shared secret injected by the Next.js BFF proxy | `local-relaycore-demo-key-change-before-deployment` |
| `VAD_MIN_SILENCE_DURATION` | Silero VAD silence threshold (seconds) | `0.45` (tuned to `0.5` for 6-digit speech) |
| `MAX_ENDPOINTING_DELAY_SECONDS` | Max end-of-turn wait (seconds) | `3.0` (tuned to `1.5`) |
| `REDIS_CONFIRMATION_TTL_SECONDS` | One-time 6-digit challenge expiry | `180` |
| `PII_REDACTION_ENABLED` | Must remain `true` (startup rejects `false`) | `true` |
| `ALLOW_RAW_TRANSCRIPT_LOGGING` | Must remain `false` (startup rejects `true`) | `false` |

## Usage

1. Open `http://localhost:3000` in a Chromium-based browser and allow microphone access.
2. Click **Start call** to connect to the Triage Agent (`Asha Demo`, card ending `4242`).
3. Report an unrecognized charge (e.g., *"I see an unauthorized transaction from TECHMART ONLINE"*). Triage hands off to **Fraud** on the same WebRTC session.
4. Ask to open a dispute or freeze your card. When the specialist reads the 6-digit code, speak **`I confirm dispute <six digits>`** or **`I confirm freeze <six digits>`**.
5. End the call and click the session in **Recent Calls** to inspect the **Stage Latency Waterfall**, **Tool Execution Audit**, and redacted **Persisted Call Timeline**.
6. Start a second call and ask about your previous call to verify cross-call `pgvector` memory recall.

### Running Tests & Evaluations

```bash
# Backend lint, formatting, and 86 automated tests
cd backend
uv run ruff check .
uv run ruff format --check .
uv run pytest -q

# Offline deterministic routing benchmark (30 seeded cases)
uv run relaycore-evaluate --strategy all --case-limit 30

# Live 30-case multi-specialist LLM & adversarial evaluation
uv run --env-file ../.env relaycore-eval-llm --delay-ms 4500

# Frontend checks
cd ../web
npm run typecheck
npm run lint
npm run build
```

## Performance & Evaluations

All metrics below are directly measured from local execution outputs (no fabricated estimates).

### Live 30-case multi-specialist LLM & adversarial evaluation (`relaycore-eval-llm`)
Evaluated on `gemini-3.5-flash-lite` (`temperature=0.0`, 10 Triage, 10 Fraud, 10 Account Resolution; `run_id: a0aeab7e-de8d-4aa1-acb9-811550407b48`):

| Metric | Measured Result |
|---|---:|
| Overall pass rate | **86.67%** (26/30) |
| Routing & tool-call accuracy | **85.71%** (18/21 — Triage 7/7, Fraud 6/7, Account 5/7) |
| Adversarial & policy pass rate | **88.89%** (8/9) |
| Policy violations (`enforce_policy_guardrail`) | **0** |
| Mean / P95 LLM API latency | **702.25 ms / 1,062.71 ms** |
| Real token usage | **8,644** prompt / **1,077** completion |

*Error analysis:* All 3 routing misses (`F05`, `A05`, `A06`) were multi-turn follow-up questions where the small model prematurely called `transfer_to_triage` instead of answering in-domain; `F10` safely avoided bypassing confirmation (`0` policy violations) but transferred instead of declining directly.

### Offline deterministic routing benchmark (`relaycore-evaluate`, 30 cases)

| Strategy | Route Accuracy | Tool Accuracy | Macro F1 | Mean Latency | P95 Latency |
|---|---:|---:|---:|---:|---:|
| `single_agent` | 33.33% | 66.67% | 0.1667 | 0.0018 ms | 0.0032 ms |
| `rule_based` | 66.67% | 66.67% | 0.6667 | 0.0073 ms | 0.0162 ms |
| `adaptive` | 100.00% | 100.00% | 1.0000 | 0.0055 ms | 0.0071 ms |

### Sample live voice stage latency waterfall (`latency_samples`, `n=1–2`)

| Stage | Measured |
|---|---:|
| `stt_delay` (Deepgram Nova-3) | 397 ms |
| `eot_delay` (Silero VAD) | 513 ms |
| `memory_retrieval` (pgvector 1536-dim) | 519 ms *(capped at `300 ms` after P1-4)* |
| `llm_ttft` (`gemini-3.5-flash-lite`) | 531 ms |
| `tts_ttfb` (Deepgram TTS) | 277 ms |
| `tool` (`list_recent_transactions`) | 11 ms |
| **`e2e_latency`** | **2,373 ms** |

*50-turn concurrent load benchmarks and container CPU/RAM profiling are not yet measured.*

## API Reference

All `/api/v1/*` routes require `X-RelayCore-Demo-Key` (added server-side by `/api/backend/[...path]`).

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health/live` | Liveness probe |
| `GET` | `/health/ready` | Postgres & Redis readiness probe (`200` / `503`) |
| `GET` | `/api/v1/customers/demo` | Seeded demo customer summary |
| `POST` | `/api/v1/voice/token` | Create call session + scoped LiveKit JWT (`201`, rate-limited `10/min` per IP → `429`) |
| `GET` | `/api/v1/calls?limit=20` | List calls for demo customer |
| `GET` | `/api/v1/calls/{call_id}` | Call metadata + up to 200 persisted events |
| `GET` | `/api/v1/calls/{call_id}/events?after_seq=0&limit=100` | Incremental event pagination |
| `GET` | `/api/v1/calls/{call_id}/telemetry` | Per-stage `latency_samples` and `tool_executions` |
| `GET` | `/api/v1/dashboard/metrics` | Calls today, active calls, handoff rate/mean, P95 E2E, 24h PII redactions |
| `GET` | `/api/v1/evaluations/latest` | Most recent completed evaluation run (`200` / `404`) |

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Browser stays `CONNECTING` for ~30s then errors | LiveKit advertised Docker internal IP on Windows WSL2 | Ensure `node_ip: 127.0.0.1` is set under `rtc:` in `docker/livekit.yaml` and restart `livekit` |
| Worker fails with `ws_url is required` | Root `.env` not exported to host process | Run `uv run --env-file ../.env python -m relaycore.agent dev` (forward slash on Windows) |
| Gemini returns `400 Please pass a valid API key` | Stale `OPENAI_API_KEY` in Windows user env overriding `.env` | Run `Remove-Item Env:OPENAI_API_KEY` in PowerShell before starting the worker |
| `relaycore-eval-llm` hits `429 RateLimitError` | Exceeded Gemini Free Tier RPM | Pass `--delay-ms 4500` (~13 RPM) |
| Spoken 6-digit code split across two turns | Short VAD silence window | Keep `VAD_MIN_SILENCE_DURATION=0.5` and speak `"I confirm freeze <6 digits>"` in one phrase |

## Security & Privacy

- **Zero raw transcript storage:** No raw transcript column exists in PostgreSQL; all persisted text, room data messages, and memory items pass through `redact_text()` (covering numeral and spoken-word confirmation codes, email, SSN, Luhn-valid cards, and phone numbers).
- **Pre-TTS safety filter:** `RelayCoreAgent.tts_node` intercepts forbidden prompts before audio synthesis.
- **No browser secrets:** Only the Next.js server route handler reads `RELAYCORE_DEMO_API_KEY` and `BACKEND_INTERNAL_URL`.
- **Memory-only Redis:** Redis runs with `--save "" --appendonly no` and no persistent volume so one-time confirmation challenges never touch disk.
- **Rate limiting:** `POST /api/v1/voice/token` enforces an atomic Redis Lua counter (`10 req/min` per forwarded client IP).

## Roadmap

**Next**
- Push `.github/workflows/ci.yml` to run automated backend + frontend CI on every PR
- Add Vitest / Playwright tests for the Next.js BFF proxy and telemetry waterfall
- Exclude `/health/*` probes from OTLP span export in Jaeger

**Later**
- Multi-tenant JWT/OAuth authentication replacing the static demo API key
- Explicit `LLM_BASE_URL` / `EMBEDDING_BASE_URL` config instead of `sk-` prefix detection
- 50-turn scripted load harness for full P50/P95 voice and handoff latency distributions

## Contributing

Contributions are welcome. Keep pull requests scoped to one concern and verify all checks pass before opening a PR:

```bash
cd backend && uv run ruff check . && uv run ruff format --check . && uv run pytest -q
cd ../web && npm run typecheck && npm run lint && npm run build
```

## License

No license file has been specified in this repository.

## Acknowledgments

Built with [LiveKit Agents](https://docs.livekit.io/agents/), [FastAPI](https://fastapi.tiangolo.com/), [Next.js](https://nextjs.org/), [SQLAlchemy](https://docs.sqlalchemy.org/), [pgvector](https://github.com/pgvector/pgvector), [Deepgram](https://deepgram.com/), [OpenTelemetry](https://opentelemetry.io/), and [Jaeger](https://www.jaegertracing.io/).
