"""Operational endpoints (API spec section 11.5).

GET /health        public liveness probe, touches no dependency.
GET /health/ready  readiness: PostgreSQL and Redis (the Celery broker) must answer.
                   Caddy keeps it on the internal network in production.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

router = APIRouter(tags=["health"])

CHECK_TIMEOUT_SECONDS = 2.0


class Liveness(BaseModel):
    status: Literal["ok"] = "ok"


class Readiness(BaseModel):
    status: Literal["ok", "unavailable"]
    checks: dict[str, Literal["ok", "fail"]]


@router.get("/health", response_model=Liveness)
async def liveness() -> Liveness:
    return Liveness()


async def _check_database(request: Request) -> bool:
    engine: AsyncEngine = request.app.state.db_engine
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    return True


async def _check_redis(request: Request) -> bool:
    return bool(await request.app.state.redis.ping())


async def _run(
    check: Callable[[Request], Awaitable[bool]], request: Request
) -> Literal["ok", "fail"]:
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            ok = await check(request)
    except Exception:
        return "fail"
    return "ok" if ok else "fail"


@router.get("/health/ready", response_model=Readiness)
async def readiness(request: Request, response: Response) -> Readiness:
    database, redis = await asyncio.gather(
        _run(_check_database, request), _run(_check_redis, request)
    )
    checks: dict[str, Literal["ok", "fail"]] = {"database": database, "redis": redis}
    healthy = all(value == "ok" for value in checks.values())
    if not healthy:
        response.status_code = 503
    return Readiness(status="ok" if healthy else "unavailable", checks=checks)
