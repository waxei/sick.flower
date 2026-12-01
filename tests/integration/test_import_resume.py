import asyncio
from pathlib import Path
from uuid import uuid4

import pytest
from psycopg_pool import AsyncConnectionPool

from app.config import Settings
from app.db.articles import ArticlesRepository
from app.db.jobs import PostgresBatchWriter, PostgresJobStore
from app.db.locks import make_advisory_lock
from app.services.importer import Importer
from tests.integration.helpers import document, jsonl

pytestmark = pytest.mark.integration


class FailingOnceWriter:
    def __init__(self, inner: PostgresBatchWriter) -> None:
        self._inner = inner
        self.calls = 0

    async def write_batch(self, **kwargs):  # type: ignore[no-untyped-def]
        self.calls += 1
        if self.calls == 2:
            raise RuntimeError("simulated crash")
        return await self._inner.write_batch(**kwargs)


async def test_import_resumes_from_checkpoint_after_failure(
    app_settings: Settings, pool: AsyncConnectionPool, tmp_path: Path
) -> None:
    path = tmp_path / "imports" / "articles.jsonl"
    path.parent.mkdir(parents=True)
    lines = [jsonl(document(str(index))) for index in range(5)]
    data = b"".join(lines)
    path.write_bytes(data)

    settings = app_settings.model_copy(update={"import_batch_size": 2})
    store = PostgresJobStore(pool)
    inner_writer = PostgresBatchWriter(pool)
    importer = Importer(
        settings=settings,
        jobs=store,
        writer=FailingOnceWriter(inner_writer),
    )
    job = await store.create(file_name="articles.jsonl", file_path=str(path), file_size=len(data))

    with pytest.raises(RuntimeError):
        await importer.run(job.id)

    checkpoint = await store.get(job.id)
    assert checkpoint is not None
    assert checkpoint.status == "running"
    assert checkpoint.lines_processed == 2
    assert checkpoint.created_count == 2
    assert checkpoint.bytes_read == len(lines[0]) + len(lines[1])
    assert path.exists()

    await Importer(settings=settings, jobs=store, writer=inner_writer).run(job.id)

    final = await store.get(job.id)
    assert final is not None
    assert final.status == "completed"
    assert final.lines_processed == 5
    assert final.created_count == 5
    assert final.failed_count == 0
    assert final.bytes_read == len(data)

    async with pool.connection() as connection:
        cursor = await connection.execute("SELECT count(*) AS n FROM articles")
        row = await cursor.fetchone()
        assert row is not None
        assert row["n"] == 5

    repo = ArticlesRepository(pool)
    items, total = await repo.list(limit=10, offset=0, title=None)
    assert total == 5
    assert len(items) == 5


async def test_advisory_lock_is_exclusive(pool: AsyncConnectionPool) -> None:
    lock_factory = make_advisory_lock(pool)
    job_id = uuid4()

    async with lock_factory(job_id) as first:
        assert first is True
        async with lock_factory(job_id) as second:
            assert second is False

    async with lock_factory(job_id) as third:
        assert third is True


async def test_import_job_listing_pagination(pool: AsyncConnectionPool) -> None:
    store = PostgresJobStore(pool)
    for index in range(3):
        await store.create(
            file_name=f"file-{index}.jsonl",
            file_path=f"/tmp/file-{index}.jsonl",
            file_size=index,
        )

    jobs, total = await store.list_page(limit=2, offset=0)
    assert total == 3
    assert len(jobs) == 2

    tail, tail_total = await store.list_page(limit=2, offset=5)
    assert tail == []
    assert tail_total == 3


async def test_concurrent_imports_do_not_duplicate_rows(
    app_settings: Settings, pool: AsyncConnectionPool, tmp_path: Path
) -> None:
    path = tmp_path / "imports" / "shared.jsonl"
    path.parent.mkdir(parents=True)
    data = jsonl(*[document(str(index)) for index in range(10)])
    path.write_bytes(data)

    store = PostgresJobStore(pool)
    writer = PostgresBatchWriter(pool)
    first = await store.create(file_name="shared.jsonl", file_path=str(path), file_size=len(data))
    second = await store.create(file_name="shared.jsonl", file_path=str(path), file_size=len(data))

    importer = Importer(settings=app_settings, jobs=store, writer=writer)
    await asyncio.gather(importer.run(first.id), importer.run(second.id))

    first_job = await store.get(first.id)
    second_job = await store.get(second.id)
    assert first_job is not None
    assert second_job is not None
    created = first_job.created_count + second_job.created_count
    updated = first_job.updated_count + second_job.updated_count
    skipped = first_job.skipped_count + second_job.skipped_count
    assert created == 10
    assert created + updated + skipped == 20

    async with pool.connection() as connection:
        cursor = await connection.execute("SELECT count(*) AS n FROM articles")
        row = await cursor.fetchone()
        assert row is not None
        assert row["n"] == 10
