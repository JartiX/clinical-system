"""Редакции клинических рекомендаций и история гипотез врача."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    op.create_table(
        "guideline_edition",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("guideline_id", sa.String(16), nullable=False),
        sa.Column("is_current", sa.Boolean, nullable=False),
        sa.Column("items", JSONB, nullable=False),
    )
    op.create_index(
        "ix_guideline_current",
        "guideline_edition",
        ["guideline_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_table(
        "hypothesis_revision",
        sa.Column("hypothesis_id", sa.UUID, primary_key=True),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("patient_id", sa.UUID, sa.ForeignKey("patient.id"), nullable=False, index=True),
        sa.Column("author", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("decision", JSONB, nullable=False),
        sa.Column("source_ids", JSONB, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("hypothesis_revision")
    op.drop_table("guideline_edition")
