import json
from dataclasses import replace
from pathlib import Path

import pytest

from app.config import Settings
from app.services.importer import Importer, PermanentImportError
from app.services.models import BatchCounts
from tests.factories import make_job


def record(article_id: str, title: str = "Заголовок") -> bytes:
    return json.dumps(
        {
            "article_id": article_id,
            "title": title,
            "url": f"https://ru.wikipedia.org/wiki?curid={article_id}",
            "text": "Текст",
        },
        ensure_ascii=False,
    ).encode()


def make_settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "database_url": "postgresql://unused/unused",
        "import_dir": tmp_path / "imports",
        "import_batch_size": 10,
        "import_max_line_bytes": 4096,
        "import_keep_files": False,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


class FakeJobs:
    def __init__(self, job: object) -> None:
        self.job = job
        self.mark_running_calls: list[object] = []
        self.finish_calls: list[dict[str, object]] = []
        self.mark_running_result: object | None = True

    async def get(self, job_id: object) -> object:
        return self.job

    async def mark_running(self, job_id: object) -> object:
        self.mark_running_calls.append(job_id)
        if self.mark_running_result is not True:
            return self.mark_running_result
        self.job = replace(self.job, status="running")
        return self.job

    async def finish(
        self,
        job_id: object,
        *,
        failed_count: int,
        bytes_read: int,
        last_line: int,
    ) -> None:
        self.finish_calls.append(
            {
                "failed_count": failed_count,
                "bytes_read": bytes_read,
                "last_line": last_line,
            }
        )
        self.job = replace(
            self.job,
            status="completed",
            failed_count=failed_count,
            bytes_read=bytes_read,
            last_line=last_line,
        )


class RecordingWriter:
    def __init__(self) -> None:
        self.batches: list[dict[str, object]] = []

    async def write_batch(self, **kwargs: object) -> BatchCounts:
        self.batches.append(kwargs)
        return BatchCounts(
            created=len(kwargs["articles"]),
            skipped=int(kwargs["dropped_duplicates"]),
            failed=len(kwargs["errors"]),
        )


def write_file(path: Path, lines: list[bytes]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = b"\n".join(lines) + b"\n"
    path.write_bytes(data)
    return len(data)


async def test_imports_file_in_batches(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, import_batch_size=2)
    path = tmp_path / "imports" / "articles.jsonl"
    lines = [record("1"), record("2"), record("3")]
    size = write_file(path, lines)
    jobs = FakeJobs(make_job(file_path=str(path), file_size=size))
    writer = RecordingWriter()

    await Importer(settings=settings, jobs=jobs, writer=writer).run(jobs.job.id)

    assert [len(batch["articles"]) for batch in writer.batches] == [2, 1]
    assert writer.batches[0]["bytes_read"] == len(lines[0]) + len(lines[1]) + 2
    assert writer.batches[1]["bytes_read"] == size
    assert writer.batches[0]["lines_processed"] == 2
    assert jobs.finish_calls == [{"failed_count": 0, "bytes_read": size, "last_line": 3}]
    assert not path.exists()


async def test_import_records_errors_and_completes(tmp_path: Path) -> None:
    path = tmp_path / "imports" / "articles.jsonl"
    lines = [record("1"), b"{broken", b"   "]
    size = write_file(path, lines)
    jobs = FakeJobs(make_job(file_path=str(path), file_size=size))
    writer = RecordingWriter()

    await Importer(settings=make_settings(tmp_path), jobs=jobs, writer=writer).run(jobs.job.id)

    assert len(writer.batches) == 1
    batch = writer.batches[0]
    assert len(batch["articles"]) == 1
    assert len(batch["errors"]) == 2
    assert jobs.finish_calls[0]["failed_count"] == 2
    assert jobs.job.status == "completed"


async def test_import_deduplicates_within_batch(tmp_path: Path) -> None:
    path = tmp_path / "imports" / "articles.jsonl"
    lines = [record("1", "старый"), record("1", "новый")]
    size = write_file(path, lines)
    jobs = FakeJobs(make_job(file_path=str(path), file_size=size))
    writer = RecordingWriter()

    await Importer(settings=make_settings(tmp_path), jobs=jobs, writer=writer).run(jobs.job.id)

    batch = writer.batches[0]
    assert len(batch["articles"]) == 1
    assert batch["articles"][0].title == "новый"
    assert batch["dropped_duplicates"] == 1


async def test_import_resumes_from_checkpoint(tmp_path: Path) -> None:
    path = tmp_path / "imports" / "articles.jsonl"
    lines = [record("1"), record("2"), record("3")]
    size = write_file(path, lines)
    offset = len(lines[0]) + 1
    jobs = FakeJobs(make_job(file_path=str(path), file_size=size, bytes_read=offset, last_line=1))
    writer = RecordingWriter()

    await Importer(settings=make_settings(tmp_path), jobs=jobs, writer=writer).run(jobs.job.id)

    assert len(writer.batches) == 1
    batch = writer.batches[0]
    assert [article.article_id for article in batch["articles"]] == ["2", "3"]
    assert batch["last_line"] == 3
    assert jobs.finish_calls[0]["bytes_read"] == size


async def test_import_of_empty_file_finishes(tmp_path: Path) -> None:
    path = tmp_path / "imports" / "empty.jsonl"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    jobs = FakeJobs(make_job(file_path=str(path), file_size=0))
    writer = RecordingWriter()

    await Importer(settings=make_settings(tmp_path), jobs=jobs, writer=writer).run(jobs.job.id)

    assert writer.batches == []
    assert jobs.finish_calls == [{"failed_count": 0, "bytes_read": 0, "last_line": 0}]


async def test_import_skips_already_finished_job(tmp_path: Path) -> None:
    path = tmp_path / "imports" / "articles.jsonl"
    write_file(path, [record("1")])
    jobs = FakeJobs(make_job(file_path=str(path), status="completed"))
    writer = RecordingWriter()

    await Importer(settings=make_settings(tmp_path), jobs=jobs, writer=writer).run(jobs.job.id)

    assert jobs.mark_running_calls == []
    assert writer.batches == []


async def test_import_skips_unknown_job(tmp_path: Path) -> None:
    jobs = FakeJobs(make_job())
    jobs.job = None
    writer = RecordingWriter()

    await Importer(settings=make_settings(tmp_path), jobs=jobs, writer=writer).run(make_job().id)

    assert jobs.mark_running_calls == []
    assert writer.batches == []


async def test_import_skips_job_that_cannot_be_started(tmp_path: Path) -> None:
    jobs = FakeJobs(make_job())
    jobs.mark_running_result = None
    writer = RecordingWriter()

    await Importer(settings=make_settings(tmp_path), jobs=jobs, writer=writer).run(jobs.job.id)

    assert jobs.finish_calls == []
    assert writer.batches == []


async def test_import_missing_file_is_permanent_error(tmp_path: Path) -> None:
    jobs = FakeJobs(make_job(file_path=str(tmp_path / "missing.jsonl")))

    with pytest.raises(PermanentImportError):
        await Importer(settings=make_settings(tmp_path), jobs=jobs, writer=RecordingWriter()).run(
            jobs.job.id
        )


async def test_oversized_line_is_recorded_as_error(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, import_max_line_bytes=32)
    path = tmp_path / "imports" / "long.jsonl"
    size = write_file(path, [b"x" * 100])
    jobs = FakeJobs(make_job(file_path=str(path), file_size=size))
    writer = RecordingWriter()

    await Importer(settings=settings, jobs=jobs, writer=writer).run(jobs.job.id)

    batch = writer.batches[0]
    assert batch["articles"] == []
    assert batch["errors"][0].error == "line exceeds maximum length"
    assert jobs.finish_calls[0]["failed_count"] == 1


async def test_oversized_line_does_not_swallow_next_line(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, import_max_line_bytes=160)
    long_line = b"y" * 200
    valid_line = record("1")
    path = tmp_path / "imports" / "long.jsonl"
    size = write_file(path, [long_line, valid_line])
    jobs = FakeJobs(make_job(file_path=str(path), file_size=size))
    writer = RecordingWriter()

    await Importer(settings=settings, jobs=jobs, writer=writer).run(jobs.job.id)

    batch = writer.batches[0]
    assert [article.article_id for article in batch["articles"]] == ["1"]
    assert len(batch["errors"]) == 1
    assert batch["last_line"] == 2
    assert jobs.finish_calls[0]["bytes_read"] == size


async def test_import_keeps_file_when_configured(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, import_keep_files=True)
    path = tmp_path / "imports" / "articles.jsonl"
    size = write_file(path, [record("1")])
    jobs = FakeJobs(make_job(file_path=str(path), file_size=size))

    await Importer(settings=settings, jobs=jobs, writer=RecordingWriter()).run(jobs.job.id)

    assert path.exists()


async def test_import_does_not_delete_files_outside_import_dir(tmp_path: Path) -> None:
    path = tmp_path / "outside.jsonl"
    size = write_file(path, [record("1")])
    jobs = FakeJobs(make_job(file_path=str(path), file_size=size))

    await Importer(settings=make_settings(tmp_path), jobs=jobs, writer=RecordingWriter()).run(
        jobs.job.id
    )

    assert path.exists()


async def test_cleanup_errors_are_swallowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = make_settings(tmp_path)
    path = tmp_path / "imports" / "articles.jsonl"
    size = write_file(path, [record("1")])
    jobs = FakeJobs(make_job(file_path=str(path), file_size=size))

    def broken_unlink(self: Path, missing_ok: bool = False) -> None:
        raise OSError("disk error")

    monkeypatch.setattr(Path, "unlink", broken_unlink)

    await Importer(settings=settings, jobs=jobs, writer=RecordingWriter()).run(jobs.job.id)

    assert jobs.finish_calls


async def test_cleanup_removes_uploaded_file(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    path = tmp_path / "imports" / "articles.jsonl"
    size = write_file(path, [record("1")])
    jobs = FakeJobs(make_job(file_path=str(path), file_size=size, status="completed"))
    importer = Importer(settings=settings, jobs=jobs, writer=RecordingWriter())

    await importer.cleanup(jobs.job.id)

    assert not path.exists()


async def test_cleanup_ignores_missing_job(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    jobs = FakeJobs(make_job())
    jobs.job = None
    importer = Importer(settings=settings, jobs=jobs, writer=RecordingWriter())

    await importer.cleanup(make_job().id)


async def test_batch_is_flushed_by_byte_budget(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, import_batch_size=1000, import_batch_max_bytes=100)
    path = tmp_path / "imports" / "articles.jsonl"
    lines = [record("1"), record("2"), record("3")]
    size = write_file(path, lines)
    jobs = FakeJobs(make_job(file_path=str(path), file_size=size))
    writer = RecordingWriter()

    await Importer(settings=settings, jobs=jobs, writer=writer).run(jobs.job.id)

    assert [len(batch["articles"]) for batch in writer.batches] == [1, 1, 1]


def test_cleanup_orphans_removes_only_stale_unreferenced_files(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, import_orphan_age_seconds=0)
    import_dir = settings.import_dir
    import_dir.mkdir(parents=True)
    orphan = import_dir / "orphan.jsonl"
    active = import_dir / "active.jsonl"
    orphan.write_bytes(b"orphan")
    active.write_bytes(b"active")
    importer = Importer(settings=settings, jobs=FakeJobs(make_job()), writer=RecordingWriter())

    removed = importer.cleanup_orphans({str(active.resolve())})

    assert removed == 1
    assert not orphan.exists()
    assert active.exists()


def test_cleanup_orphans_respects_keep_files(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, import_orphan_age_seconds=0, import_keep_files=True)
    settings.import_dir.mkdir(parents=True)
    orphan = settings.import_dir / "orphan.jsonl"
    orphan.write_bytes(b"orphan")
    importer = Importer(settings=settings, jobs=FakeJobs(make_job()), writer=RecordingWriter())

    assert importer.cleanup_orphans(set()) == 0
    assert orphan.exists()
