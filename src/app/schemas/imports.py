from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.services.models import ErrorEntry, JobSnapshot


class Page[T](BaseModel):
    items: list[T]
    total: int = Field(ge=0)
    limit: int
    offset: int


class ImportCounters(BaseModel):
    created: int = Field(ge=0)
    updated: int = Field(ge=0)
    skipped: int = Field(ge=0)
    failed: int = Field(ge=0)


class ImportProgress(BaseModel):
    bytes_read: int = Field(ge=0)
    bytes_total: int = Field(ge=0)
    percent: float = Field(ge=0, le=100)


class ImportJobOut(BaseModel):
    id: UUID
    status: str
    file_name: str
    file_size: int
    lines_processed: int
    counters: ImportCounters
    progress: ImportProgress
    attempts: int
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

    @classmethod
    def from_snapshot(cls, job: JobSnapshot) -> "ImportJobOut":
        if job.file_size > 0:
            percent = round(min(job.bytes_read / job.file_size, 1.0) * 100, 2)
        elif job.status in {"completed", "completed_with_errors", "failed"}:
            percent = 100.0
        else:
            percent = 0.0
        return cls(
            id=job.id,
            status=job.status,
            file_name=job.file_name,
            file_size=job.file_size,
            lines_processed=job.lines_processed,
            counters=ImportCounters(
                created=job.created_count,
                updated=job.updated_count,
                skipped=job.skipped_count,
                failed=job.failed_count,
            ),
            progress=ImportProgress(
                bytes_read=job.bytes_read,
                bytes_total=job.file_size,
                percent=percent,
            ),
            attempts=job.attempts,
            error_message=job.error_message,
            created_at=job.created_at,
            started_at=job.started_at,
            finished_at=job.finished_at,
        )


class ImportErrorOut(BaseModel):
    id: int
    line_number: int
    error: str
    raw_line: str | None

    @classmethod
    def from_entry(cls, entry: ErrorEntry) -> "ImportErrorOut":
        return cls(
            id=entry.id,
            line_number=entry.line_number,
            error=entry.error,
            raw_line=entry.raw_line,
        )
