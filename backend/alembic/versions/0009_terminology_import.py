"""Партии загрузки словаря и история редакций."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0009"
down_revision = "0008"


def upgrade() -> None:
    op.create_table(
        "terminology_import",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("token", sa.String(64), nullable=False, unique=True),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("duplicates", JSONB, nullable=False),
        sa.Column("excluded", JSONB, nullable=False),
        sa.Column("rolled_back_by", sa.String(64)),
        sa.Column("rolled_back_at", sa.DateTime(timezone=True)),
    )
    table = "terminology_proposal"
    op.add_column(table, sa.Column("import_id", sa.UUID, sa.ForeignKey("terminology_import.id")))
    op.add_column(table, sa.Column("line", sa.Integer))
    op.add_column(table, sa.Column("version", sa.Integer, nullable=False, server_default="1"))
    op.add_column(table, sa.Column("versions", JSONB, nullable=False, server_default="[]"))
    op.add_column(table, sa.Column("edited_by", sa.String(64)))
    op.add_column(table, sa.Column("updated_by", sa.String(64)))
    op.add_column(table, sa.Column("updated_at", sa.DateTime(timezone=True)))
    op.create_unique_constraint("uq_terminology_import_line", table, ["import_id", "line"])


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS(SELECT 1 FROM terminology_import) OR EXISTS(SELECT 1 FROM terminology_proposal WHERE version > 1)"
        )
    ):
        raise RuntimeError(
            "Откат удалил бы историю словаря. Сохраните базу и восстановите нужную версию из копии."
        )
    table = "terminology_proposal"
    op.drop_constraint("uq_terminology_import_line", table, type_="unique")
    for field in ("updated_at", "updated_by", "edited_by", "versions", "version", "line", "import_id"):
        op.drop_column(table, field)
    op.drop_table("terminology_import")
