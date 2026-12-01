from datetime import UTC, datetime
from uuid import uuid4

from app.services.models import JobSnapshot


def utcnow() -> datetime:
    return datetime.now(UTC)


def make_job(**overrides: object) -> JobSnapshot:
    defaults: dict[str, object] = {
        "id": uuid4(),
        "status": "pending",
        "file_name": "articles.jsonl",
        "file_path": "/tmp/articles.jsonl",
        "file_size": 0,
        "bytes_read": 0,
        "last_line": 0,
        "lines_processed": 0,
        "created_count": 0,
        "updated_count": 0,
        "skipped_count": 0,
        "failed_count": 0,
        "attempts": 0,
        "error_message": None,
        "created_at": utcnow(),
        "started_at": None,
        "finished_at": None,
    }
    defaults.update(overrides)
    return JobSnapshot(**defaults)  # type: ignore[arg-type]
