import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from relaycore.api import router as api_router
from relaycore.config import settings
from relaycore.database import engine, ping_database
from relaycore.redis_client import close_redis, ping_redis
from relaycore.schemas import ErrorResponse
from relaycore.telemetry import configure_telemetry

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    configure_telemetry()
    try:
        yield
    finally:
        await close_redis()
        await engine.dispose()


app = FastAPI(title="RelayCore API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.web_origin],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-RelayCore-Demo-Key"],
)


@app.exception_handler(HTTPException)
async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
    if isinstance(exc.detail, dict) and "detail" in exc.detail and "code" in exc.detail:
        payload = ErrorResponse(
            detail=str(exc.detail["detail"]),
            code=str(exc.detail["code"]),
        )
    else:
        payload = ErrorResponse(
            detail=str(exc.detail) if exc.detail else "Request failed",
            code=f"HTTP_{exc.status_code}",
        )
    return JSONResponse(status_code=exc.status_code, content=payload.model_dump())


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    _request: Request,
    _exc: RequestValidationError,
) -> JSONResponse:
    payload = ErrorResponse(
        detail="Request validation failed",
        code="VALIDATION_ERROR",
    )
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content=payload.model_dump(),
    )


@app.exception_handler(Exception)
async def generic_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    request_id = uuid4().hex
    logger.error(
        "Unhandled API exception: error=%s request_id=%s",
        type(exc).__name__,
        request_id,
    )
    payload = ErrorResponse(
        detail="Internal server error",
        code="INTERNAL_ERROR",
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=payload.model_dump(),
    )


@app.get("/health/live")
async def health_live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready")
async def health_ready() -> JSONResponse:
    db_ok = await ping_database()
    redis_ok = await ping_redis()
    if db_ok and redis_ok:
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ready", "database": True, "redis": True},
        )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "not_ready", "database": db_ok, "redis": redis_ok},
    )


app.include_router(api_router)
