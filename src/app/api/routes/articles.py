from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import RedirectResponse

from app.api.deps import get_articles_repo
from app.api.errors import AppError
from app.db.articles import ArticlesRepository
from app.schemas.article import ArticleDetail, ArticleListItem
from app.schemas.imports import Page

router = APIRouter(prefix="/articles", tags=["articles"])

MAX_OFFSET = 2**63 - 1


@router.get("", response_model=Page[ArticleListItem])
async def list_articles(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    title: str | None = Query(None, max_length=200, pattern=r"^[^\x00]*$"),
    repo: ArticlesRepository = Depends(get_articles_repo),
) -> Page[ArticleListItem]:
    normalized = title.strip() if title else None
    items, total = await repo.list(
        limit=limit,
        offset=offset,
        title=normalized or None,
    )
    return Page[ArticleListItem](
        items=[ArticleListItem(**item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/", include_in_schema=False)
async def list_articles_redirect(request: Request) -> RedirectResponse:
    return RedirectResponse(url=str(request.url_for("list_articles")), status_code=307)


@router.get("/{article_id:path}", response_model=ArticleDetail)
async def get_article(
    article_id: str = Path(..., min_length=1, max_length=256, pattern=r"^[^\x00]+$"),
    repo: ArticlesRepository = Depends(get_articles_repo),
) -> ArticleDetail:
    row = await repo.get(article_id)
    if row is None:
        raise AppError(404, "article_not_found", f"article {article_id!r} not found")
    return ArticleDetail(**row)
