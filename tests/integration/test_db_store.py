from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg_pool import AsyncConnectionPool

from app.cli import _run_import
from app.db.jobs import PostgresBatchWriter, PostgresJobStore
from app.services.models import LineError
from tests.integration.helpers import document, jsonl

pytestmark = pytest.mark.integration


async def test_job_failure_lifecycle(pool: AsyncConnectionPool) -> None:
    store = PostgresJobStore(pool)
    job = await store.create(file_name="x.jsonl", file_path="/tmp/x.jsonl", file_size=0)

    assert await store.record_failure(job.id, "boom") == 1
    retried = await store.get(job.id)
    assert retried is not None
    assert retried.status == "pending"
    assert retried.error_message == "boom"

    assert await store.record_failure(job.id, "again") == 2
    await store.mark_failed(job.id, "fatal error")

    failed = await store.get(job.id)
    assert failed is not None
    assert failed.status == "failed"
    assert failed.error_message == "fatal error"
    assert failed.finished_at is not None

    assert await store.mark_running(job.id) is None
    assert await store.record_failure(uuid4(), "unknown") == 0


async def test_batch_with_only_errors_and_error_pagination(
    pool: AsyncConnectionPool,
) -> None:
    store = PostgresJobStore(pool)
    writer = PostgresBatchWriter(pool)
    job = await store.create(file_name="x.jsonl", file_path="/tmp/x.jsonl", file_size=10)

    counts = await writer.write_batch(
        job_id=job.id,
        articles=[],
        errors=[LineError(1, "bad line"), LineError(2, "worse line")],
        dropped_duplicates=0,
        bytes_read=10,
        last_line=2,
        lines_processed=2,
    )

    assert counts.created == 0
    assert counts.failed == 2

    progress = await store.get(job.id)
    assert progress is not None
    assert progress.lines_processed == 2
    assert progress.failed_count == 2
    assert progress.bytes_read == 10
    assert progress.last_line == 2

    first_page, total = await store.list_errors(job.id, limit=1, offset=0)
    assert total == 2
    assert [entry.line_number for entry in first_page] == [1]

    beyond, beyond_total = await store.list_errors(job.id, limit=1, offset=5)
    assert beyond == []
    assert beyond_total == 2


async def test_cli_import(
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("IMPORT_DIR", str(tmp_path / "imports"))
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    path = tmp_path / "cli.jsonl"
    path.write_bytes(jsonl(document("cli-1", "CLI статья")))

    await _run_import(path)

    output = capsys.readouterr().out
    assert "completed" in output
    assert "created=1" in output

    with psycopg.connect(database_url) as connection:
        row = connection.execute("SELECT count(*) FROM articles").fetchone()
    assert row is not None
    assert row[0] == 1
    assert path.exists()
