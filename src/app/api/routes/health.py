from fastapi import APIRouter, Depends
from psycopg_pool import AsyncConnectionPool

from app.api.deps import get_pool, get_settings
from app.api.errors import AppError
from app.config import Settings

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(
    pool: AsyncConnectionPool = Depends(get_pool),
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    try:
        timeout = min(settings.db_pool_timeout, 3.0)
        async with pool.connection(timeout=timeout) as conn:
            await conn.execute("SELECT 1")
    except Exception as exc:
        raise AppError(503, "database_unavailable", "database is not available") from exc
    return {"status": "ok"}
