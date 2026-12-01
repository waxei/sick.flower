import os
from pathlib import Path

import httpx
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from testcontainers.community.postgres import PostgresContainer

from app.config import Settings
from app.db.pool import create_pool, open_pool
from app.main import create_app

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def sqlalchemy_url():
    with PostgresContainer("postgres:18-alpine", driver="psycopg") as container:
        yield container.get_connection_url()


@pytest.fixture(scope="session")
def database_url(sqlalchemy_url: str) -> str:
    dsn = sqlalchemy_url.replace("postgresql+psycopg://", "postgresql://")
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", dsn)

    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = dsn
    try:
        command.upgrade(config, "head")
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous

    return dsn


@pytest.fixture(autouse=True)
def clean_database(database_url: str):
    with psycopg.connect(database_url, autocommit=True) as connection:
        connection.execute("TRUNCATE articles, import_jobs, import_errors RESTART IDENTITY CASCADE")
    yield


@pytest.fixture
def app_settings(database_url: str, tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=database_url,
        import_dir=tmp_path / "imports",
        import_batch_size=3,
        import_worker_concurrency=1,
        import_retry_delay=0,
        log_level="WARNING",
    )


@pytest.fixture
async def app_client(app_settings: Settings):
    app = create_app(app_settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client


@pytest.fixture
async def pool(app_settings: Settings):
    connection_pool = create_pool(app_settings)
    await open_pool(connection_pool)
    try:
        yield connection_pool
    finally:
        await connection_pool.close()
