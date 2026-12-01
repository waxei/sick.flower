import json
from collections.abc import Sequence

from pydantic import ValidationError

from app.schemas.article import ArticleIn
from app.services.models import ArticleRecord, LineError, PendingLine

RAW_LINE_LIMIT = 512
MAX_JSON_NESTING = 64


def _snippet(raw: bytes) -> str:
    # PostgreSQL TEXT cannot store NUL bytes; they must never reach the
    # diagnostic raw_line column (a single bad byte used to abort the batch).
    text = raw[:RAW_LINE_LIMIT].decode("utf-8", errors="replace")
    return text.replace("\x00", "").rstrip("\r\n")


def _format_validation_error(exc: ValidationError) -> str:
    parts = []
    for error in exc.errors(include_url=False):
        location = ".".join(str(item) for item in error["loc"])
        parts.append(f"{location}: {error['msg']}" if location else error["msg"])
    return "invalid document: " + "; ".join(parts)


def _nesting_is_too_deep(text: str, limit: int = MAX_JSON_NESTING) -> bool:
    """Cheap, platform-independent guard against parser stack exhaustion."""

    depth = 0
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > limit:
                return True
        elif char in "]}":
            depth -= 1
    return False


def parse_line(raw: bytes, line_number: int) -> tuple[ArticleRecord | None, LineError | None]:
    """Parse a single JSONL line into a validated record or an error entry."""

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        return None, LineError(line_number, f"invalid UTF-8: {exc.reason}", _snippet(raw))

    if not text.strip():
        return None, LineError(line_number, "empty line", None)

    if _nesting_is_too_deep(text):
        return None, LineError(
            line_number,
            f"JSON nesting exceeds {MAX_JSON_NESTING} levels",
            _snippet(raw),
        )

    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, LineError(line_number, f"invalid JSON: {exc.msg}", _snippet(raw))
    except (RecursionError, MemoryError, OverflowError, ValueError) as exc:
        return None, LineError(line_number, f"unparseable JSON: {exc}", _snippet(raw))

    if not isinstance(payload, dict):
        return None, LineError(line_number, "expected a JSON object", _snippet(raw))

    try:
        document = ArticleIn.model_validate(payload)
    except ValidationError as exc:
        return None, LineError(line_number, _format_validation_error(exc), _snippet(raw))

    return (
        ArticleRecord(
            article_id=document.article_id,
            title=document.title,
            url=str(document.url),
            text=document.text,
        ),
        None,
    )


def parse_lines(lines: Sequence[PendingLine]) -> tuple[list[ArticleRecord], list[LineError]]:
    """Parse and deduplicate a batch, keeping the last occurrence of each article_id."""

    articles: dict[str, ArticleRecord] = {}
    errors: list[LineError] = []

    for line in lines:
        if line.oversized:
            errors.append(LineError(line.line_number, "line exceeds maximum length"))
            continue
        article, error = parse_line(line.raw, line.line_number)
        if article is not None:
            articles[article.article_id] = article
        if error is not None:
            errors.append(error)

    return list(articles.values()), errors
