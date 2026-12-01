import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

from app.services.importer import PermanentImportError
from app.services.job_manager import ImportJobManager
from tests.factories import make_job


async def wait_for(predicate: object, timeout: float = 3.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():  # type: ignore[operator]
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition was not met in time")


class FakeJobStore:
    def __init__(self, unfinished: list[object] | None = None) -> None:
        self.unfinished = unfinished or []
        self.failures: list[tuple[object, str]] = []
        self.failed: list[tuple[object, str]] = []

    async def list_unfinished(self) -> list[object]:
        return self.unfinished

    async def record_failure(self, job_id: object, message: str) -> int:
        self.failures.append((job_id, message))
        return len(self.failures)

    async def mark_failed(self, job_id: object, message: str) -> None:
        self.failed.append((job_id, message))


class ScriptedImporter:
    def __init__(self, outcomes: list[str] | None = None) -> None:
        self.outcomes = list(outcomes or [])
        self.calls: list[object] = []
        self.cleaned: list[object] = []
        self.orphan_paths: set[str] = set()
        self.done = asyncio.Event()

    async def run(self, job_id: object) -> None:
        self.calls.append(job_id)
        outcome = self.outcomes.pop(0) if self.outcomes else "ok"
        if outcome == "permanent":
            raise PermanentImportError("upload file is gone")
        if outcome == "transient":
            raise RuntimeError("database hiccup")
        self.done.set()

    async def cleanup(self, job_id: object) -> None:
        self.cleaned.append(job_id)

    def cleanup_orphans(self, active_paths: set[str]) -> int:
        self.orphan_paths = active_paths
        return 0


class FlakyFailureStore(FakeJobStore):
    """Fails to record attempts while the database is unavailable."""

    def __init__(self) -> None:
        super().__init__()
        self.failure_calls = 0

    async def record_failure(self, job_id: object, message: str) -> int:
        self.failure_calls += 1
        if self.failure_calls <= 2:
            raise RuntimeError("database is down")
        return await super().record_failure(job_id, message)


class AlwaysFailingFailureStore(FakeJobStore):
    async def record_failure(self, job_id: object, message: str) -> int:
        raise RuntimeError("database is down")


def make_manager(
    *,
    jobs: FakeJobStore,
    importer: ScriptedImporter,
    **kwargs: object,
) -> ImportJobManager:
    options: dict[str, object] = {
        "concurrency": 1,
        "max_attempts": 3,
        "retry_delay": 0,
    }
    options.update(kwargs)
    return ImportJobManager(jobs=jobs, importer=importer, **options)  # type: ignore[arg-type]


async def test_submitted_job_is_processed() -> None:
    jobs = FakeJobStore()
    importer = ScriptedImporter()
    manager = make_manager(jobs=jobs, importer=importer)
    await manager.start()
    try:
        job = make_job()
        await manager.submit(job.id)
        await asyncio.wait_for(importer.done.wait(), timeout=3)
        assert importer.calls == [job.id]
    finally:
        await manager.stop()


async def test_unfinished_jobs_are_recovered_on_start() -> None:
    job = make_job(status="running", lines_processed=10)
    importer = ScriptedImporter()
    manager = make_manager(jobs=FakeJobStore([job]), importer=importer)

    await manager.start()
    try:
        await asyncio.wait_for(importer.done.wait(), timeout=3)
        assert importer.calls == [job.id]
    finally:
        await manager.stop()


async def test_jobs_beyond_retry_limit_are_failed_on_start() -> None:
    job = make_job(attempts=3)
    jobs = FakeJobStore([job])
    importer = ScriptedImporter()
    manager = make_manager(jobs=jobs, importer=importer)

    await manager.start()
    try:
        await wait_for(lambda: bool(jobs.failed))
        assert jobs.failed[0][0] == job.id
        assert importer.calls == []
        assert importer.cleaned == [job.id]
    finally:
        await manager.stop()


async def test_permanent_error_marks_job_failed() -> None:
    jobs = FakeJobStore()
    importer = ScriptedImporter(["permanent"])
    manager = make_manager(jobs=jobs, importer=importer)

    await manager.start()
    try:
        job = make_job()
        await manager.submit(job.id)
        await wait_for(lambda: bool(jobs.failed))
        assert jobs.failures == []
        assert "upload file is gone" in jobs.failed[0][1]
        assert importer.cleaned == [job.id]
    finally:
        await manager.stop()


async def test_transient_error_is_retried() -> None:
    jobs = FakeJobStore()
    importer = ScriptedImporter(["transient", "ok"])
    manager = make_manager(jobs=jobs, importer=importer)

    await manager.start()
    try:
        job = make_job()
        await manager.submit(job.id)
        await asyncio.wait_for(importer.done.wait(), timeout=3)
        assert len(jobs.failures) == 1
        assert jobs.failed == []
        assert importer.calls == [job.id, job.id]
    finally:
        await manager.stop()


async def test_retry_exhaustion_marks_job_failed() -> None:
    jobs = FakeJobStore()
    importer = ScriptedImporter(["transient", "transient", "transient"])
    manager = make_manager(jobs=jobs, importer=importer, max_attempts=3)

    await manager.start()
    try:
        job = make_job()
        await manager.submit(job.id)
        await wait_for(lambda: bool(jobs.failed))
        assert len(jobs.failures) == 3
        assert len(importer.calls) == 3
        assert importer.cleaned == [job.id]
    finally:
        await manager.stop()


async def test_locked_job_is_requeued_and_processed_later() -> None:
    calls = 0

    @asynccontextmanager
    async def lock_available_second_time(job_id: object) -> AsyncIterator[bool]:
        nonlocal calls
        calls += 1
        yield calls > 1

    jobs = FakeJobStore()
    importer = ScriptedImporter()
    manager = make_manager(
        jobs=jobs,
        importer=importer,
        retry_delay=0.01,
        lock_factory=lock_available_second_time,
    )

    await manager.start()
    try:
        job = make_job()
        await manager.submit(job.id)
        await asyncio.wait_for(importer.done.wait(), timeout=3)
        assert calls == 2
        assert importer.calls == [job.id]
    finally:
        await manager.stop()


async def test_locked_job_is_not_processed_while_lock_is_held() -> None:
    @asynccontextmanager
    async def locked_elsewhere(job_id: object) -> AsyncIterator[bool]:
        yield False

    jobs = FakeJobStore()
    importer = ScriptedImporter()
    manager = make_manager(
        jobs=jobs,
        importer=importer,
        retry_delay=0.05,
        lock_factory=locked_elsewhere,
    )

    await manager.start()
    try:
        job = make_job()
        await manager.submit(job.id)
        await asyncio.sleep(0.15)
        assert importer.calls == []
    finally:
        await manager.stop()


async def test_start_is_idempotent() -> None:
    manager = make_manager(jobs=FakeJobStore(), importer=ScriptedImporter())

    await manager.start()
    try:
        workers = len(manager._workers)
        await manager.start()
        assert len(manager._workers) == workers
    finally:
        await manager.stop()


async def test_stop_cancels_workers() -> None:
    manager = make_manager(jobs=FakeJobStore(), importer=ScriptedImporter())

    await manager.start()
    assert manager._workers
    await manager.stop()

    assert manager._workers == []


@pytest.mark.parametrize(("concurrency", "expected"), [(0, 1), (2, 2)])
async def test_concurrency_is_normalized(concurrency: int, expected: int) -> None:
    manager = make_manager(
        jobs=FakeJobStore(), importer=ScriptedImporter(), concurrency=concurrency
    )

    await manager.start()
    try:
        assert len(manager._workers) == expected
    finally:
        await manager.stop()


async def test_database_outage_does_not_fail_the_job() -> None:
    jobs = AlwaysFailingFailureStore()
    importer = ScriptedImporter(["transient"] * 20)
    manager = make_manager(jobs=jobs, importer=importer, max_attempts=1, retry_delay=0)

    await manager.start()
    try:
        job = make_job()
        await manager.submit(job.id)
        await wait_for(lambda: len(importer.calls) >= 5)
        assert jobs.failed == []
        assert jobs.failures == []
    finally:
        await manager.stop()


async def test_worker_survives_failure_recording_outage() -> None:
    jobs = FlakyFailureStore()
    importer = ScriptedImporter(["transient", "transient", "ok"])
    manager = make_manager(jobs=jobs, importer=importer)

    await manager.start()
    try:
        job = make_job()
        await manager.submit(job.id)
        await asyncio.wait_for(importer.done.wait(), timeout=3)
        assert importer.calls == [job.id, job.id, job.id]
        assert jobs.failure_calls == 2
        assert jobs.failed == []
    finally:
        await manager.stop()
