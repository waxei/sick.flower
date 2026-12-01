import asyncio
import time
from collections.abc import Awaitable
from pathlib import Path
from typing import BinaryIO, TypeVar
from uuid import UUID

import structlog

from app.config import Settings
from app.services.models import BatchCounts, PendingLine
from app.services.parser import parse_lines
from app.services.ports import BatchWriter, JobStore

logger = structlog.get_logger(__name__)

T = TypeVar("T")

TERMINAL_STATUSES = frozenset({"completed", "completed_with_errors", "failed"})


class PermanentImportError(RuntimeError):
    """Failure that must not be retried (for example a missing upload file)."""


class Importer:
    """Streams a JSONL file and commits it in bounded, resumable batches."""

    def __init__(self, *, settings: Settings, jobs: JobStore, writer: BatchWriter) -> None:
        self._settings = settings
        self._jobs = jobs
        self._writer = writer
        self._batch_size = max(settings.import_batch_size, 1)
        self._batch_max_bytes = max(settings.import_batch_max_bytes, 1)
        self._max_line_bytes = max(settings.import_max_line_bytes, 1)
        self._import_dir = settings.import_dir

    async def _db(self, operation: Awaitable[T]) -> T:
        """Run a database operation with a hard deadline.

        Without this, a database restart can leave an in-flight query waiting on
        the operating system TCP timeout, freezing the single import worker.
        """

        async with asyncio.timeout(self._settings.import_db_timeout):
            return await operation

    async def run(self, job_id: UUID) -> None:
        job = await self._db(self._jobs.get(job_id))
        if job is None:
            logger.warning("import_job_missing", job_id=str(job_id))
            return
        if job.status in TERMINAL_STATUSES:
            logger.info("import_job_already_finished", job_id=str(job_id), status=job.status)
            return

        job = await self._db(self._jobs.mark_running(job_id))
        if job is None:
            logger.warning("import_job_not_runnable", job_id=str(job_id))
            return

        path = Path(job.file_path)
        if not path.is_file():
            raise PermanentImportError(f"import file is missing: {path}")

        logger.info(
            "import_started",
            job_id=str(job_id),
            file_name=job.file_name,
            offset=job.bytes_read,
            line=job.last_line,
        )

        failed = job.failed_count
        line_number = job.last_line
        offset = job.bytes_read
        pending: list[PendingLine] = []
        pending_bytes = 0

        with path.open("rb") as handle:
            handle.seek(job.bytes_read)
            while True:
                raw = await asyncio.to_thread(handle.readline, self._max_line_bytes + 1)
                if not raw:
                    break

                line_number += 1
                oversized = len(raw) > self._max_line_bytes
                if oversized and not raw.endswith(b"\n"):
                    await self._discard_rest_of_line(handle)

                pending.append(
                    PendingLine(
                        line_number=line_number,
                        raw=b"" if oversized else raw,
                        offset=handle.tell(),
                        oversized=oversized,
                    )
                )
                pending_bytes += len(raw)
                if len(pending) >= self._batch_size or pending_bytes >= self._batch_max_bytes:
                    counts = await self._flush(job_id, pending)
                    failed += counts.failed
                    offset = pending[-1].offset
                    pending.clear()
                    pending_bytes = 0

            if pending:
                counts = await self._flush(job_id, pending)
                failed += counts.failed
                offset = pending[-1].offset
                pending.clear()

        await self._db(
            self._jobs.finish(
                job_id,
                failed_count=failed,
                bytes_read=offset,
                last_line=line_number,
            )
        )
        self._cleanup(path)
        logger.info(
            "import_finished",
            job_id=str(job_id),
            lines=line_number,
            failed=failed,
            bytes_read=offset,
        )

    def cleanup_orphans(self, active_paths: set[str]) -> int:
        """Delete upload files that no unfinished job references.

        A file is only removed after ``IMPORT_ORPHAN_AGE_SECONDS`` so that an
        upload in progress on another instance is never touched.
        """

        if self._settings.import_keep_files:
            return 0
        removed = 0
        now = time.time()
        try:
            candidates = list(self._import_dir.glob("*.jsonl"))
        except OSError:
            return 0
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
                if str(resolved) in active_paths:
                    continue
                if now - candidate.stat().st_mtime < self._settings.import_orphan_age_seconds:
                    continue
                resolved.unlink(missing_ok=True)
                removed += 1
            except OSError:
                logger.warning("import_orphan_cleanup_failed", path=str(candidate))
        return removed

    async def cleanup(self, job_id: UUID) -> None:
        """Remove the stored upload for a job that reached a terminal state."""

        job = await self._db(self._jobs.get(job_id))
        if job is None:
            return
        self._cleanup(Path(job.file_path))

    async def _flush(self, job_id: UUID, pending: list[PendingLine]) -> BatchCounts:
        articles, errors = await asyncio.to_thread(parse_lines, pending)
        dropped_duplicates = len(pending) - len(articles) - len(errors)
        counts = await self._db(
            self._writer.write_batch(
                job_id=job_id,
                articles=articles,
                errors=errors,
                dropped_duplicates=dropped_duplicates,
                bytes_read=pending[-1].offset,
                last_line=pending[-1].line_number,
                lines_processed=len(pending),
            )
        )
        logger.info(
            "import_batch_committed",
            job_id=str(job_id),
            lines=len(pending),
            created=counts.created,
            updated=counts.updated,
            skipped=counts.skipped,
            failed=counts.failed,
        )
        return counts

    async def _discard_rest_of_line(self, handle: BinaryIO) -> None:
        while True:
            chunk = await asyncio.to_thread(handle.readline, 1024 * 1024)
            if not chunk or chunk.endswith(b"\n"):
                return

    def _cleanup(self, path: Path) -> None:
        if self._settings.import_keep_files:
            return
        try:
            resolved = path.resolve()
            if not resolved.is_relative_to(self._import_dir.resolve()):
                return
            resolved.unlink(missing_ok=True)
        except OSError:
            logger.warning("import_file_cleanup_failed", path=str(path))
