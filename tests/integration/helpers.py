import asyncio
import json
import time
from typing import Any

import httpx

TERMINAL_STATUSES = {"completed", "completed_with_errors", "failed"}


def document(
    article_id: str,
    title: str = "Заголовок",
    text: str = "Текст статьи",
) -> dict[str, str]:
    return {
        "article_id": article_id,
        "title": title,
        "url": f"https://ru.wikipedia.org/wiki?curid={article_id}",
        "text": text,
    }


def jsonl(*records: dict[str, Any]) -> bytes:
    return b"".join(json.dumps(record, ensure_ascii=False).encode() + b"\n" for record in records)


async def wait_for_job(
    client: httpx.AsyncClient, job_id: str, timeout: float = 30.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = await client.get(f"/api/v1/imports/{job_id}")
        assert response.status_code == 200
        body = response.json()
        if body["status"] in TERMINAL_STATUSES:
            return body
        await asyncio.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish within {timeout} seconds")
