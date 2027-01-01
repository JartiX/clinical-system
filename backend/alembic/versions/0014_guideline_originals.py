"""Хранение оригинала независимо от запуска сверки."""

import sqlalchemy as sa

from alembic import op

revision = "0014"
down_revision = "0013"


def upgrade() -> None:
    for table in ("guideline_edition", "guideline_draft"):
        op.add_column(table, sa.Column("original_pdf", sa.LargeBinary, nullable=True))
    op.execute("""
        UPDATE guideline_edition AS e SET original_pdf = c.pdf FROM guideline_check AS c
        WHERE c.published_id = e.id
    """)


def downgrade() -> None:
    for table in ("guideline_draft", "guideline_edition"):
        op.drop_column(table, "original_pdf")
