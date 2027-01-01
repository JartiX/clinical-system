"""Редакции опросников, правил приема документов и словаря терминов."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from .columns import _created_at, _uuid_pk


class InstrumentEdition(Base):
    """Опубликованный ключ и вопросы одной неизменяемой версии опросника."""

    __tablename__ = "instrument_edition"
    __table_args__ = (
        UniqueConstraint("code", "version", name="uq_instrument_edition_version"),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    code: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    author: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created_at()
    reason: Mapped[str] = mapped_column(String(500))
    payload: Mapped[dict] = mapped_column(JSONB)
    defaults: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))


class DocumentRuleVersion(Base):
    """Версии пользовательского правила определения вида текстового документа."""

    __tablename__ = "document_rule_version"
    __table_args__ = (
        UniqueConstraint("rule_id", "version", name="uq_document_rule_version"),
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    rule_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    version: Mapped[int] = mapped_column(Integer)
    author: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created_at()
    payload: Mapped[dict] = mapped_column(JSONB)


class TerminologyBaseEdit(Base):
    """Версии формулировки базового понятия. Расчёты и код остаются в поставке."""

    __tablename__ = "terminology_base_edit"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    label: Mapped[str] = mapped_column(String(120))
    version: Mapped[int] = mapped_column(Integer)
    versions: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", deferred=True)
    updated_by: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = _created_at()
    reason: Mapped[str] = mapped_column(String(500))


class TerminologySnapshot(Base):
    """Зафиксированный CSV опубликованного словаря. Черновики и исходные карты не входят."""

    __tablename__ = "terminology_snapshot"

    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = _created_at()
    actor: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(24))
    object_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    checksum: Mapped[str] = mapped_column(String(64))
    terms: Mapped[int] = mapped_column(Integer)
    aliases: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class TerminologyImport(Base):
    """Партия без исходного файла и содержимого исключённых строк."""

    __tablename__ = "terminology_import"

    id: Mapped[uuid.UUID] = _uuid_pk()
    token: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created_at()
    duplicates: Mapped[list] = mapped_column(JSONB)
    excluded: Mapped[list] = mapped_column(JSONB)
    rolled_back_by: Mapped[str | None] = mapped_column(String(64))
    rolled_back_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TerminologyProposal(Base):
    """Пополнение общего словаря, связанное только с участниками проверки."""

    __tablename__ = "terminology_proposal"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'revoked')",
            name="ck_terminology_status",
        ),
        CheckConstraint(
            "fact_type IN ('diagnosis', 'symptom', 'event', 'medication', 'measurement')",
            name="ck_terminology_fact_type",
        ),
        Index("ix_terminology_proposal_status", "status"),
        UniqueConstraint("import_id", "line", name="uq_terminology_import_line"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    fact_type: Mapped[str] = mapped_column(String(16))
    label: Mapped[str] = mapped_column(String(120))
    code: Mapped[str | None] = mapped_column(String(128))
    unit: Mapped[str | None] = mapped_column(String(32))
    alias: Mapped[str | None] = mapped_column(String(120))
    target_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("terminology_proposal.id"))
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    created_by: Mapped[str] = mapped_column(String(64))
    reviewed_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created_at()
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    import_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("terminology_import.id"))
    line: Mapped[int | None] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    versions: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]", deferred=True)
    edited_by: Mapped[str | None] = mapped_column(String(64))
    updated_by: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
