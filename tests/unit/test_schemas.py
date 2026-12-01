from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.schemas.article import ArticleIn
from app.schemas.imports import ImportJobOut
from tests.factories import make_job


def test_article_in_trims_identifiers_but_preserves_text() -> None:
    document = ArticleIn(
        article_id=" 42 ",
        title=" Title ",
        url=" https://ru.wikipedia.org/wiki?curid=42 ",
        text="  body text \n\nsecond line  ",
    )

    assert document.article_id == "42"
    assert document.title == "Title"
    assert document.url == "https://ru.wikipedia.org/wiki?curid=42"
    assert document.text == "  body text \n\nsecond line  "


def test_article_in_preserves_url_as_provided() -> None:
    url = "HTTPS://Example.COM/Path"

    document = ArticleIn(
        article_id="1",
        title="t",
        url=url,
        text="x",
    )

    assert document.url == url


def test_article_in_rejects_whitespace_only_title() -> None:
    with pytest.raises(ValidationError):
        ArticleIn(article_id="1", title="   ", url="https://e.com", text="x")


@pytest.mark.parametrize("field", ["article_id", "title", "url", "text"])
def test_article_in_rejects_nul_characters(field: str) -> None:
    payload = {
        "article_id": "1",
        "title": "t",
        "url": "https://e.com",
        "text": "x",
    }
    payload[field] = str(payload[field]) + "\x00"

    with pytest.raises(ValidationError) as exc_info:
        ArticleIn.model_validate(payload)

    assert field in str(exc_info.value)


def test_article_in_rejects_surrogate_characters() -> None:
    with pytest.raises(ValidationError) as exc_info:
        ArticleIn(article_id="1", title="t", url="https://e.com", text="a\ud800b")

    assert "surrogate" in str(exc_info.value)


@pytest.mark.parametrize(
    "payload",
    [
        {"article_id": "", "title": "t", "url": "https://e.com", "text": "x"},
        {"article_id": "1", "title": "", "url": "https://e.com", "text": "x"},
        {"article_id": "1", "title": "t", "url": "bad", "text": "x"},
        {"article_id": "1", "title": "t", "url": "ftp://e.com", "text": "x"},
        {"article_id": "1", "title": "t", "url": "https://e.com", "text": 5},
        {"article_id": "1", "title": "t"},
        {"article_id": "x" * 257, "title": "t", "url": "https://e.com", "text": "x"},
        {"article_id": "1", "title": "t" * 4097, "url": "https://e.com", "text": "x"},
    ],
)
def test_article_in_rejects_invalid_payload(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ArticleIn.model_validate(payload)


def test_job_output_progress_for_partial_upload() -> None:
    job = make_job(file_size=200, bytes_read=50)

    output = ImportJobOut.from_snapshot(job)

    assert output.progress.bytes_total == 200
    assert output.progress.bytes_read == 50
    assert output.progress.percent == 25.0


def test_job_output_progress_is_clamped() -> None:
    over = ImportJobOut.from_snapshot(make_job(file_size=100, bytes_read=150))

    assert over.progress.percent == 100.0


def test_job_output_progress_for_empty_file() -> None:
    pending = ImportJobOut.from_snapshot(make_job(file_size=0, status="pending"))
    completed = ImportJobOut.from_snapshot(make_job(file_size=0, status="completed"))

    assert pending.progress.percent == 0.0
    assert completed.progress.percent == 100.0


def test_job_output_maps_counters_and_timestamps() -> None:
    started = datetime(2024, 1, 1, tzinfo=UTC)
    job = make_job(
        status="running",
        created_count=3,
        updated_count=2,
        skipped_count=1,
        failed_count=1,
        attempts=2,
        error_message="boom",
        started_at=started,
    )

    output = ImportJobOut.from_snapshot(job)

    assert output.counters.created == 3
    assert output.counters.updated == 2
    assert output.counters.skipped == 1
    assert output.counters.failed == 1
    assert output.attempts == 2
    assert output.error_message == "boom"
    assert output.started_at == started
