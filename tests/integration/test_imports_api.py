import json
from pathlib import Path

import httpx
import pytest

from tests.integration.helpers import document, jsonl, wait_for_job

pytestmark = pytest.mark.integration


async def test_full_import_flow_and_idempotent_reimport(
    app_client: httpx.AsyncClient, tmp_path: Path
) -> None:
    data = jsonl(document("1", "Кремний"), document("2", "Диоксид кремния"))

    response = await app_client.post(
        "/api/v1/imports",
        files={"file": ("articles.jsonl", data, "application/x-ndjson")},
    )

    assert response.status_code == 202
    created_job = response.json()
    assert created_job["status"] == "pending"
    assert response.headers["location"] == f"/api/v1/imports/{created_job['id']}"

    job = await wait_for_job(app_client, created_job["id"])
    assert job["status"] == "completed"
    assert job["counters"] == {"created": 2, "updated": 0, "skipped": 0, "failed": 0}
    assert job["lines_processed"] == 2
    assert job["progress"]["percent"] == 100.0
    assert job["finished_at"] is not None
    assert not list((tmp_path / "imports").glob("*.jsonl"))

    listing = await app_client.get("/api/v1/articles", params={"title": "кремн"})
    assert listing.status_code == 200
    assert listing.json()["total"] == 2

    detail = await app_client.get("/api/v1/articles/1")
    assert detail.status_code == 200
    assert detail.json()["title"] == "Кремний"
    assert detail.json()["text"] == "Текст статьи"

    missing = await app_client.get("/api/v1/articles/does-not-exist")
    assert missing.status_code == 404

    second = await app_client.post(
        "/api/v1/imports",
        files={"file": ("articles.jsonl", data, "application/x-ndjson")},
    )
    second_job = await wait_for_job(app_client, second.json()["id"])
    assert second_job["counters"] == {"created": 0, "updated": 0, "skipped": 2, "failed": 0}

    jobs = await app_client.get("/api/v1/imports")
    assert jobs.status_code == 200
    assert jobs.json()["total"] == 2


async def test_reimport_updates_changed_documents(app_client: httpx.AsyncClient) -> None:
    await app_client.post(
        "/api/v1/imports",
        files={"file": ("one.jsonl", jsonl(document("1", "Старый")), "application/x-ndjson")},
    )
    first = (await app_client.get("/api/v1/imports")).json()["items"][0]
    await wait_for_job(app_client, first["id"])

    await app_client.post(
        "/api/v1/imports",
        files={
            "file": (
                "two.jsonl",
                jsonl({**document("1", "Новый"), "text": "Обновлённый текст"}),
                "application/x-ndjson",
            )
        },
    )
    second = (await app_client.get("/api/v1/imports")).json()["items"][0]
    job = await wait_for_job(app_client, second["id"])

    assert job["counters"] == {"created": 0, "updated": 1, "skipped": 0, "failed": 0}
    detail = await app_client.get("/api/v1/articles/1")
    assert detail.json()["title"] == "Новый"
    assert detail.json()["text"] == "Обновлённый текст"


async def test_import_reports_invalid_records(app_client: httpx.AsyncClient) -> None:
    data = jsonl(document("1", "Валидный")) + b"{not json\n" + b'{"article_id": "2"}\n'

    response = await app_client.post(
        "/api/v1/imports",
        files={"file": ("broken.jsonl", data, "application/x-ndjson")},
    )
    job = await wait_for_job(app_client, response.json()["id"])

    assert job["status"] == "completed_with_errors"
    assert job["counters"] == {"created": 1, "updated": 0, "skipped": 0, "failed": 2}

    errors = await app_client.get(f"/api/v1/imports/{job['id']}/errors")
    assert errors.status_code == 200
    body = errors.json()
    assert body["total"] == 2
    assert [item["line_number"] for item in body["items"]] == [2, 3]
    assert "invalid JSON" in body["items"][0]["error"]
    assert body["items"][0]["raw_line"] == "{not json"

    page = await app_client.get(
        f"/api/v1/imports/{job['id']}/errors", params={"limit": 1, "offset": 1}
    )
    assert page.json()["items"][0]["line_number"] == 3


async def test_empty_file_completes_successfully(app_client: httpx.AsyncClient) -> None:
    response = await app_client.post(
        "/api/v1/imports",
        files={"file": ("empty.jsonl", b"", "application/x-ndjson")},
    )

    assert response.status_code == 202
    job = await wait_for_job(app_client, response.json()["id"])
    assert job["status"] == "completed"
    assert job["lines_processed"] == 0
    assert job["progress"]["percent"] == 100.0


async def test_pagination_and_literal_wildcard_search(
    app_client: httpx.AsyncClient,
) -> None:
    data = jsonl(
        document("1", "100% кремний"),
        document("2", "кремний чистый"),
        document("3", "100 кремний"),
    )
    response = await app_client.post(
        "/api/v1/imports",
        files={"file": ("search.jsonl", data, "application/x-ndjson")},
    )
    await wait_for_job(app_client, response.json()["id"])

    literal = await app_client.get("/api/v1/articles", params={"title": "100%"})
    assert literal.json()["total"] == 1
    assert literal.json()["items"][0]["article_id"] == "1"

    first_page = await app_client.get("/api/v1/articles", params={"limit": 2, "offset": 0})
    assert first_page.json()["total"] == 3
    assert len(first_page.json()["items"]) == 2

    beyond = await app_client.get("/api/v1/articles", params={"limit": 2, "offset": 5})
    assert beyond.json()["items"] == []
    assert beyond.json()["total"] == 3


async def test_unknown_import_endpoints_return_404(app_client: httpx.AsyncClient) -> None:
    response = await app_client.get("/api/v1/imports/00000000-0000-0000-0000-000000000000")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "import_not_found"


async def test_import_rejects_nul_line_and_keeps_valid_ones(
    app_client: httpx.AsyncClient,
) -> None:
    data = jsonl(document("nul-ok", "Валидная")) + (
        b'{"article_id":"nul-bad","title":"n","url":"https://e.com/n",'
        b'"text":"before\\u0000after"}\n'
    )

    response = await app_client.post(
        "/api/v1/imports",
        files={"file": ("nul.jsonl", data, "application/x-ndjson")},
    )
    job = await wait_for_job(app_client, response.json()["id"])

    assert job["status"] == "completed_with_errors"
    assert job["counters"] == {"created": 1, "updated": 0, "skipped": 0, "failed": 1}

    errors = await app_client.get(f"/api/v1/imports/{job['id']}/errors")
    assert errors.json()["total"] == 1
    assert "NUL" in errors.json()["items"][0]["error"]

    detail = await app_client.get("/api/v1/articles/nul-ok")
    assert detail.status_code == 200


async def test_import_preserves_document_whitespace(
    app_client: httpx.AsyncClient,
) -> None:
    text = "  первая строка \n\nвторая строка  "
    response = await app_client.post(
        "/api/v1/imports",
        files={
            "file": (
                "ws.jsonl",
                jsonl(document("ws-1", "Отступы", text)),
                "application/x-ndjson",
            )
        },
    )
    await wait_for_job(app_client, response.json()["id"])

    detail = await app_client.get("/api/v1/articles/ws-1")

    assert detail.status_code == 200
    assert detail.json()["text"] == text


async def test_literal_nul_line_does_not_abort_the_file(
    app_client: httpx.AsyncClient,
) -> None:
    data = (
        jsonl(document("lit-ok", "До NUL"))
        + b'{"article_id":"lit-bad","title":"t","url":"https://e.com/n",'
        b'"text":"a\x00b"}\n' + jsonl(document("lit-ok2", "После NUL"))
    )

    response = await app_client.post(
        "/api/v1/imports",
        files={"file": ("literalnul.jsonl", data, "application/x-ndjson")},
    )
    job = await wait_for_job(app_client, response.json()["id"])

    assert job["status"] == "completed_with_errors"
    assert job["counters"] == {"created": 2, "updated": 0, "skipped": 0, "failed": 1}

    errors = await app_client.get(f"/api/v1/imports/{job['id']}/errors")
    assert errors.json()["total"] == 1
    assert errors.json()["items"][0]["line_number"] == 2
    assert "\x00" not in (errors.json()["items"][0]["raw_line"] or "")

    assert (await app_client.get("/api/v1/articles/lit-ok")).status_code == 200
    assert (await app_client.get("/api/v1/articles/lit-ok2")).status_code == 200


async def test_surrogate_line_does_not_abort_the_file(
    app_client: httpx.AsyncClient,
) -> None:
    data = (
        jsonl(document("sur-ok", "До суррогата"))
        + b'{"article_id":"sur-bad","title":"t","url":"https://e.com/s",'
        b'"text":"a\\ud800b"}\n' + jsonl(document("sur-ok2", "После суррогата"))
    )

    response = await app_client.post(
        "/api/v1/imports",
        files={"file": ("surrogate.jsonl", data, "application/x-ndjson")},
    )
    job = await wait_for_job(app_client, response.json()["id"])

    assert job["status"] == "completed_with_errors"
    assert job["counters"] == {"created": 2, "updated": 0, "skipped": 0, "failed": 1}

    errors = await app_client.get(f"/api/v1/imports/{job['id']}/errors")
    assert "surrogate" in errors.json()["items"][0]["error"]


async def test_utf16_file_reports_line_errors_instead_of_failing_job(
    app_client: httpx.AsyncClient,
) -> None:
    payload = "\n".join(
        json.dumps(document(f"utf16-{index}"), ensure_ascii=False) for index in range(3)
    )
    data = (payload + "\n").encode("utf-16")

    response = await app_client.post(
        "/api/v1/imports",
        files={"file": ("utf16.jsonl", data, "application/x-ndjson")},
    )
    job = await wait_for_job(app_client, response.json()["id"])

    assert job["status"] == "completed_with_errors"
    assert job["counters"]["created"] == 0
    assert job["counters"]["failed"] >= 1

    errors = await app_client.get(f"/api/v1/imports/{job['id']}/errors")
    assert errors.json()["total"] >= 1

    probe = await app_client.post(
        "/api/v1/imports",
        files={"file": ("after.jsonl", jsonl(document("after-utf16")), "application/x-ndjson")},
    )
    assert (await wait_for_job(app_client, probe.json()["id"]))["status"] == "completed"


async def test_article_id_with_slash_is_addressable(
    app_client: httpx.AsyncClient,
) -> None:
    response = await app_client.post(
        "/api/v1/imports",
        files={
            "file": (
                "slash.jsonl",
                jsonl(document("slash/id", "Со слешем")),
                "application/x-ndjson",
            )
        },
    )
    await wait_for_job(app_client, response.json()["id"])

    plain = await app_client.get("/api/v1/articles/slash/id")
    encoded = await app_client.get("/api/v1/articles/slash%2Fid")

    assert plain.status_code == 200
    assert plain.json()["article_id"] == "slash/id"
    assert encoded.status_code == 200


async def test_deeply_nested_json_does_not_crash_service(
    app_client: httpx.AsyncClient,
) -> None:
    data = b"[" * 100_000 + b"]" * 100_000 + b"\n" + jsonl(document("deep-ok"))

    response = await app_client.post(
        "/api/v1/imports",
        files={"file": ("deep.jsonl", data, "application/x-ndjson")},
    )
    job = await wait_for_job(app_client, response.json()["id"])

    assert job["status"] == "completed_with_errors"
    assert job["counters"] == {"created": 1, "updated": 0, "skipped": 0, "failed": 1}

    errors = await app_client.get(f"/api/v1/imports/{job['id']}/errors")
    assert "nesting" in errors.json()["items"][0]["error"]

    health = await app_client.get("/healthz")
    assert health.status_code == 200
