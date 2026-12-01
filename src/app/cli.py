import asyncio
from pathlib import Path
from uuid import UUID

import typer

from app.config import Settings
from app.db.jobs import PostgresBatchWriter, PostgresJobStore
from app.db.locks import make_advisory_lock
from app.db.pool import create_pool, open_pool
from app.logging import configure_logging
from app.runtime import configure_parser_thread_stack
from app.services.importer import Importer, PermanentImportError

cli = typer.Typer(add_completion=False)


@cli.callback()
def _root() -> None:
    """Documents service command line tools."""


async def _mark_failed(
    store: PostgresJobStore, importer: Importer, job_id: UUID, message: str
) -> None:
    try:
        await store.mark_failed(job_id, message)
    except Exception:
        typer.echo("could not mark the import job as failed", err=True)
    try:
        await importer.cleanup(job_id)
    except Exception:
        typer.echo("could not remove the uploaded file", err=True)


async def _run_import(path: Path) -> None:
    settings = Settings()
    configure_parser_thread_stack()
    configure_logging(level=settings.log_level, json_logs=settings.log_json)
    settings.import_dir.mkdir(parents=True, exist_ok=True)

    pool = create_pool(settings)
    await open_pool(pool)
    try:
        store = PostgresJobStore(pool)
        importer = Importer(
            settings=settings,
            jobs=store,
            writer=PostgresBatchWriter(pool),
        )
        job = await store.create(
            file_name=path.name,
            file_path=str(path.resolve()),
            file_size=path.stat().st_size,
        )
        typer.echo(f"job {job.id}: importing {path} ({job.file_size} bytes)")

        lock_factory = make_advisory_lock(pool)
        async with lock_factory(job.id) as acquired:
            if not acquired:
                typer.echo(
                    f"job {job.id} is already being processed by another process",
                    err=True,
                )
                raise typer.Exit(code=1)

            try:
                await importer.run(job.id)
            except PermanentImportError as exc:
                await _mark_failed(store, importer, job.id, str(exc))
                typer.echo(f"import failed: {exc}", err=True)
                raise typer.Exit(code=1) from exc
            except Exception as exc:
                await _mark_failed(store, importer, job.id, f"{type(exc).__name__}: {exc}")
                raise

        finished = await store.get(job.id)
        if finished is not None:
            typer.echo(
                f"job {finished.id}: {finished.status} "
                f"lines={finished.lines_processed} "
                f"created={finished.created_count} "
                f"updated={finished.updated_count} "
                f"skipped={finished.skipped_count} "
                f"failed={finished.failed_count}"
            )
    finally:
        await pool.close()


@cli.command("import")
def import_file(
    path: Path = typer.Argument(
        ...,
        exists=True,
        readable=True,
        dir_okay=False,
        help="Path to a JSONL file with documents.",
    ),
) -> None:
    """Import a JSONL file directly from the command line."""

    asyncio.run(_run_import(path))


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
