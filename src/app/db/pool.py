from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.config import Settings


def create_pool(settings: Settings) -> AsyncConnectionPool:
    """Create (but do not open) an async connection pool for the given settings."""

    return AsyncConnectionPool(
        conninfo=settings.database_url,
        min_size=settings.db_pool_min_size,
        max_size=settings.db_pool_max_size,
        timeout=settings.db_pool_timeout,
        open=False,
        name="documents-pool",
        kwargs={
            "row_factory": dict_row,
            "application_name": "documents-service",
            "options": f"-c statement_timeout={settings.db_statement_timeout_ms}",
            "connect_timeout": settings.db_connect_timeout,
            # Detect dead connections (for example, a restarted database) quickly
            # instead of waiting for the operating system TCP timeout.
            "keepalives": 1,
            "keepalives_idle": 10,
            "keepalives_interval": 5,
            "keepalives_count": 3,
            "tcp_user_timeout": 15_000,
        },
    )


async def open_pool(pool: AsyncConnectionPool) -> None:
    await pool.open()
    await pool.wait(timeout=10)
