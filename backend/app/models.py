"""Пациенты, файлы, документы, фрагменты и факты с происхождением.

Клинические понятия в код не зашиты: колонки *_type, *_status и specialty
хранят коды из таблицы `vocabulary`, которая загружается из content/vocabulary.csv.

Версии: документы и факты не изменяются на месте. Изменение создаёт новую
строку с тем же `logical_key`, `version + 1` и `supersedes_id` на прежнюю;
у прежней строки `is_current = false`.
"""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class VocabularyEntry(Base):
    """Строка справочника: новое понятие — новая строка, а не новый код."""

    __tablename__ = "vocabulary"
    __table_args__ = (UniqueConstraint("kind", "code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(64))
    code: Mapped[str] = mapped_column(String(128))
    label: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    # синонимы, внешние коды (МКБ-10, АТХ, LOINC), подсказки для показа
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict)


class Patient(Base):
    __tablename__ = "patient"

    id: Mapped[uuid.UUID] = _uuid_pk()
    code: Mapped[str] = mapped_column(String(128), unique=True)
    data_class: Mapped[str] = mapped_column(String(32))
    # имена пациента в исходных файлах (например, колонка «Имя» в опроснике)
    aliases: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = _created_at()

    documents: Mapped[list["Document"]] = relationship(back_populates="patient")


class IngestionRun(Base):
    """prov:Activity — действие над данными пациента: приём файлов или ручная правка."""

    __tablename__ = "ingestion_run"

    id: Mapped[uuid.UUID] = _uuid_pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patient.id"))
    # ingest — приём файлов, manual_edit — правка в интерфейсе,
    # retract / restore / delete — отзыв, возврат и удаление файла
    kind: Mapped[str] = mapped_column(String(32), default="ingest", server_default="ingest")
    agent: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(32), default="running")
    started_at: Mapped[datetime] = _created_at()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    report: Mapped[dict] = mapped_column(JSONB, default=dict)


class SourceFile(Base):
    """prov:Entity — файл в том виде, в каком получен. Позиции цитат считаются по `text`."""

    __tablename__ = "source_file"
    __table_args__ = (UniqueConstraint("patient_id", "sha256", "file_name", name="uq_source_file_identity"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patient.id"))
    ingestion_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ingestion_run.id"))
    file_name: Mapped[str] = mapped_column(Text)
    media_type: Mapped[str] = mapped_column(String(128))
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    # декодированный текст с приведёнными переводами строк; NULL для таблиц
    text: Mapped[str | None] = mapped_column(Text)
    data_class: Mapped[str] = mapped_column(String(32))
    received_at: Mapped[datetime] = _created_at()
    # active — используется; retracted — отозван (документы и факты из него не текущие)
    status: Mapped[str] = mapped_column(String(32), default="active", server_default="active")
    status_reason: Mapped[str | None] = mapped_column(Text)
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Document(Base):
    __tablename__ = "document"
    __table_args__ = (
        UniqueConstraint("patient_id", "logical_key", "version"),
        Index("ix_document_patient_current", "patient_id", "is_current"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patient.id"))
    source_file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_file.id"))
    ingestion_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ingestion_run.id"))

    logical_key: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("document.id"))

    doc_type: Mapped[str] = mapped_column(String(128))
    author_specialty: Mapped[str | None] = mapped_column(String(128))
    title: Mapped[str] = mapped_column(Text)
    doc_date: Mapped[date | None] = mapped_column(Date)
    doc_date_precision: Mapped[str] = mapped_column(String(32), default="unknown")
    # откуда дата: filename | header | table | manual | none
    date_source: Mapped[str] = mapped_column(String(32), default="none")
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    review_notes: Mapped[list] = mapped_column(JSONB, default=list)

    text: Mapped[str] = mapped_column(Text)
    # границы документа внутри source_file.text (в нарезанном файле много документов)
    source_start: Mapped[int] = mapped_column(Integer, default=0)
    source_end: Mapped[int] = mapped_column(Integer, default=0)

    data_class: Mapped[str] = mapped_column(String(32))
    # pending | done | failed | model_failed — локальные ошибки отделяем от ошибок шлюза
    extraction_status: Mapped[str] = mapped_column(String(32), default="pending")
    model_cursor: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    model_catalog: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created_at()

    patient: Mapped[Patient] = relationship(back_populates="documents")
    source_file: Mapped[SourceFile] = relationship()
    fragments: Mapped[list["Fragment"]] = relationship(
        back_populates="document", order_by="Fragment.ordinal", cascade="all, delete-orphan"
    )


class Fragment(Base):
    """Адресуемая часть документа: абзац, строка беседы или строка таблицы."""

    __tablename__ = "fragment"
    __table_args__ = (UniqueConstraint("document_id", "ordinal"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document.id"))
    ordinal: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text)
    # позиции внутри document.text
    start_offset: Mapped[int] = mapped_column(Integer)
    end_offset: Mapped[int] = mapped_column(Integer)
    speaker: Mapped[str | None] = mapped_column(String(64))
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict)

    document: Mapped[Document] = relationship(back_populates="fragments")


class Fact(Base):
    """Любое утверждение о пациенте. Измерения по опросникам — тоже факты."""

    __tablename__ = "fact"
    __table_args__ = (
        UniqueConstraint("patient_id", "logical_key", "version"),
        Index("ix_fact_patient_current", "patient_id", "is_current"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patient.id"))
    ingestion_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ingestion_run.id"))

    logical_key: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("fact.id"))

    fact_type: Mapped[str] = mapped_column(String(128))
    code: Mapped[str | None] = mapped_column(String(128))
    value: Mapped[dict] = mapped_column(JSONB, default=dict)
    negated: Mapped[bool] = mapped_column(Boolean, default=False)

    # когда произошло (с точностью) и когда стало известно (дата документа)
    occurred_start: Mapped[date | None] = mapped_column(Date)
    occurred_end: Mapped[date | None] = mapped_column(Date)
    occurred_precision: Mapped[str] = mapped_column(String(32), default="unknown")
    known_at: Mapped[date | None] = mapped_column(Date)

    epistemic_status: Mapped[str] = mapped_column(String(64))
    confirmation_status: Mapped[str] = mapped_column(String(64), default="unconfirmed")
    data_class: Mapped[str] = mapped_column(String(32))
    created_by: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = _created_at()

    sources: Mapped[list["FactSource"]] = relationship(
        back_populates="fact", cascade="all, delete-orphan"
    )


class FactSource(Base):
    """Связь факта с точной цитатой, на которой он основан."""

    __tablename__ = "fact_source"

    id: Mapped[uuid.UUID] = _uuid_pk()
    fact_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("fact.id"))
    fragment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("fragment.id"))
    # позиции внутри document.text документа, к которому относится фрагмент
    quote_start: Mapped[int] = mapped_column(Integer)
    quote_end: Mapped[int] = mapped_column(Integer)
    quote: Mapped[str] = mapped_column(Text)

    fact: Mapped[Fact] = relationship(back_populates="sources")
    fragment: Mapped[Fragment] = relationship()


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


class Account(Base):
    """Учётная запись с неизменяемым логином для связи с историей действий."""

    __tablename__ = "account"

    id: Mapped[uuid.UUID] = _uuid_pk()
    login: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(16))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _created_at()


class LoginSession(Base):
    __tablename__ = "login_session"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("account.id"), index=True)
    last_activity: Mapped[datetime] = _created_at()


class AuditEvent(Base):
    """Шаблон маршрута и идентификатор объекта без содержимого запроса."""

    __tablename__ = "audit_event"

    id: Mapped[uuid.UUID] = _uuid_pk()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    actor: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(256))
    object_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[int] = mapped_column(Integer)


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
