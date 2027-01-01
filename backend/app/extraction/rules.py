"""Обход документа с последовательным уточнением автора, субъекта и области назначения."""

import re
from dataclasses import dataclass
from datetime import date

from ..morphology import analyzer
from .catalog import terms
from .clause_facts import read_clause
from .dates import find_time_mentions
from .document_spans import Clause, DocumentLine, document_lines
from .language import (
    CLINICAL_TYPES,
    has_predicate,
    language,
    needs_antecedent,
    reported_author,
    speaker,
    subject_of,
    third_party_reference,
)
from .measurement_values import derive_bmi, derive_qtc
from .measurements import dated_lab_row, lab_header
from .medication_actions import _list_continuation, _list_heading
from .prescription_context import link_prescriptions
from .reporting import asserted_author, unresolved_report_subject
from .study_context import (
    independent_reading,
    keep_specimen,
    result_section,
    separate_study,
    study_context,
)
from .subject_context import administrative_code, complaint_subject, term_anchor
from .term_matching import _adjacent_code_title, _fold, _matches

__all__ = ["extract"]

_INTERVIEWS = {"interview_transcript", "informant_interview"}
_DATE_HEADING = re.compile(r"^\s*дата\s+(?:приема|визита|беседы|осмотра|консультации)\s*[:=]")


def _mark_subject(facts: list[dict], header: tuple[int, int] | None):
    for fact in facts:
        fact.update(subject="unclear", review_reason="subject")
        if header:
            span = {"start": header[0], "end": header[1]}
            quotes = fact.setdefault("evidence", [{"start": fact["start"], "end": fact["end"]}])
            if span not in quotes:
                quotes.insert(0, span)


def _dialogue_address(clause: str, items: list[dict]) -> bool:
    """Не присваивать собеседнику вопросы и согласуемое с ним будущее действие."""
    if not any(item["fact_type"] in {"medication", "event"} for item in items):
        return False
    for word in re.findall(r"\b[а-я]+\b", clause)[:5]:
        form = analyzer().parse(word)[0].tag
        if form.POS == "VERB" and (
            form.mood == "impr" or form.person == "2per"
            or form.person == "1per" and form.number == "plur" and form.tense == "futr"
        ):
            return True
    return False


def _previous_question(text: str, start: int) -> tuple[int, int] | None:
    """Учитывать, о ком спрашивают, в коротком ответе без явного подлежащего."""
    prefix = text[max(0, start - 500):start]
    question = re.search(r"([^.!?;\n]+\?)[ \t]*\r?\n(?:[ \t]*\r?\n)?[ \t]*$", prefix)
    if not question:
        return None
    for word in re.findall(r"\b[а-я]+\b", _fold(question[1])):
        form = analyzer().parse(word)[0].tag
        if form.POS == "NPRO" and form.person == "3per":
            left = start - len(prefix)
            return left + question.start(1), left + question.end(1)
    return None


def _default_author(doc_type: str) -> str:
    if doc_type in {"informant_interview", "informant_record"}:
        return "informant"
    if doc_type == "interview_transcript":
        return "patient"
    return "clinician" if doc_type in CLINICAL_TYPES else "unknown"


@dataclass
class _ListContext:
    """Раздел документа переживает смену строки, продолжение перечня действует внутри строки."""

    intent: str | None = None
    span: tuple[int, int] | None = None

    def heading(self, text: str, start: int) -> bool:
        heading = _list_heading(text)
        if heading:
            self.intent, length = heading
            self.span = (start, start + length)
        return bool(heading)

    def attach(self, items: list[dict], start: int):
        if not self.span or not self.intent or self.span[1] > start:
            return
        for item in items:
            if (
                item["fact_type"] not in {"medication", "event"} or item.get("intent") != self.intent
                or item.get("evidence") or item.get("action") in {"change", "stop", "not_taking"}
            ):
                continue
            item["evidence"] = [
                {"start": self.span[0], "end": self.span[1]},
                {"start": item["start"], "end": item["end"]},
            ]

    def advance(self, part: Clause, subject: str, items: list[dict], section: "_ListContext"):
        if (
            part.separator == ";" and subject == "patient"
            and not any(item.get("review_reason") or item.get("negated") for item in items)
            and (shared := _list_continuation(part.text))
        ):
            self.intent, self.span = shared, (part.start, part.start + len(part.text))
        elif self.span != section.span and (
            part.separator != ";" or not items
            or not all(item.get("intent") == self.intent and item.get("action") in {"taking", "prescribed"}
                       and not item.get("review_reason") for item in items)
        ):
            self.intent, self.span = section.intent, section.span


class _DocumentReader:
    """Состояние только одного вызова. Переходы между фразами идут в порядке источника."""

    def __init__(self, text: str, doc_date: date | None, doc_type: str):
        self.text = text
        self.date = doc_date
        self.doc_type = doc_type
        self.default_author = _default_author(doc_type)
        self.interview = doc_type in _INTERVIEWS
        self.facts: list[dict] = []
        self.previous: list[dict] = []
        self.section = _ListContext()
        self.drug_question = False
        self.header = self.study = self.prior_person = None
        self.kinds = {t.code: t.calculation for t in terms() if t.calculation}

    def _boundary(self, row: DocumentLine) -> bool:
        """Обработать разрывы раздела, вопрос на следующей строке и новую дату."""
        line = row.text
        if not line or row.scope and row.scope.skip:
            self.prior_person = None
            self.previous = []
            if not (
                not line and self.section.span and not self.text[self.section.span[1]:row.start].strip()
                and re.match(r"^\s*(?:[-–—•]|\d+[.)])", row.following)
            ):
                self.section = _ListContext()
            self.header = self.study = None
            self.drug_question = False
            if not line:
                return True
        if self.interview and line.endswith(",") and re.match(
            r"^\s*[^.:!?\n]{1,36}\?", self.text[row.end:row.end+100]
        ):
            self.previous = []
            self.prior_person = None
            return True
        if _DATE_HEADING.match(line):
            self.prior_person = None
            self.date = next((t.value for t in find_time_mentions(line, self.date) if t.value), self.date)
            self.previous = []
            self.section = _ListContext()
            self.header = self.study = None
            return True
        return False

    def _table(self, row, line, line_offset, author, context):
        if table := lab_header(line, line_offset):
            self.prior_person = None
            self.header = table
            self.previous = []
            return True
        if self.header and context != "prescription":
            rows = dated_lab_row(
                self.header, _matches(line), line, line_offset, row.end, row.next_rows(len(self.header.dates)), author,
            )
            if rows is not None:
                if self.study and self.study.specimen and self.study.author == author:
                    for item in rows:
                        keep_specimen(item, self.study)
                if row.scope and row.scope.review:
                    _mark_subject(rows, row.scope.review)
                self.facts.extend(rows)
                self.previous = []
                return True
            if not re.fullmatch(r"[<>≤≥]?\s*\d+(?:[.,]\d+)?", line):
                self.header = None
        return False

    def _attribute(self, row, line, part, role, author, subject):
        clause, cursor, start = part.text, part.cursor, part.start
        scope = row.scope
        # Реплики без подписей не доказывают, что говорит сам пациент.
        if (
            self.interview
            and not role and not language()["first_person"].search(clause)
            and (re.search(r"\b(?:вы|вас|вам|ваш\w*)\b", clause) or (
                re.match(r"\s*нет\b", row.following)
            ) or _dialogue_address(clause, self.previous))
        ):
            for item in self.previous:
                item.update(review_reason="meaning", quality_issue="author", author="unknown")
                if (
                    item["fact_type"] == "symptom" and not item.get("negated")
                    and re.match(r"\s*нет\b", row.following)
                    and not self.text[start + len(clause):row.end].strip(".?! \t\r\n")
                ):
                    # Отдельное «нет» не доказывает ни вопрос, ни отрицание именно этого признака.
                    item.setdefault("review_advice", "question")
                    item["uncertain"] = True
                if item["fact_type"] == "event" and item.get("intent") in {None, "actual"}:
                    item["intent"] = "mention"
        if (
            self.prior_person and self.doc_type in CLINICAL_TYPES and not scope and (
                (not cursor and separate_study(_fold(self.text[slice(*self.prior_person)]), clause))
                or (
                    (not cursor or line[:cursor].rstrip().endswith("."))
                    and self.previous and all(item["fact_type"] == "measurement" for item in self.previous)
                    and independent_reading(_fold(self.text[slice(*self.prior_person)]), clause)
                )
            )
        ):
            self.prior_person = None
        if (
            self.previous and not self.prior_person and not role and not cursor and not has_predicate(clause)
            and self.interview
        ):
            self.prior_person = _previous_question(self.text, start)
        if needs_antecedent(clause, author, self.prior_person is not None):
            _mark_subject(self.previous, self.prior_person)
        elif scope and scope.review:
            _mark_subject(self.previous, scope.review)
        elif subject == "unclear":
            isolated_code = None
            if self.doc_type == "administrative_record" and not role and not scope:
                # Отдельный код в конце многопольной формы не наследует оговорку
                # из названия услуги. Сохранить только явную рубрику для сверки.
                for item in self.previous:
                    if span := administrative_code(self.text, item):
                        isolated_code = item
                        item.update(start=span[0], end=span[1], uncertain=False, review_reason="meaning")
                        item.update(subject="patient", quality_issue="meaning")
                        if item.get("date_origin") == "text":
                            item.update(date=None, precision="unknown", date_origin="unknown")
                        self.previous = [
                            row for row in self.previous
                            if not (
                                row["fact_type"] == "event" and row.get("quality_issue") == "action"
                                and (anchor := term_anchor(self.text, row))
                                and self.text[anchor[1]:span[0]].lstrip().startswith(":")
                                and not has_predicate(_fold(self.text[row["start"]:anchor[0]].rsplit(":", 1)[-1]))
                            )
                        ]
                        break
            # Один участник пояснения не меняет владельца всех пунктов списка.
            for item in self.previous:
                if item is isolated_code:
                    continue
                if complaint_subject(self.text, self.doc_type, item) != "patient":
                    _mark_subject([item], None)

    def _consume(self, row, line, part, role, author, subject, active, isolated):
        clause, start = part.text, part.start
        if part.cursor:
            active.heading(clause, start)
        if active.span and active.span[1] <= start and has_predicate(clause):
            active.intent = active.span = None
            self.section = _ListContext()
        self.previous = read_clause(
            clause, start, start + len(clause), self.date, author, active.intent, self.previous, doc_type=self.doc_type,
        )
        if isolated:
            self.previous = [
                item for item in self.previous if complaint_subject(self.text, self.doc_type, item) == "patient"
            ]
            self.study = None
        active.attach(self.previous, start)
        self.study = study_context(self.study, clause, start, author, self.previous, self.kinds)
        self._attribute(row, line, part, role, author, subject)
        if self.doc_type in CLINICAL_TYPES:
            for item in self.previous:
                # Сначала проверяем смысл и владельца, затем источник самого сообщения.
                if origin := asserted_author(self.text, self.doc_type, item):
                    item["author"] = origin
                if unresolved_report_subject(self.text, self.doc_type, item):
                    _mark_subject([item], None)
        if self.facts and self.previous and _adjacent_code_title(self.text, self.facts[-1], self.previous[0]):
            # Оставляем точный код и обе части цитаты для проверки врачом.
            self.facts[-1].update(end=self.previous.pop(0)["end"], review_reason="meaning", quality_issue="meaning")
        self.facts.extend(self.previous)

    def read(self, row: DocumentLine):
        if self._boundary(row):
            return
        role, line = speaker(row.text)
        author = role or self.default_author
        if role:
            self.prior_person = None
            self.section = _ListContext()
        line_offset = row.start + len(row.text) - len(line)
        replying = self.drug_question and author == "patient"
        self.drug_question = (
            author == "clinician" and line.endswith("?") and bool(language()["drug_question"].search(line))
        )
        if not self.section.heading(line, line_offset) and (
            result_section(line) or re.match(r"^\s*[а-я][а-я\s-]{1,34}:\s*", line)
        ):
            self.section = _ListContext()
        active = _ListContext("reply" if replying else self.section.intent, self.section.span)
        # Разделитель табличных ячеек заменяем без изменения позиций цитат.
        if re.match(r"^[^;]{1,60};\s*[<>≤≥]?\d+(?:[.,]\d+)?\s*;[^;]+;\s*[\d<>≤≥]", line):
            line = line.replace(";", "|")
        if self._table(row, line, line_offset, author, active.intent):
            return
        subject = "patient"
        for part in row.clauses(self.text, line, line_offset):
            if subject == "patient" or language()["new_subject"].match(part.text):
                subject = subject_of(part.text, reported_author(part.text, author))
            isolated = subject == "other" and not self.prior_person and not row.scope and self.doc_type in CLINICAL_TYPES
            if subject == "other" and not isolated:
                self.previous = []
                self.study = None
            elif part.text:
                self._consume(row, line, part, role, author, subject, active, isolated)
            active.advance(part, subject, self.previous, self.section)
            if part.text:
                self.prior_person = (
                    (part.start, part.start + len(part.text)) if third_party_reference(part.text) else None
                )
            if part.separator and not part.separator.startswith(","):
                subject = "patient"


def extract(text: str, doc_date: date | None, doc_type: str) -> list[dict]:
    """Найти кандидатов с точными позициями цитат внутри переданного фрагмента."""
    reader = _DocumentReader(text, doc_date, doc_type)
    for row in document_lines(text, doc_type):
        reader.read(row)
    facts = reader.facts
    link_prescriptions(text, doc_type, facts)
    return sorted(
        facts + derive_bmi(facts) + derive_qtc(facts), key=lambda fact: (fact["start"], fact["end"])
    )
