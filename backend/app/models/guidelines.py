"""Публикации рекомендаций, их сверка и история клинических гипотез."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from .columns import _created_at, _uuid_pk


class GuidelineEdition(Base):
    """Неизменяемый набор пунктов одной редакции КР."""

    __tablename__ = "guideline_edition"
    __table_args__ = (
        Index("ix_guideline_current", "guideline_id", unique=True, postgresql_where=text("is_current")),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    guideline_id: Mapped[str] = mapped_column(String(16))
    is_current: Mapped[bool] = mapped_column(Boolean)
    items: Mapped[list] = mapped_column(JSONB)
    display_titles: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    original_pdf: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)


class GuidelinePublication(Base):
    """Одно переключение действующей редакции, в том числе возврат к прежней."""

    __tablename__ = "guideline_publication"
    __table_args__ = (
        UniqueConstraint("guideline_id", "number", name="uq_guideline_publication_number"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    guideline_id: Mapped[str] = mapped_column(String(16))
    edition_id: Mapped[str] = mapped_column(ForeignKey("guideline_edition.id"))
    number: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))
    author: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(String(500))


class GuidelineDraft(Base):
    """Частная рабочая копия эксперта. Не используется в гипотезах."""

    __tablename__ = "guideline_draft"

    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("account.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime] = _created_at()
    guideline_id: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(512))
    kind: Mapped[str] = mapped_column(String(16))
    payload: Mapped[dict] = mapped_column(JSONB, deferred=True)
    original_pdf: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)


class GuidelineCheck(Base):
    """Сверка одного оригинала с зафиксированной версией пунктов."""

    __tablename__ = "guideline_check"
    id: Mapped[uuid.UUID] = _uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("account.id"))
    edition_id: Mapped[str | None] = mapped_column(ForeignKey("guideline_edition.id"), unique=True)
    draft_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("guideline_draft.id", ondelete="SET NULL"), unique=True)
    published_id: Mapped[str | None] = mapped_column(ForeignKey("guideline_edition.id"))
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    pdf: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    snapshot: Mapped[dict] = mapped_column(JSONB, deferred=True)
    route: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), index=True)
    pages: Mapped[int] = mapped_column(Integer)
    progress: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = _created_at()


class GuidelineCall(Base):
    """Метрики сверки без изображения и содержимого КР."""

    __tablename__ = "guideline_call"
    id: Mapped[uuid.UUID] = _uuid_pk()
    actor: Mapped[str] = mapped_column(String(64))
    metrics: Mapped[dict] = mapped_column(JSONB)


class HypothesisRevision(Base):
    """Решение врача с точными ссылками на версии фактов и пункты КР."""

    __tablename__ = "hypothesis_revision"

    hypothesis_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patient.id"), index=True)
    author: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = _created_at()
    decision: Mapped[dict] = mapped_column(JSONB)
    # При физическом удалении файла не блокируем удаление факта и не дублируем цитату.
    source_ids: Mapped[dict] = mapped_column(JSONB)
