from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter, field_validator

_URL_ADAPTER = TypeAdapter(HttpUrl)


class ArticleIn(BaseModel):
    """Validated representation of a single JSONL record.

    ``text`` is stored verbatim: no whitespace stripping is applied to document
    bodies. Identifiers and URLs are trimmed of accidental surrounding spaces.
    """

    model_config = ConfigDict(extra="ignore")

    article_id: str = Field(min_length=1, max_length=256)
    title: str = Field(min_length=1, max_length=4096)
    url: str = Field(max_length=2048)
    text: str

    @field_validator("article_id", "title", "url", mode="before")
    @classmethod
    def _strip_surrounding_whitespace(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        try:
            _URL_ADAPTER.validate_python(value)
        except Exception as exc:
            raise ValueError("URL scheme should be 'http' or 'https'") from exc
        return value

    @field_validator("article_id", "title", "url", "text")
    @classmethod
    def _reject_invalid_unicode(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("must not contain NUL characters")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("must not contain surrogate characters") from exc
        return value


class ArticleListItem(BaseModel):
    article_id: str
    title: str
    url: str
    created_at: datetime
    updated_at: datetime


class ArticleDetail(BaseModel):
    article_id: str
    title: str
    url: str
    text: str
    created_at: datetime
    updated_at: datetime
