from fastapi import Depends, Request
from psycopg_pool import AsyncConnectionPool

from app.config import Settings
from app.db.articles import ArticlesRepository
from app.db.jobs import PostgresJobStore
from app.services.job_manager import ImportJobManager


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_pool(request: Request) -> AsyncConnectionPool:
    return request.app.state.pool


def get_articles_repo(pool: AsyncConnectionPool = Depends(get_pool)) -> ArticlesRepository:
    return ArticlesRepository(pool)


def get_job_store(pool: AsyncConnectionPool = Depends(get_pool)) -> PostgresJobStore:
    return PostgresJobStore(pool)


def get_job_manager(request: Request) -> ImportJobManager:
    return request.app.state.job_manager
