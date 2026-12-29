"""Версии опросников и правил приёма документов."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0011"
down_revision = "0010"


def upgrade() -> None:
    op.create_table(
        "instrument_edition",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("author", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("defaults", JSONB, nullable=True),
        sa.UniqueConstraint("code", "version", name="uq_instrument_edition_version"),
    )
    op.create_table(
        "document_rule_version",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("rule_id", sa.UUID, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("author", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("payload", JSONB, nullable=False),
        sa.UniqueConstraint("rule_id", "version", name="uq_document_rule_version"),
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("""
        SELECT EXISTS(SELECT 1 FROM document_rule_version)
            OR EXISTS(SELECT 1 FROM instrument_edition)
    """)
    ):
        raise RuntimeError("Откат удалил бы историю опросников или правил. Используйте резервную копию.")
    op.drop_table("document_rule_version")
    op.drop_table("instrument_edition")
