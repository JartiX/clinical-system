"""Подтверждение разбора и отдельная очередь подсказок к источникам."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0012"
down_revision = "0011"


def upgrade() -> None:
    op.create_table(
        "assistant_request",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("patient_id", sa.UUID, sa.ForeignKey("patient.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_id", sa.UUID, sa.ForeignKey("account.id", ondelete="CASCADE"), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "assistant_hint",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("document_id", sa.UUID, sa.ForeignKey("document.id", ondelete="CASCADE"), nullable=False),
        sa.Column("fact_id", sa.UUID, sa.ForeignKey("fact.id", ondelete="CASCADE")),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("proposal", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("decision", sa.String(24)),
        sa.Column("reviewer", sa.String(64)),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("document_id", "digest", name="uq_assistant_hint_evidence"),
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS(SELECT 1 FROM assistant_hint)")):
        raise RuntimeError("Откат удалил бы подсказки и решения врача. Используйте резервную копию.")
    op.drop_table("assistant_hint")
    op.drop_table("assistant_request")
