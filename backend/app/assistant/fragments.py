"""Врач видит точный отрывок, который будет разобран. Координаты относятся к версии документа."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session, selectinload

from ..extraction.catalog import relevant_revision
from ..extraction.term_matching import _fold, _matches
from ..extraction.windows import SIZE, Window
from ..facts.repository import text_documents
from ..model_privacy import require_safe_text, sources_match
from ..models import Document, Patient
from .plans import Changed, digest


@dataclass
class FragmentPlan:
    document: Document
    window: Window
    start: int
    end: int
    fingerprint: str
    catalog: str

    def includes(self, item: dict) -> bool:
        if item["start"] >= self.end or item["end"] <= self.start:
            return False
        if self.start <= item["start"] and item["end"] <= self.end:
            return True
        if "term_position" in item:
            position = item["term_position"]
            literal = item.get("term_candidate") or item.get("term_literal")
            return bool(literal and position < self.end and position + len(literal) > self.start)
        # Нужное утверждение может быть лишь частью общей фразы о двух признаках.
        # Для перефразировки без точного вхождения не угадываем, какие слова имелись в виду.
        assertion = item.get("_assertion_start")
        if assertion is not None and self.start <= assertion and item["end"] <= self.end:
            return True
        text = self.document.text[item["start"] : item["end"]]
        return any(
            hit.term.fact_type == item["fact_type"]
            and hit.term.code == item.get("code")
            and item["start"] + hit.start < self.end
            and item["start"] + hit.end > self.start
            for hit in _matches(_fold(text))
        )

    def preview(self):
        return {
            "context": self.document.text[self.window.start : self.window.end],
            "context_start": self.window.start,
            "context_end": self.window.end,
        }


def prepare(
    db: Session, patient: Patient, doc_id: UUID, version: int, start: int, end: int, quote: str,
    *, omissions: bool = False,
) -> FragmentPlan:
    doc = db.scalar(
        text_documents(patient.id)
        .where(Document.id == doc_id, Document.version == version)
        .options(selectinload(Document.fragments))
    )
    if not doc or not sources_match(db, patient, [doc_id]):
        raise Changed()
    if not (0 <= start < end <= len(doc.text)) or doc.text[start:end] != quote or not quote.strip():
        raise Changed()
    index = next(
        (i for i, part in enumerate(doc.fragments) if part.start_offset <= start < end <= part.end_offset),
        None,
    )
    if index is None or end - start > SIZE:
        raise ValueError("Выделите до 5 000 символов внутри одного фрагмента.")
    # По одной соседней реплике в каждую сторону. Не догружаем остаток документа в модель.
    first = doc.fragments[max(0, index - 1)].start_offset
    last = doc.fragments[min(len(doc.fragments) - 1, index + 1)].end_offset
    if last - first > SIZE:
        first = max(first, min(last - SIZE, start - (SIZE - (end - start)) // 2))
        last = first + SIZE
        # Не начинаем и не заканчиваем контекст посередине слова, если это возможно.
        while first < start and first and doc.text[first - 1].isalnum() and doc.text[first].isalnum():
            first += 1
        while (
            last > end and last < len(doc.text) and doc.text[last - 1].isalnum() and doc.text[last].isalnum()
        ):
            last -= 1
    context = doc.text[first:last]
    require_safe_text(context, patient_code=patient.code, aliases=patient.aliases)
    revision = relevant_revision(context)
    return FragmentPlan(
        doc,
        Window(first, first, last, (start - first, end - first)),
        start,
        end,
        digest(
            doc.id,
            doc.version,
            doc.doc_type,
            doc.doc_date,
            first,
            last,
            start,
            end,
            context,
            revision,
            omissions,
        ),
        revision,
    )
