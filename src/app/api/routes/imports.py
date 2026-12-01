import asyncio
from pathlib import Path
from uuid import UUID, uuid4

import structlog
from fastapi import APIRouter, Depends, File, Query, Response, UploadFile

from app.api.deps import get_job_manager, get_job_store, get_settings
from app.api.errors import AppError
from app.config import Settings
from app.db.jobs import PostgresJobStore
from app.schemas.imports import ImportErrorOut, ImportJobOut, Page
from app.services.job_manager import ImportJobManager

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/imports", tags=["imports"])

CHUNK_SIZE = 1024 * 1024
MAX_OFFSET = 2**63 - 1


def _safe_file_name(raw: str | None) -> str:
    candidate = Path((raw or "").replace("\\", "/")).name.strip()
    candidate = "".join(char for char in candidate if char.isprintable())
    if candidate in {"", ".", ".."}:
        return "upload.jsonl"
    return candidate[:255]


async def _store_upload(file: UploadFile, target: Path, max_bytes: int) -> int:
    size = 0
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("wb") as handle:
            while chunk := await file.read(CHUNK_SIZE):
                size += len(chunk)
                if size > max_bytes:
                    raise AppError(
                        413,
                        "file_too_large",
                        f"upload exceeds the limit of {max_bytes} bytes",
                    )
                await asyncio.to_thread(handle.write, chunk)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return size


@router.post("", response_model=ImportJobOut, status_code=202)
async def create_import(
    response: Response,
    file: UploadFile = File(...),
    settings: Settings = Depends(get_settings),
    store: PostgresJobStore = Depends(get_job_store),
    manager: ImportJobManager = Depends(get_job_manager),
) -> ImportJobOut:
    stored_path = settings.import_dir / f"{uuid4().hex}.jsonl"
    file_size = await _store_upload(file, stored_path, settings.import_max_upload_bytes)
    file_name = _safe_file_name(file.filename)

    try:
        job = await store.create(
            file_name=file_name,
            file_path=str(stored_path.resolve()),
            file_size=file_size,
        )
    except BaseException:
        # Do not leave an orphaned upload if the job could not be persisted.
        stored_path.unlink(missing_ok=True)
        raise

    await manager.submit(job.id)

    response.headers["Location"] = f"{settings.api_prefix}/imports/{job.id}"
    logger.info(
        "import_job_created",
        job_id=str(job.id),
        file_name=file_name,
        file_size=file_size,
    )
    return ImportJobOut.from_snapshot(job)


@router.get("", response_model=Page[ImportJobOut])
async def list_imports(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    store: PostgresJobStore = Depends(get_job_store),
) -> Page[ImportJobOut]:
    jobs, total = await store.list_page(limit=limit, offset=offset)
    return Page[ImportJobOut](
        items=[ImportJobOut.from_snapshot(job) for job in jobs],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{job_id}", response_model=ImportJobOut)
async def get_import(
    job_id: UUID,
    store: PostgresJobStore = Depends(get_job_store),
) -> ImportJobOut:
    job = await store.get(job_id)
    if job is None:
        raise AppError(404, "import_not_found", f"import job {job_id} not found")
    return ImportJobOut.from_snapshot(job)


@router.get("/{job_id}/errors", response_model=Page[ImportErrorOut])
async def list_import_errors(
    job_id: UUID,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    store: PostgresJobStore = Depends(get_job_store),
) -> Page[ImportErrorOut]:
    job = await store.get(job_id)
    if job is None:
        raise AppError(404, "import_not_found", f"import job {job_id} not found")

    errors, total = await store.list_errors(job_id, limit=limit, offset=offset)
    return Page[ImportErrorOut](
        items=[ImportErrorOut.from_entry(error) for error in errors],
        total=total,
        limit=limit,
        offset=offset,
    )
