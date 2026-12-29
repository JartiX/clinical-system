"""Сверка изображений страниц, очередь предложений и технические метрики."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0013"
down_revision = "0012"


def upgrade() -> None:
    op.create_table(
        "guideline_check",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("owner_id", sa.UUID, sa.ForeignKey("account.id"), nullable=False),
        sa.Column("edition_id", sa.String(32), sa.ForeignKey("guideline_edition.id"), unique=True),
        sa.Column("draft_id", sa.UUID, sa.ForeignKey("guideline_draft.id", ondelete="SET NULL"), unique=True),
        sa.Column("published_id", sa.String(32), sa.ForeignKey("guideline_edition.id")),
        sa.Column("fingerprint", sa.String(64), unique=True, nullable=False),
        sa.Column("pdf", sa.LargeBinary, nullable=False),
        sa.Column("snapshot", JSONB, nullable=False),
        sa.Column("route", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, index=True),
        sa.Column("pages", sa.Integer, nullable=False),
        sa.Column("progress", JSONB, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "guideline_call",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("metrics", JSONB, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("guideline_call")
    op.drop_table("guideline_check")
