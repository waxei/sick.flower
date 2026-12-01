from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from typing import Protocol
from uuid import UUID

from app.services.models import (
    ArticleRecord,
    BatchCounts,
    ErrorEntry,
    JobSnapshot,
    LineError,
)


class JobStore(Protocol):
    """Persistence operations required by the import pipeline."""

    async def get(self, job_id: UUID) -> JobSnapshot | None: ...

    async def create(self, *, file_name: str, file_path: str, file_size: int) -> JobSnapshot: ...

    async def list_page(self, *, limit: int, offset: int) -> tuple[list[JobSnapshot], int]: ...

    async def list_unfinished(self) -> list[JobSnapshot]: ...

    async def mark_running(self, job_id: UUID) -> JobSnapshot | None: ...

    async def record_failure(self, job_id: UUID, message: str) -> int: ...

    async def mark_failed(self, job_id: UUID, message: str) -> None: ...

    async def finish(
        self,
        job_id: UUID,
        *,
        failed_count: int,
        bytes_read: int,
        last_line: int,
    ) -> None: ...

    async def list_errors(
        self, job_id: UUID, *, limit: int, offset: int
    ) -> tuple[list[ErrorEntry], int]: ...


class BatchWriter(Protocol):
    """Atomically persists a parsed batch together with its checkpoint."""

    async def write_batch(
        self,
        *,
        job_id: UUID,
        articles: Sequence[ArticleRecord],
        errors: Sequence[LineError],
        dropped_duplicates: int,
        bytes_read: int,
        last_line: int,
        lines_processed: int,
    ) -> BatchCounts: ...


class ImportRunner(Protocol):
    async def run(self, job_id: UUID) -> None: ...

    async def cleanup(self, job_id: UUID) -> None: ...

    def cleanup_orphans(self, active_paths: set[str]) -> int: ...


LockFactory = Callable[[UUID], AbstractAsyncContextManager[bool]]
