from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_ENV_PATH = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_ENV_PATH,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Runtime
    app_env: str = "development"
    app_name: str = "RelayCore"
    log_level: str = "INFO"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    web_origin: str = "http://localhost:3000"

    # Backend security
    relaycore_demo_api_key: str = "local-relaycore-demo-key-change-before-deployment"

    # PostgreSQL / pgvector
    database_url: str = "postgresql+asyncpg://relaycore:relaycore@localhost:5432/relaycore"
    postgres_db: str = "relaycore"
    postgres_user: str = "relaycore"
    postgres_password: str = "relaycore"

    # Redis
    redis_url: str = "redis://localhost:6379/0"
    redis_confirmation_ttl_seconds: int = 180
    redis_call_state_ttl_seconds: int = 86400

    # LiveKit self-hosted server
    livekit_url: str = "ws://localhost:7880"
    livekit_api_key: str = "devkey"
    livekit_api_secret: str = "secret"
    livekit_token_ttl_seconds: int = 1800
    livekit_room_prefix: str = "relaycore"
    livekit_agent_name: str = "relaycore-voice"

    # Speech and model providers
    deepgram_api_key: str = ""
    openai_api_key: str = ""
    cartesia_api_key: str = ""
    stt_model: str = "nova-3"
    stt_language: str = "en"
    llm_model: str = "gpt-4.1-mini"
    tts_model: str = "sonic-3"
    tts_voice_id: str = "f786b574-daa5-4673-aa0c-cbe3e8534c02"
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 1536

    # Conversation behavior
    vad_min_silence_duration: float = 0.45
    max_endpointing_delay_seconds: float = 3.0
    max_agent_tool_steps: int = 4
    max_memory_results: int = 4
    max_handoff_context_messages: int = 12

    # PII / data governance
    pii_redaction_enabled: bool = True
    memory_retention_days: int = 180
    allow_raw_transcript_logging: bool = False

    # OpenTelemetry
    otel_service_name: str = "relaycore-voice-worker"
    otel_exporter_otlp_endpoint: str = ""
    otel_exporter_otlp_headers: str = ""
    otel_traces_exporter: str = "none"

    # Evaluation
    evaluation_default_case_count: int = 30
    evaluation_random_seed: int = 1729

    @field_validator("embedding_dimensions")
    @classmethod
    def validate_embedding_dimensions(cls, value: int) -> int:
        if value != 1536:
            raise ValueError("embedding_dimensions must be exactly 1536")
        return value

    @field_validator("livekit_token_ttl_seconds")
    @classmethod
    def validate_livekit_token_ttl(cls, value: int) -> int:
        if value < 300:
            raise ValueError("livekit_token_ttl_seconds must be at least 300")
        return value

    @field_validator("redis_confirmation_ttl_seconds")
    @classmethod
    def validate_redis_confirmation_ttl(cls, value: int) -> int:
        if not 30 <= value <= 600:
            raise ValueError("redis_confirmation_ttl_seconds must be between 30 and 600")
        return value

    @field_validator("allow_raw_transcript_logging")
    @classmethod
    def reject_raw_transcript_logging(cls, value: bool) -> bool:
        if value:
            raise ValueError("allow_raw_transcript_logging must be False")
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings: Settings = get_settings()
