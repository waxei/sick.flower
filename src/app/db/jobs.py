from typing import Any
from uuid import UUID

import structlog
from psycopg_pool import AsyncConnectionPool

from app.services.models import (
    ArticleRecord,
    BatchCounts,
    ErrorEntry,
    JobSnapshot,
    LineError,
)

logger = structlog.get_logger(__name__)

CREATE_JOB_SQL = """
INSERT INTO import_jobs (file_name, file_path, file_size)
VALUES (%(file_name)s, %(file_path)s, %(file_size)s)
RETURNING *
"""

GET_JOB_SQL = "SELECT * FROM import_jobs WHERE id = %s"

LIST_JOBS_SQL = """
SELECT *, count(*) OVER() AS total
FROM import_jobs
ORDER BY created_at DESC, id DESC
LIMIT %(limit)s OFFSET %(offset)s
"""

COUNT_JOBS_SQL = "SELECT count(*) AS total FROM import_jobs"

UNFINISHED_JOBS_SQL = """
SELECT * FROM import_jobs
WHERE status IN ('pending', 'running')
ORDER BY created_at, id
"""

MARK_RUNNING_SQL = """
UPDATE import_jobs
SET status = 'running',
    started_at = COALESCE(started_at, now()),
    error_message = NULL
WHERE id = %(job_id)s AND status IN ('pending', 'running')
RETURNING *
"""

RECORD_FAILURE_SQL = """
UPDATE import_jobs
SET attempts = attempts + 1,
    status = 'pending',
    error_message = %(message)s
WHERE id = %(job_id)s AND status IN ('pending', 'running')
RETURNING attempts
"""

MARK_FAILED_SQL = """
UPDATE import_jobs
SET status = 'failed',
    finished_at = now(),
    error_message = %(message)s
WHERE id = %(job_id)s AND status IN ('pending', 'running')
"""

FINISH_JOB_SQL = """
UPDATE import_jobs
SET status = CASE WHEN %(failed)s > 0 THEN 'completed_with_errors' ELSE 'completed' END,
    failed_count = %(failed)s,
    bytes_read = %(bytes_read)s,
    last_line = %(last_line)s,
    finished_at = now(),
    error_message = NULL
WHERE id = %(job_id)s AND status IN ('pending', 'running')
"""

LIST_ERRORS_SQL = """
SELECT id, line_number, error, raw_line, count(*) OVER() AS total
FROM import_errors
WHERE job_id = %(job_id)s
ORDER BY line_number, id
LIMIT %(limit)s OFFSET %(offset)s
"""

COUNT_ERRORS_SQL = "SELECT count(*) AS total FROM import_errors WHERE job_id = %s"

UPSERT_SQL = """
INSERT INTO articles (article_id, title, url, text)
SELECT * FROM unnest(
    %(article_ids)s::text[],
    %(titles)s::text[],
    %(urls)s::text[],
    %(texts)s::text[]
)
ON CONFLICT (article_id) DO UPDATE
SET title = excluded.title,
    url = excluded.url,
    text = excluded.text,
    updated_at = now()
WHERE articles.title IS DISTINCT FROM excluded.title
   OR articles.url IS DISTINCT FROM excluded.url
   OR articles.text IS DISTINCT FROM excluded.text
RETURNING (xmax = 0) AS inserted
"""

INSERT_ERROR_SQL = """
INSERT INTO import_errors (job_id, line_number, raw_line, error)
VALUES (%s, %s, %s, %s)
"""

UPDATE_PROGRESS_SQL = """
UPDATE import_jobs
SET bytes_read = %(bytes_read)s,
    last_line = %(last_line)s,
    lines_processed = lines_processed + %(lines)s,
    created_count = created_count + %(created)s,
    updated_count = updated_count + %(updated)s,
    skipped_count = skipped_count + %(skipped)s,
    failed_count = failed_count + %(failed)s
WHERE id = %(job_id)s AND status IN ('pending', 'running')
"""


def _to_snapshot(row: dict[str, Any]) -> JobSnapshot:
    return JobSnapshot(
        id=row["id"],
        status=row["status"],
        file_name=row["file_name"],
        file_path=row["file_path"],
        file_size=row["file_size"],
        bytes_read=row["bytes_read"],
        last_line=row["last_line"],
        lines_processed=row["lines_processed"],
        created_count=row["created_count"],
        updated_count=row["updated_count"],
        skipped_count=row["skipped_count"],
        failed_count=row["failed_count"],
        attempts=row["attempts"],
        error_message=row["error_message"],
        created_at=row["created_at"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
    )


class PostgresJobStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def get(self, job_id: UUID) -> JobSnapshot | None:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(GET_JOB_SQL, (job_id,))
            row = await cursor.fetchone()
        return _to_snapshot(row) if row else None

    async def create(self, *, file_name: str, file_path: str, file_size: int) -> JobSnapshot:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                CREATE_JOB_SQL,
                {"file_name": file_name, "file_path": file_path, "file_size": file_size},
            )
            row = await cursor.fetchone()
        if row is None:
            raise RuntimeError("insert into import_jobs returned no row")
        return _to_snapshot(row)

    async def list_page(self, *, limit: int, offset: int) -> tuple[list[JobSnapshot], int]:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(LIST_JOBS_SQL, {"limit": limit, "offset": offset})
            rows = await cursor.fetchall()
            if rows:
                total = int(rows[0]["total"])
            elif offset:
                cursor = await conn.execute(COUNT_JOBS_SQL)
                row = await cursor.fetchone()
                total = int(row["total"]) if row else 0
            else:
                total = 0
        return [_to_snapshot(row) for row in rows], total

    async def list_unfinished(self) -> list[JobSnapshot]:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(UNFINISHED_JOBS_SQL)
            rows = await cursor.fetchall()
        return [_to_snapshot(row) for row in rows]

    async def mark_running(self, job_id: UUID) -> JobSnapshot | None:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(MARK_RUNNING_SQL, {"job_id": job_id})
            row = await cursor.fetchone()
        return _to_snapshot(row) if row else None

    async def record_failure(self, job_id: UUID, message: str) -> int:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                RECORD_FAILURE_SQL, {"job_id": job_id, "message": message[:2000]}
            )
            row = await cursor.fetchone()
        return int(row["attempts"]) if row else 0

    async def mark_failed(self, job_id: UUID, message: str) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(MARK_FAILED_SQL, {"job_id": job_id, "message": message[:2000]})

    async def finish(
        self,
        job_id: UUID,
        *,
        failed_count: int,
        bytes_read: int,
        last_line: int,
    ) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                FINISH_JOB_SQL,
                {
                    "job_id": job_id,
                    "failed": failed_count,
                    "bytes_read": bytes_read,
                    "last_line": last_line,
                },
            )

    async def list_errors(
        self, job_id: UUID, *, limit: int, offset: int
    ) -> tuple[list[ErrorEntry], int]:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                LIST_ERRORS_SQL, {"job_id": job_id, "limit": limit, "offset": offset}
            )
            rows = await cursor.fetchall()
            if rows:
                total = int(rows[0]["total"])
            elif offset:
                cursor = await conn.execute(COUNT_ERRORS_SQL, (job_id,))
                row = await cursor.fetchone()
                total = int(row["total"]) if row else 0
            else:
                total = 0
        return (
            [
                ErrorEntry(
                    id=row["id"],
                    line_number=row["line_number"],
                    error=row["error"],
                    raw_line=row["raw_line"],
                )
                for row in rows
            ],
            total,
        )


class PostgresBatchWriter:
    """Writes one parsed JSONL batch atomically with its checkpoint."""

    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def write_batch(
        self,
        *,
        job_id: UUID,
        articles: list[ArticleRecord],
        errors: list[LineError],
        dropped_duplicates: int,
        bytes_read: int,
        last_line: int,
        lines_processed: int,
    ) -> BatchCounts:
        async with self._pool.connection() as conn, conn.transaction():
            created = 0
            updated = 0

            if articles:
                cursor = await conn.execute(
                    UPSERT_SQL,
                    {
                        "article_ids": [item.article_id for item in articles],
                        "titles": [item.title for item in articles],
                        "urls": [item.url for item in articles],
                        "texts": [item.text for item in articles],
                    },
                )
                returned = await cursor.fetchall()
                # xmax = 0 identifies freshly inserted rows; the rest were
                # updated by this statement. This stays correct when two
                # service instances import the same file concurrently.
                created = sum(1 for row in returned if row["inserted"])
                updated = len(returned) - created

            skipped = len(articles) - created - updated + dropped_duplicates
            failed = len(errors)

            if errors:
                async with conn.cursor() as cursor:
                    await cursor.executemany(
                        INSERT_ERROR_SQL,
                        [
                            (job_id, error.line_number, error.raw_line, error.error)
                            for error in errors
                        ],
                    )

            await conn.execute(
                UPDATE_PROGRESS_SQL,
                {
                    "job_id": job_id,
                    "bytes_read": bytes_read,
                    "last_line": last_line,
                    "lines": lines_processed,
                    "created": created,
                    "updated": updated,
                    "skipped": skipped,
                    "failed": failed,
                },
            )

        return BatchCounts(created=created, updated=updated, skipped=skipped, failed=failed)
