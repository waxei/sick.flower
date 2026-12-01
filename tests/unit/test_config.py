import pytest
from pydantic import ValidationError

from app.config import Settings


def test_defaults(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    for name in (
        "DATABASE_URL",
        "IMPORT_BATCH_SIZE",
        "IMPORT_DIR",
        "LOG_JSON",
        "IMPORT_WORKER_CONCURRENCY",
    ):
        monkeypatch.delenv(name, raising=False)

    settings = Settings(_env_file=None)

    assert settings.import_batch_size == 500
    assert settings.import_max_upload_bytes == 200 * 1024 * 1024
    assert settings.import_worker_concurrency == 1
    assert settings.import_keep_files is False
    assert settings.max_job_attempts == 3
    assert settings.log_json is False
    assert settings.api_prefix == "/api/v1"


def test_environment_overrides(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@example:5432/db")
    monkeypatch.setenv("IMPORT_BATCH_SIZE", "42")
    monkeypatch.setenv("IMPORT_DIR", "/var/data/imports")
    monkeypatch.setenv("LOG_JSON", "true")
    monkeypatch.setenv("IMPORT_WORKER_CONCURRENCY", "4")

    settings = Settings(_env_file=None)

    assert settings.database_url == "postgresql://u:p@example:5432/db"
    assert settings.import_batch_size == 42
    assert str(settings.import_dir) == "/var/data/imports"
    assert settings.log_json is True
    assert settings.import_worker_concurrency == 4


def test_pool_must_have_capacity_for_workers() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            import_worker_concurrency=9,
            db_pool_max_size=10,
        )


def test_pool_capacity_validation_accepts_valid_configuration() -> None:
    settings = Settings(
        _env_file=None,
        import_worker_concurrency=8,
        db_pool_max_size=10,
    )

    assert settings.import_worker_concurrency == 8
