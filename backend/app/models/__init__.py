"""Пациенты, файлы, документы, фрагменты и факты с происхождением.

Клинические понятия в код не зашиты: колонки *_type, *_status и specialty
хранят коды из таблицы `vocabulary`, которая загружается из content/vocabulary.csv.

Версии: документы и факты не изменяются на месте. Изменение создаёт новую
строку с тем же `logical_key`, `version + 1` и `supersedes_id` на прежнюю;
у прежней строки `is_current = false`.
"""

# Порядок регистрации таблиц сохранён для миграций и построения схемы.
# isort: off
from ..db import Base
from .clinical import (
    VocabularyEntry,
    Patient,
    IngestionRun,
    SourceFile,
    Document,
    Fragment,
    Fact,
    FactSource,
)
from .assistant import (
    AssistantRequest,
    AssistantHint,
)
from .access import (
    Account,
    LoginSession,
    AuditEvent,
)
from .guidelines import (
    GuidelineEdition,
    GuidelinePublication,
    GuidelineDraft,
    GuidelineCheck,
    GuidelineCall,
    HypothesisRevision,
)
from .terminology import (
    InstrumentEdition,
    DocumentRuleVersion,
    TerminologyBaseEdit,
    TerminologySnapshot,
    TerminologyImport,
    TerminologyProposal,
)
# isort: on

__all__ = [
    "Account",
    "AssistantHint",
    "AssistantRequest",
    "AuditEvent",
    "Base",
    "Document",
    "DocumentRuleVersion",
    "Fact",
    "FactSource",
    "Fragment",
    "GuidelineCall",
    "GuidelineCheck",
    "GuidelineDraft",
    "GuidelineEdition",
    "GuidelinePublication",
    "HypothesisRevision",
    "IngestionRun",
    "InstrumentEdition",
    "LoginSession",
    "Patient",
    "SourceFile",
    "TerminologyBaseEdit",
    "TerminologyImport",
    "TerminologyProposal",
    "TerminologySnapshot",
    "VocabularyEntry",
]
