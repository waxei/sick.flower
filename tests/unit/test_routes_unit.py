from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from psycopg import OperationalError
from psycopg_pool import PoolClosed, PoolTimeout

from app.api.deps import get_articles_repo, get_job_manager, get_job_store, get_pool
from app.config import Settings
from app.main import create_app
from app.services.models import ErrorEntry
from tests.factories import make_job

NOW = datetime(2024, 1, 1, tzinfo=UTC)
ARTICLE = {
    "article_id": "1",
    "title": "Кремний",
    "url": "https://ru.wikipedia.org/wiki?curid=1",
    "text": "Текст",
    "created_at": NOW,
    "updated_at": NOW,
}


class FakeArticlesRepo:
    def __init__(
        self,
        rows: list[dict[str, Any]] | None = None,
        fail: bool = False,
        fail_with: Exception | None = None,
    ) -> None:
        self.rows = rows if rows is not None else [dict(ARTICLE)]
        self.fail = fail
        self.fail_with = fail_with
        self.calls: list[tuple[int, int, str | None]] = []

    async def get(self, article_id: str) -> dict[str, Any] | None:
        for row in self.rows:
            if row["article_id"] == article_id:
                return row
        return None

    async def list(
        self, *, limit: int, offset: int, title: str | None
    ) -> tuple[list[dict[str, Any]], int]:
        self.calls.append((limit, offset, title))
        if self.fail_with is not None:
            raise self.fail_with
        if self.fail:
            raise RuntimeError("database is broken")
        matched = [row for row in self.rows if not title or title.lower() in row["title"].lower()]
        return matched[offset : offset + limit], len(matched)


class FakeJobStore:
    def __init__(self) -> None:
        self.jobs: dict[UUID, Any] = {}
        self.errors: list[ErrorEntry] = []
        self.created: Any | None = None

    async def get(self, job_id: UUID) -> Any | None:
        return self.jobs.get(job_id)

    async def create(self, *, file_name: str, file_path: str, file_size: int) -> Any:
        job = make_job(file_name=file_name, file_path=file_path, file_size=file_size)
        self.jobs[job.id] = job
        self.created = job
        return job

    async def list_page(self, *, limit: int, offset: int) -> tuple[list[Any], int]:
        jobs = list(self.jobs.values())
        return jobs[offset : offset + limit], len(jobs)

    async def list_errors(
        self, job_id: UUID, *, limit: int, offset: int
    ) -> tuple[list[ErrorEntry], int]:
        return self.errors[offset : offset + limit], len(self.errors)


class FailingCreateJobStore(FakeJobStore):
    async def create(self, *, file_name: str, file_path: str, file_size: int) -> Any:
        raise RuntimeError("database is down")


class FakeJobManager:
    def __init__(self) -> None:
        self.submitted: list[UUID] = []

    async def submit(self, job_id: UUID) -> None:
        self.submitted.append(job_id)


class FakeConnection:
    async def execute(self, query: str, params: object = None) -> None:
        return None


class FakePool:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    @asynccontextmanager
    async def connection(self, timeout: float | None = None) -> AsyncIterator[FakeConnection]:
        if self.fail:
            raise RuntimeError("pool is down")
        yield FakeConnection()


@pytest.fixture
async def async_client_factory(tmp_path):  # type: ignore[no-untyped-def]
    created: list[httpx.AsyncClient] = []

    async def factory(
        *,
        repo: FakeArticlesRepo | None = None,
        store: FakeJobStore | None = None,
        manager: FakeJobManager | None = None,
        pool: FakePool | None = None,
        max_upload: int = 10_000,
        raise_app_exceptions: bool = True,
    ) -> httpx.AsyncClient:
        settings = Settings(
            _env_file=None,
            import_dir=tmp_path / "imports",
            import_max_upload_bytes=max_upload,
            log_level="CRITICAL",
        )
        app = create_app(settings)
        app.dependency_overrides[get_articles_repo] = lambda: repo or FakeArticlesRepo()
        app.dependency_overrides[get_job_store] = lambda: store or FakeJobStore()
        app.dependency_overrides[get_job_manager] = lambda: manager or FakeJobManager()
        app.dependency_overrides[get_pool] = lambda: pool or FakePool()
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)
        client = httpx.AsyncClient(transport=transport, base_url="http://test")
        created.append(client)
        return client

    yield factory

    for client in created:
        await client.aclose()


async def test_health_endpoints(async_client_factory) -> None:  # type: ignore[no-untyped-def]
    client = await async_client_factory()

    health = await client.get("/healthz")
    ready = await client.get("/readyz")

    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert ready.status_code == 200


async def test_readiness_reports_database_failure(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    client = await async_client_factory(pool=FakePool(fail=True))

    response = await client.get("/readyz")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"


async def test_list_articles_passes_filters_and_pagination(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    repo = FakeArticlesRepo()
    client = await async_client_factory(repo=repo)

    response = await client.get("/api/v1/articles", params={"limit": 5, "title": " крем "})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["limit"] == 5
    assert body["items"][0]["article_id"] == "1"
    assert repo.calls == [(5, 0, "крем")]


async def test_list_articles_rejects_invalid_pagination(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    client = await async_client_factory()

    response = await client.get("/api/v1/articles", params={"limit": 0})

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["details"]


async def test_get_article_and_not_found(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    client = await async_client_factory()

    found = await client.get("/api/v1/articles/1")
    missing = await client.get("/api/v1/articles/999")

    assert found.status_code == 200
    assert found.json()["text"] == "Текст"
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "article_not_found"


async def test_create_import_stores_file_and_queues_job(
    async_client_factory,
    tmp_path,  # type: ignore[no-untyped-def]
) -> None:
    store = FakeJobStore()
    manager = FakeJobManager()
    client = await async_client_factory(store=store, manager=manager)

    response = await client.post(
        "/api/v1/imports",
        files={"file": ("articles.jsonl", b'{"article_id": "1"}\n', "application/x-ndjson")},
    )

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "pending"
    assert response.headers["location"] == f"/api/v1/imports/{body['id']}"
    assert manager.submitted == [UUID(body["id"])]
    assert store.created.file_name == "articles.jsonl"
    assert list((tmp_path / "imports").glob("*.jsonl"))


async def test_create_import_sanitizes_filename(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    store = FakeJobStore()
    client = await async_client_factory(store=store)

    response = await client.post(
        "/api/v1/imports",
        files={"file": ("..\\..\\evil3.jsonl", b"data\n", "application/x-ndjson")},
    )

    assert response.status_code == 202
    assert store.created.file_name == "evil3.jsonl"


async def test_create_import_truncates_long_filename(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    store = FakeJobStore()
    client = await async_client_factory(store=store)

    response = await client.post(
        "/api/v1/imports",
        files={"file": ("a" * 300 + ".jsonl", b"data\n", "application/x-ndjson")},
    )

    assert response.status_code == 202
    assert len(store.created.file_name) == 255


@pytest.mark.parametrize(
    ("uploaded_name", "expected"),
    [
        ("..", "upload.jsonl"),
        ("   ", "upload.jsonl"),
        ("C:\\Windows\\evil.jsonl", "evil.jsonl"),
    ],
)
async def test_create_import_normalizes_odd_filenames(
    async_client_factory,  # type: ignore[no-untyped-def]
    uploaded_name: str,
    expected: str,
) -> None:
    store = FakeJobStore()
    client = await async_client_factory(store=store)

    response = await client.post(
        "/api/v1/imports",
        files={"file": (uploaded_name, b"data\n", "application/x-ndjson")},
    )

    assert response.status_code == 202
    assert store.created.file_name == expected


def test_safe_file_name_strips_control_characters() -> None:
    from app.api.routes.imports import _safe_file_name

    assert _safe_file_name("a\nb.jsonl") == "ab.jsonl"


async def test_article_id_with_slash_is_addressable(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    row = {**ARTICLE, "article_id": "slash/id"}
    client = await async_client_factory(repo=FakeArticlesRepo([row]))

    response = await client.get("/api/v1/articles/slash/id")

    assert response.status_code == 200
    assert response.json()["article_id"] == "slash/id"


async def test_create_import_removes_upload_when_job_creation_fails(
    async_client_factory,
    tmp_path,  # type: ignore[no-untyped-def]
) -> None:
    client = await async_client_factory(store=FailingCreateJobStore())

    response = await client.post(
        "/api/v1/imports",
        files={"file": ("articles.jsonl", b"data\n", "application/x-ndjson")},
    )

    assert response.status_code == 500
    assert response.headers["x-request-id"]
    assert response.json()["error"]["code"] == "internal_error"
    assert not list((tmp_path / "imports").glob("*.jsonl"))


async def test_create_import_rejects_oversized_upload(
    async_client_factory,
    tmp_path,  # type: ignore[no-untyped-def]
) -> None:
    store = FakeJobStore()
    manager = FakeJobManager()
    client = await async_client_factory(store=store, manager=manager, max_upload=10)

    response = await client.post(
        "/api/v1/imports",
        files={"file": ("big.jsonl", b"x" * 100, "application/x-ndjson")},
    )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "file_too_large"
    assert store.created is None
    assert manager.submitted == []
    assert not list((tmp_path / "imports").glob("*.jsonl"))


async def test_get_import_job_and_errors(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    store = FakeJobStore()
    job = make_job(file_size=100, bytes_read=50, status="running")
    store.jobs[job.id] = job
    store.errors = [ErrorEntry(id=1, line_number=3, error="bad json", raw_line="{")]
    client = await async_client_factory(store=store)

    job_response = await client.get(f"/api/v1/imports/{job.id}")
    errors_response = await client.get(f"/api/v1/imports/{job.id}/errors")

    assert job_response.status_code == 200
    assert job_response.json()["progress"]["percent"] == 50.0
    assert errors_response.status_code == 200
    assert errors_response.json()["items"][0]["line_number"] == 3


async def test_unknown_import_job_returns_404(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    client = await async_client_factory()

    job_response = await client.get(f"/api/v1/imports/{uuid4()}")
    errors_response = await client.get(f"/api/v1/imports/{uuid4()}/errors")

    assert job_response.status_code == 404
    assert job_response.json()["error"]["code"] == "import_not_found"
    assert errors_response.status_code == 404


async def test_list_imports_returns_page(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    store = FakeJobStore()
    store.jobs = {job.id: job for job in [make_job(), make_job(status="completed")]}
    client = await async_client_factory(store=store)

    response = await client.get("/api/v1/imports", params={"limit": 1})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert len(body["items"]) == 1


async def test_request_id_is_echoed(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    client = await async_client_factory()

    response = await client.get("/healthz", headers={"X-Request-ID": "abc-123"})

    assert response.headers["X-Request-ID"] == "abc-123"


@pytest.mark.parametrize(
    "exc",
    [
        OperationalError("connection lost"),
        PoolTimeout("pool is exhausted"),
        PoolClosed("pool is closed"),
    ],
)
async def test_database_errors_map_to_503(
    async_client_factory,  # type: ignore[no-untyped-def]
    exc: Exception,
) -> None:
    client = await async_client_factory(repo=FakeArticlesRepo(fail_with=exc))

    response = await client.get("/api/v1/articles")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert response.headers["x-request-id"]


async def test_invalid_request_id_is_replaced(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    client = await async_client_factory()

    response = await client.get("/healthz", headers={"X-Request-ID": "x" * 200})

    assert response.headers["X-Request-ID"] != "x" * 200
    assert len(response.headers["X-Request-ID"]) == 32


async def test_articles_trailing_slash_redirects(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    client = await async_client_factory()

    response = await client.get("/api/v1/articles/", follow_redirects=False)

    assert response.status_code == 307
    assert response.headers["location"].endswith("/api/v1/articles")


async def test_unhandled_error_returns_json_500(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    client = await async_client_factory(
        repo=FakeArticlesRepo(fail=True), raise_app_exceptions=False
    )

    response = await client.get("/api/v1/articles")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert response.headers["x-request-id"]


async def test_integer_overflow_in_offset_returns_422(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    client = await async_client_factory()
    too_big = 2**63

    articles = await client.get("/api/v1/articles", params={"offset": too_big})
    imports = await client.get("/api/v1/imports", params={"offset": too_big})

    assert articles.status_code == 422
    assert imports.status_code == 422
    assert articles.json()["error"]["code"] == "validation_error"


async def test_nul_characters_in_query_and_path_return_422(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    client = await async_client_factory()

    title = await client.get("/api/v1/articles", params={"title": "\x00"})
    path = await client.get("/api/v1/articles/%00")

    assert title.status_code == 422
    assert path.status_code == 422


async def test_unknown_route_returns_json_404(
    async_client_factory,  # type: ignore[no-untyped-def]
) -> None:
    client = await async_client_factory()

    response = await client.get("/nope")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
