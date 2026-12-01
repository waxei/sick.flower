from typing import Any

from psycopg_pool import AsyncConnectionPool

GET_SQL = """
SELECT article_id, title, url, text, created_at, updated_at
FROM articles
WHERE article_id = %s
"""

_LIST_COLUMNS = "article_id, title, url, created_at, updated_at, count(*) OVER() AS total"

LIST_SQL = f"""
SELECT {_LIST_COLUMNS}
FROM articles
ORDER BY article_id
LIMIT %(limit)s OFFSET %(offset)s
"""

LIST_FILTERED_SQL = f"""
SELECT {_LIST_COLUMNS}
FROM articles
WHERE title ILIKE %(pattern)s ESCAPE '\\'
ORDER BY article_id
LIMIT %(limit)s OFFSET %(offset)s
"""

COUNT_SQL = "SELECT count(*) AS total FROM articles"

COUNT_FILTERED_SQL = """
SELECT count(*) AS total
FROM articles
WHERE title ILIKE %(pattern)s ESCAPE '\\'
"""


def escape_like(value: str) -> str:
    """Escape LIKE wildcards so user input is matched literally."""

    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class ArticlesRepository:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def get(self, article_id: str) -> dict[str, Any] | None:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(GET_SQL, (article_id,))
            return await cursor.fetchone()

    async def list(
        self, *, limit: int, offset: int, title: str | None
    ) -> tuple[list[dict[str, Any]], int]:
        pattern = f"%{escape_like(title)}%" if title else None

        # Separate statements keep the trigram index usable under generic plans:
        # "IS NULL OR predicate" can force the planner into a sequential scan.
        if pattern is None:
            query = LIST_SQL
            params: dict[str, Any] = {"limit": limit, "offset": offset}
            count_query = COUNT_SQL
            count_params: dict[str, Any] = {}
        else:
            query = LIST_FILTERED_SQL
            params = {"pattern": pattern, "limit": limit, "offset": offset}
            count_query = COUNT_FILTERED_SQL
            count_params = {"pattern": pattern}

        async with self._pool.connection() as conn:
            cursor = await conn.execute(query, params)
            rows = await cursor.fetchall()
            if rows:
                total = int(rows[0]["total"])
            elif offset:
                cursor = await conn.execute(count_query, count_params)
                row = await cursor.fetchone()
                total = int(row["total"]) if row else 0
            else:
                total = 0

        items = [{key: value for key, value in row.items() if key != "total"} for row in rows]
        return items, total
