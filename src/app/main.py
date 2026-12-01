from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.errors import register_exception_handlers
from app.api.middleware import RequestContextMiddleware
from app.api.routes import articles, health, imports
from app.config import Settings
from app.db.articles import ArticlesRepository
from app.db.jobs import PostgresBatchWriter, PostgresJobStore
from app.db.locks import make_advisory_lock
from app.db.pool import create_pool, open_pool
from app.logging import configure_logging
from app.runtime import configure_parser_thread_stack
from app.services.importer import Importer
from app.services.job_manager import ImportJobManager


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    settings.import_dir.mkdir(parents=True, exist_ok=True)

    pool = create_pool(settings)
    await open_pool(pool)
    app.state.pool = pool

    job_store = PostgresJobStore(pool)
    importer = Importer(
        settings=settings,
        jobs=job_store,
        writer=PostgresBatchWriter(pool),
    )
    manager = ImportJobManager(
        jobs=job_store,
        importer=importer,
        concurrency=settings.import_worker_concurrency,
        max_attempts=settings.max_job_attempts,
        retry_delay=settings.import_retry_delay,
        operation_timeout=settings.import_db_timeout,
        lock_factory=make_advisory_lock(pool),
    )
    app.state.articles_repo = ArticlesRepository(pool)
    app.state.job_store = job_store
    app.state.job_manager = manager

    await manager.start()
    try:
        yield
    finally:
        await manager.stop()
        await pool.close()


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings or Settings()
    configure_parser_thread_stack()
    configure_logging(level=resolved_settings.log_level, json_logs=resolved_settings.log_json)

    app = FastAPI(
        title="Documents Service",
        description="Upload, store and browse text documents from JSONL files.",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(articles.router, prefix=resolved_settings.api_prefix)
    app.include_router(imports.router, prefix=resolved_settings.api_prefix)
    return app


app = create_app()
