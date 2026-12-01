"""initial schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-01

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IMPORT_STATUSES = "'pending', 'running', 'completed', 'completed_with_errors', 'failed'"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "articles",
        sa.Column("article_id", sa.Text(), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.execute("CREATE INDEX articles_title_trgm_idx ON articles USING gin (title gin_trgm_ops)")

    op.create_table(
        "import_jobs",
        sa.Column(
            "id",
            sa.Uuid(),
            primary_key=True,
            server_default=sa.text("uuidv7()"),
            comment="PostgreSQL 18+ uuidv7()",
        ),
        sa.Column(
            "status",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("bytes_read", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_line", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("lines_processed", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_count", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("updated_count", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("skipped_count", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("failed_count", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("error_message", sa.Text()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            f"status IN ({IMPORT_STATUSES})",
            name="import_jobs_status_check",
        ),
    )
    op.create_index("import_jobs_status_idx", "import_jobs", ["status"])

    op.create_table(
        "import_errors",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "job_id",
            sa.Uuid(),
            sa.ForeignKey("import_jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("line_number", sa.BigInteger(), nullable=False),
        sa.Column("raw_line", sa.Text()),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("import_errors_job_idx", "import_errors", ["job_id", "line_number"])


def downgrade() -> None:
    op.drop_index("import_errors_job_idx", table_name="import_errors")
    op.drop_table("import_errors")
    op.drop_index("import_jobs_status_idx", table_name="import_jobs")
    op.drop_table("import_jobs")
    op.drop_index("articles_title_trgm_idx", table_name="articles")
    op.drop_table("articles")
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
