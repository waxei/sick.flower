from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ArticleRecord:
    article_id: str
    title: str
    url: str
    text: str


@dataclass(frozen=True, slots=True)
class LineError:
    line_number: int
    error: str
    raw_line: str | None = None


@dataclass(frozen=True, slots=True)
class BatchCounts:
    created: int = 0
    updated: int = 0
    skipped: int = 0
    failed: int = 0


@dataclass(frozen=True, slots=True)
class PendingLine:
    line_number: int
    raw: bytes
    offset: int
    oversized: bool = False


@dataclass(frozen=True, slots=True)
class JobSnapshot:
    id: UUID
    status: str
    file_name: str
    file_path: str
    file_size: int
    bytes_read: int
    last_line: int
    lines_processed: int
    created_count: int
    updated_count: int
    skipped_count: int
    failed_count: int
    attempts: int
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


@dataclass(frozen=True, slots=True)
class ErrorEntry:
    id: int
    line_number: int
    error: str
    raw_line: str | None


__all__ = [
    "ArticleRecord",
    "BatchCounts",
    "ErrorEntry",
    "JobSnapshot",
    "LineError",
    "PendingLine",
]
