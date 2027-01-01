"""Позиция продолжения разбора длинного документа."""

import sqlalchemy as sa

from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade() -> None:
    op.add_column("document", sa.Column("model_catalog", sa.String(64), nullable=True))
    op.add_column("document", sa.Column("model_cursor", sa.Integer, nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("document", "model_cursor")
    op.drop_column("document", "model_catalog")
