"""Предложения терминов и синонимов с проверкой экспертом."""

import sqlalchemy as sa

from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    op.create_table(
        "terminology_proposal",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("fact_type", sa.String(16), nullable=False),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("code", sa.String(128)),
        sa.Column("unit", sa.String(32)),
        sa.Column("alias", sa.String(120)),
        sa.Column("target_id", sa.UUID, sa.ForeignKey("terminology_proposal.id")),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("reviewed_by", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'revoked')",
            name="ck_terminology_status",
        ),
        sa.CheckConstraint(
            "fact_type IN ('diagnosis', 'symptom', 'event', 'medication', 'measurement')",
            name="ck_terminology_fact_type",
        ),
    )
    op.create_index("ix_terminology_proposal_status", "terminology_proposal", ["status"])


def downgrade() -> None:
    op.drop_table("terminology_proposal")
