"""Публикации рекомендаций, черновики экспертов и снимки словаря."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0010"
down_revision = "0009"


def upgrade() -> None:
    op.add_column("guideline_edition", sa.Column("display_titles", JSONB))
    op.create_table(
        "guideline_publication",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("guideline_id", sa.String(16), nullable=False),
        sa.Column("edition_id", sa.String(32), sa.ForeignKey("guideline_edition.id"), nullable=False),
        sa.Column("number", sa.Integer, nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("author", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("reason", sa.String(500)),
        sa.UniqueConstraint("guideline_id", "number", name="uq_guideline_publication_number"),
    )
    # Порядок архивных загрузок до обновления неизвестен. Не создаём вымышленных дат и авторов.
    op.execute("""
        INSERT INTO guideline_publication (id, guideline_id, edition_id, number, kind)
        SELECT gen_random_uuid(), guideline_id, id,
               row_number() over (partition by guideline_id order by is_current, id), 'initial'
        FROM guideline_edition
    """)
    op.create_table(
        "guideline_draft",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("owner_id", sa.UUID, sa.ForeignKey("account.id"), nullable=False, index=True),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("guideline_id", sa.String(16), nullable=False),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
    )
    op.create_table(
        "terminology_base_edit",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("versions", JSONB, nullable=False, server_default="[]"),
        sa.Column("updated_by", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("reason", sa.String(500), nullable=False),
    )
    op.create_table(
        "terminology_snapshot",
        sa.Column("number", sa.Integer, primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("actor", sa.String(64)),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("object_id", sa.UUID),
        sa.Column("checksum", sa.String(64), nullable=False),
        sa.Column("terms", sa.Integer, nullable=False),
        sa.Column("aliases", sa.Integer, nullable=False),
        sa.Column("content", sa.LargeBinary, nullable=False),
    )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text("""
        SELECT EXISTS(SELECT 1 FROM guideline_draft)
            OR EXISTS(SELECT 1 FROM guideline_publication WHERE created_at IS NOT NULL)
            OR EXISTS(SELECT 1 FROM terminology_base_edit)
            OR EXISTS(SELECT 1 FROM terminology_snapshot WHERE action <> 'baseline')
    """)
    ):
        raise RuntimeError("Откат удалил бы историю или черновики. Используйте проверенную резервную копию.")
    op.drop_table("terminology_snapshot")
    op.drop_table("terminology_base_edit")
    op.drop_table("guideline_draft")
    op.drop_table("guideline_publication")
    op.drop_column("guideline_edition", "display_titles")
