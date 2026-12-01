import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

import structlog

from app.services.importer import PermanentImportError
from app.services.ports import ImportRunner, JobStore, LockFactory

logger = structlog.get_logger(__name__)


@asynccontextmanager
async def _always_locked(job_id: UUID) -> AsyncIterator[bool]:
    yield True


class ImportJobManager:
    """In-process queue of import jobs with bounded concurrency and retries."""

    def __init__(
        self,
        *,
        jobs: JobStore,
        importer: ImportRunner,
        concurrency: int = 1,
        max_attempts: int = 3,
        retry_delay: float = 1.0,
        operation_timeout: float = 30.0,
        lock_factory: LockFactory | None = None,
    ) -> None:
        self._jobs = jobs
        self._importer = importer
        self._concurrency = max(concurrency, 1)
        self._max_attempts = max(max_attempts, 1)
        self._retry_delay = max(retry_delay, 0.0)
        self._operation_timeout = max(operation_timeout, 0.1)
        self._lock_factory = lock_factory or _always_locked
        self._queue: asyncio.Queue[UUID] = asyncio.Queue()
        self._workers: list[asyncio.Task[None]] = []
        self._backoff_attempts: dict[UUID, int] = {}

    async def start(self) -> None:
        if self._workers:
            return

        unfinished = await self._jobs.list_unfinished()
        active_paths = {str(Path(job.file_path).resolve()) for job in unfinished}
        try:
            removed = self._importer.cleanup_orphans(active_paths)
            if removed:
                logger.info("import_orphans_removed", count=removed)
        except Exception:
            logger.exception("import_orphan_cleanup_error")

        for job in unfinished:
            if job.attempts >= self._max_attempts:
                await self._fail(job.id, "exceeded retry limit")
            else:
                self._queue.put_nowait(job.id)

        self._workers = [
            asyncio.create_task(self._worker(index), name=f"import-worker-{index}")
            for index in range(self._concurrency)
        ]
        logger.info(
            "import_manager_started",
            workers=self._concurrency,
            recovered=len(unfinished),
        )

    async def submit(self, job_id: UUID) -> None:
        self._queue.put_nowait(job_id)

    async def stop(self) -> None:
        for worker in self._workers:
            worker.cancel()
        if self._workers:
            await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()

    async def _worker(self, index: int) -> None:
        logger.debug("import_worker_started", worker=index)
        while True:
            job_id = await self._queue.get()
            try:
                await self._process(job_id)
            except asyncio.CancelledError:
                raise
            except PermanentImportError as exc:
                logger.warning("import_permanently_failed", job_id=str(job_id), error=str(exc))
                await self._fail(job_id, str(exc))
            except Exception as exc:
                message = f"{type(exc).__name__}: {exc}"
                logger.exception("import_attempt_failed", job_id=str(job_id))
                await self._handle_failure(job_id, message)
            finally:
                self._queue.task_done()

    async def _process(self, job_id: UUID) -> None:
        async with self._lock_factory(job_id) as acquired:
            if not acquired:
                # The job is being processed elsewhere, or a previous holder
                # died and the lock is about to be released. Re-queue it with
                # backoff instead of stranding it until the next restart.
                logger.warning("import_job_locked_elsewhere", job_id=str(job_id))
                await self._requeue_with_backoff(job_id)
                return
            await self._importer.run(job_id)
        self._backoff_attempts.pop(job_id, None)

    def _backoff_delay(self, attempts: int) -> float:
        if not self._retry_delay:
            return 0.0
        return min(self._retry_delay * 2 ** min(attempts - 1, 5), 30.0)

    async def _requeue_with_backoff(self, job_id: UUID) -> None:
        attempts = self._backoff_attempts.get(job_id, 0) + 1
        self._backoff_attempts[job_id] = attempts
        delay = self._backoff_delay(attempts)
        if delay:
            await asyncio.sleep(delay)
        self._queue.put_nowait(job_id)

    async def _handle_failure(self, job_id: UUID, message: str) -> None:
        try:
            async with asyncio.timeout(self._operation_timeout):
                attempts = await self._jobs.record_failure(job_id, message)
        except Exception:
            # The database itself is unavailable. This is not a failure of the
            # document: do not consume MAX_JOB_ATTEMPTS and never mark the job
            # failed. Keep retrying with capped exponential backoff until the
            # database is reachable again.
            attempts = self._backoff_attempts.get(job_id, 0) + 1
            logger.exception(
                "import_failure_not_recorded",
                job_id=str(job_id),
                outage_attempt=attempts,
                retry_in=self._backoff_delay(attempts),
            )
            self._backoff_attempts[job_id] = attempts
            delay = self._backoff_delay(attempts)
            if delay:
                await asyncio.sleep(delay)
            self._queue.put_nowait(job_id)
            return

        self._backoff_attempts.pop(job_id, None)
        if attempts >= self._max_attempts:
            await self._fail(job_id, message)
            return

        if self._retry_delay:
            await asyncio.sleep(self._retry_delay * attempts)
        self._queue.put_nowait(job_id)

    async def _fail(self, job_id: UUID, message: str) -> None:
        try:
            async with asyncio.timeout(self._operation_timeout):
                await self._jobs.mark_failed(job_id, message)
        except Exception:
            logger.exception("import_mark_failed_failed", job_id=str(job_id))
        try:
            async with asyncio.timeout(self._operation_timeout):
                await self._importer.cleanup(job_id)
        except Exception:
            logger.warning("import_file_cleanup_failed", job_id=str(job_id))
        self._backoff_attempts.pop(job_id, None)
