"""Сохранять независимые файлы с совпадающим содержимым и разными именами."""

import sqlalchemy as sa

from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    op.drop_constraint("source_file_patient_id_sha256_key", "source_file", type_="unique")
    op.create_unique_constraint("uq_source_file_identity", "source_file", ["patient_id", "sha256", "file_name"])


def downgrade() -> None:
    # Откат не должен отбрасывать совпадающие по байтам документы.
    if op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM source_file GROUP BY patient_id, sha256 HAVING count(*) > 1)")
    ):
        raise RuntimeError("Откат остановлен: в карте есть разные файлы с одинаковым содержимым")
    op.drop_constraint("uq_source_file_identity", "source_file", type_="unique")
    op.create_unique_constraint("source_file_patient_id_sha256_key", "source_file", ["patient_id", "sha256"])
