"""Одноразовые запросы помощнику и предложения для проверки врачом."""

import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ..db import Base
from .columns import _created_at, _uuid_pk


class AssistantRequest(Base):
    """Одноразовое подтверждение конкретного запроса. Тексты и ответ не сохраняются."""

    __tablename__ = "assistant_request"

    id: Mapped[uuid.UUID] = _uuid_pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patient.id", ondelete="CASCADE"))
    actor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("account.id", ondelete="CASCADE"))
    digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created_at()


class AssistantHint(Base):
    """Предложение по точной версии источника. До решения врача в факты не входит."""

    __tablename__ = "assistant_hint"
    __table_args__ = (
        UniqueConstraint("document_id", "digest", name="uq_assistant_hint_evidence"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document.id", ondelete="CASCADE"))
    fact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("fact.id", ondelete="CASCADE"))
    digest: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(24))
    proposal: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created_at()
    decision: Mapped[str | None] = mapped_column(String(24))
    reviewer: Mapped[str | None] = mapped_column(String(64))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
