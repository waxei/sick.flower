import json

import pytest

from app.db.articles import escape_like
from app.services.models import PendingLine
from app.services.parser import parse_line, parse_lines


def encode(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode()


VALID = {
    "article_id": "1",
    "title": "Заголовок",
    "url": "https://ru.wikipedia.org/wiki?curid=1",
    "text": "Текст статьи",
}


def test_parse_valid_line() -> None:
    article, error = parse_line(encode(VALID), 1)

    assert error is None
    assert article is not None
    assert article.article_id == "1"
    assert article.title == "Заголовок"
    assert article.url.startswith("https://ru.wikipedia.org")
    assert article.text == "Текст статьи"


def test_parse_line_strips_text_fields_and_ignores_extra_keys() -> None:
    payload = {**VALID, "title": "  Заголовок  ", "extra": "ignored"}

    article, error = parse_line(encode(payload), 1)

    assert error is None
    assert article is not None
    assert article.title == "Заголовок"


def test_parse_line_handles_bom() -> None:
    article, error = parse_line(b"\xef\xbb\xbf" + encode(VALID), 1)

    assert error is None
    assert article is not None


def test_parse_invalid_json() -> None:
    article, error = parse_line(b"{not json", 7)

    assert article is None
    assert error is not None
    assert error.line_number == 7
    assert "invalid JSON" in error.error
    assert error.raw_line == "{not json"


def test_parse_invalid_utf8() -> None:
    article, error = parse_line(b'{"title": "\xff"}', 2)

    assert article is None
    assert error is not None
    assert "invalid UTF-8" in error.error


def test_parse_blank_line() -> None:
    article, error = parse_line(b"   \n", 3)

    assert article is None
    assert error is not None
    assert error.error == "empty line"
    assert error.raw_line is None


def test_parse_non_object_json() -> None:
    article, error = parse_line(b"[1, 2, 3]", 4)

    assert article is None
    assert error is not None
    assert error.error == "expected a JSON object"


def test_parse_missing_required_field() -> None:
    payload = {key: value for key, value in VALID.items() if key != "title"}

    article, error = parse_line(encode(payload), 5)

    assert article is None
    assert error is not None
    assert "title" in error.error
    assert "invalid document" in error.error


def test_parse_invalid_url() -> None:
    payload = {**VALID, "url": "not-a-url"}

    article, error = parse_line(encode(payload), 6)

    assert article is None
    assert error is not None
    assert "url" in error.error


def test_parse_wrong_field_type() -> None:
    payload = {**VALID, "text": {"nested": True}}

    article, error = parse_line(encode(payload), 8)

    assert article is None
    assert error is not None
    assert "text" in error.error


def test_raw_line_is_truncated() -> None:
    raw = b"x" * 5000

    _, error = parse_line(raw, 9)

    assert error is not None
    assert error.raw_line is not None
    assert len(error.raw_line) == 512


def test_parse_preserves_body_whitespace() -> None:
    payload = {**VALID, "text": "  leading\n\ntrailing  "}

    article, error = parse_line(encode(payload), 1)

    assert error is None
    assert article is not None
    assert article.text == "  leading\n\ntrailing  "


def test_parse_rejects_nul_bytes_in_text() -> None:
    payload = {**VALID, "text": "before\u0000after"}

    article, error = parse_line(encode(payload), 1)

    assert article is None
    assert error is not None
    assert "NUL" in error.error


def test_raw_line_never_contains_nul_bytes() -> None:
    raw = b'{"article_id":"1","text":"a\x00b"'

    _, error = parse_line(raw, 1)

    assert error is not None
    assert error.raw_line is not None
    assert "\x00" not in error.raw_line


def test_parse_rejects_surrogate_escape() -> None:
    raw = b'{"article_id":"1","title":"t","url":"https://e.com","text":"before\\ud800after"}'

    article, error = parse_line(raw, 1)

    assert article is None
    assert error is not None
    assert "surrogate" in error.error


def test_deeply_nested_json_is_a_line_error() -> None:
    raw = b"[" * 100_000 + b"]" * 100_000

    article, error = parse_line(raw, 1)

    assert article is None
    assert error is not None
    assert "nesting" in error.error


def test_parse_lines_deduplicates_keeping_last() -> None:
    first = encode({**VALID, "title": "старый"})
    second = encode({**VALID, "title": "новый"})
    lines = [
        PendingLine(1, first, len(first)),
        PendingLine(2, second, len(first) + len(second)),
    ]

    articles, errors = parse_lines(lines)

    assert errors == []
    assert len(articles) == 1
    assert articles[0].title == "новый"


def test_parse_lines_reports_oversized_line() -> None:
    lines = [PendingLine(1, b"", 5000, oversized=True)]

    articles, errors = parse_lines(lines)

    assert articles == []
    assert len(errors) == 1
    assert errors[0].error == "line exceeds maximum length"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("plain", "plain"),
        ("100%", "100\\%"),
        ("a_b", "a\\_b"),
        ("c\\d", "c\\\\d"),
    ],
)
def test_escape_like(value: str, expected: str) -> None:
    assert escape_like(value) == expected
