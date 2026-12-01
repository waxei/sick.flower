from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration, read from environment variables / .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "local"
    log_level: str = "INFO"
    log_json: bool = False
    api_prefix: str = "/api/v1"

    database_url: str = "postgresql://app:app@localhost:5432/documents"
    db_pool_min_size: int = 1
    db_pool_max_size: int = 10
    db_pool_timeout: float = 5.0
    db_connect_timeout: int = 5
    db_statement_timeout_ms: int = 30_000

    import_dir: Path = Path("var/imports")
    import_batch_size: int = 500
    import_max_upload_bytes: int = 200 * 1024 * 1024
    import_max_line_bytes: int = 2 * 1024 * 1024
    import_batch_max_bytes: int = 8 * 1024 * 1024
    import_worker_concurrency: int = 1
    import_keep_files: bool = False
    import_retry_delay: float = 1.0
    import_db_timeout: float = 30.0
    max_job_attempts: int = 3
    import_orphan_age_seconds: int = 3600

    @model_validator(mode="after")
    def _validate_pool_capacity(self) -> "Settings":
        # Each active worker keeps one pooled connection for its advisory lock
        # and needs another one for batch writes. Leave at least one spare
        # connection for HTTP requests to avoid a self-inflicted livelock.
        required = self.import_worker_concurrency + 2
        if self.db_pool_max_size < required:
            raise ValueError(
                "DB_POOL_MAX_SIZE must be at least IMPORT_WORKER_CONCURRENCY + 2 "
                f"({required}), got {self.db_pool_max_size}"
            )
        return self
