from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

import structlog
from psycopg_pool import AsyncConnectionPool

from app.services.ports import LockFactory

logger = structlog.get_logger(__name__)

TRY_LOCK_SQL = "SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS acquired"
UNLOCK_SQL = "SELECT pg_advisory_unlock(hashtextextended(%s, 0))"


def make_advisory_lock(pool: AsyncConnectionPool) -> LockFactory:
    """Return a factory of PostgreSQL session-level advisory locks per job.

    A dedicated connection is held for the whole job so that concurrent service
    instances do not process the same import twice.
    """

    @asynccontextmanager
    async def advisory_lock(job_id: UUID) -> AsyncIterator[bool]:
        async with pool.connection() as conn:
            cursor = await conn.execute(TRY_LOCK_SQL, (str(job_id),))
            row = await cursor.fetchone()
            acquired = bool(row["acquired"]) if row else False
            if not acquired:
                logger.warning("import_lock_not_acquired", job_id=str(job_id))
            try:
                yield acquired
            finally:
                if acquired:
                    try:
                        await conn.execute(UNLOCK_SQL, (str(job_id),))
                    except Exception:
                        logger.warning("import_lock_release_failed", job_id=str(job_id))

    return advisory_lock
