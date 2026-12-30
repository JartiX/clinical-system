"""Общий клинический словарь и проверка предложений экспертом."""

import re
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.orm import undefer

from ..auth.access import Database
from ..extraction.catalog import Term, base_edits, catalog_terms, term_key
from ..extraction.measurements import normalized_unit
from ..extraction.term_text import valid_unit
from ..models import AuditEvent, TerminologyProposal

_ICD = re.compile(r"[A-Z][0-9]{2}(?:\.[0-9]{1,2})?")
_ATC = re.compile(r"[A-Z][0-9]{2}[A-Z]{2}[0-9]{2}")
_LOINC = re.compile(r"([0-9]{4,5})-([0-9])")
_LOCAL = re.compile(r"local:[a-z][a-z0-9_-]{1,63}")
_GENERATED = re.compile(r"local:[0-9a-f]{12}5[0-9a-f]{3}[89ab][0-9a-f]{15}")
_ICD_TRANSLATION = str.maketrans("АВСЕКМНОРТХУФ", "ABCEKMHOPTXYF")


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fact_type: Literal["diagnosis", "symptom", "event", "medication", "measurement"]
    label: str = Field(min_length=1, max_length=120)
    code: str | None = Field(default=None, max_length=128)
    unit: str | None = Field(default=None, max_length=32)
    alias: str | None = Field(default=None, max_length=120)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int | None = Field(default=None, ge=1)
    status: Literal["approved", "rejected", "revoked"]
    code: str | None = Field(default=None, max_length=128)


def _code(fact_type: str, value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    value = value.strip()
    if fact_type == "diagnosis":
        canonical = value.upper().translate(_ICD_TRANSLATION)
        if _ICD.fullmatch(canonical):
            return canonical
        raise HTTPException(422, "Укажите код МКБ-10 в формате F41.1")
    canonical = value.lower()
    if _LOCAL.fullmatch(canonical) and len(re.findall(r"\d", canonical)) <= 4:
        return canonical
    if fact_type == "medication" and _ATC.fullmatch(value.upper()):
        return value.upper()
    if fact_type == "measurement" and (match := _LOINC.fullmatch(value)):
        digits = [int(char) * (2 if index % 2 == 0 else 1) for index, char in enumerate(reversed(match[1]))]
        if (sum(digit // 10 + digit % 10 for digit in digits) + int(match[2])) % 10 == 0:
            return value
    raise HTTPException(422, "Укажите корректный код для этого типа или оставьте поле пустым")


def _unit(fact_type: str, value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    if fact_type != "measurement" or not valid_unit(value):
        raise HTTPException(422, "Укажите допустимую единицу измерения, например мг/л или %")
    return re.sub(r"\s*/\s*", "/", " ".join(value.split()))


def _rows(db: Database, write: bool = False) -> list[TerminologyProposal]:
    if write:
        # Проверки конфликтов и решение выполняются над одним состоянием словаря.
        db.execute(text("LOCK TABLE terminology_proposal IN SHARE ROW EXCLUSIVE MODE"))
    return list(
        db.scalars(
            select(TerminologyProposal).order_by(
                TerminologyProposal.created_at.desc(), TerminologyProposal.id
            )
        )
    )


def _view(entry: TerminologyProposal) -> dict:
    return {
        "id": entry.id,
        "import_id": entry.import_id,
        "target_id": entry.target_id,
        "line": entry.line,
        "version": entry.version,
        "updated_by": entry.updated_by,
        "edited_by": entry.edited_by,
        "updated_at": entry.updated_at,
        "fact_type": entry.fact_type,
        "label": entry.label,
        "code": entry.code,
        "unit": entry.unit,
        "alias": entry.alias,
        "status": entry.status,
        "created_by": entry.created_by,
        "reviewed_by": entry.reviewed_by,
        "created_at": entry.created_at,
        "reviewed_at": entry.reviewed_at,
    }


def _alias_target(
    body: Proposal, label: str, rows: list[TerminologyProposal], catalog: list[Term]
) -> tuple[Term, uuid.UUID | None]:
    code = _code(body.fact_type, body.code) if body.fact_type == "diagnosis" else body.code
    type_code, name = (body.fact_type, term_key(code or "")), term_key(label)
    target = next(
        (
            term
            for term in catalog
            if (term.fact_type, term_key(term.code or "")) == type_code
            and name in {term_key(term.label), term_key(term.original_label or "")}
        ),
        None,
    )
    if target is None:
        raise HTTPException(409, "Выберите действующий термин с указанным названием и кодом")
    if body.unit and normalized_unit(body.unit) != normalized_unit(target.unit or ""):
        raise HTTPException(422, "Единица синонима должна совпадать с единицей действующего термина")
    target_entry = next(
        (
            row
            for row in rows
            if row.status == "approved"
            and row.alias is None
            and (row.fact_type, row.code, row.label) == (target.fact_type, target.code, target.label)
        ),
        None,
    )
    return target, target_entry.id if target_entry else None


def reserved_code(entry):
    if entry.alias:
        return None
    if entry.code or entry.fact_type == "diagnosis":
        return entry.code
    return local_code(entry.fact_type, entry.label)


class Availability:
    """Индексы для проверки кодов, названий и связанных записей за один проход."""

    def __init__(self, rows, catalog):
        self.catalog = catalog
        self.names = {term_key(name) for term in catalog for name in (term.label, term.original_label) if name}
        self.codes = {(term.fact_type, term_key(term.code)) for term in catalog if term.code}
        # Обратная проверка не даёт короткому новому термину перекрыть ранее принятую длинную фразу.
        self.contains = defaultdict(set)
        for term in catalog:
            for name in (term.label, term.original_label, *term.aliases):
                if not name:
                    continue
                for part in phrase_parts(term_key(name)):
                    self.contains[part].add(term.fact_type)
        self.pending_names = {}
        self.pending_codes = {}
        self.retired = defaultdict(list)
        self.generated_types = defaultdict(set)
        for row in rows:
            if not row.alias and row.status != "rejected" and _GENERATED.fullmatch(row.code or ""):
                self.generated_types[row.code].add(row.fact_type)
            if row.status == "pending":
                self.pending_names[term_key(row.alias or row.label)] = row.id
                if code := reserved_code(row):
                    self.pending_codes[(row.fact_type, term_key(code))] = row.id
            elif row.status == "revoked" and not row.alias:
                self.retired[row.fact_type].append(row)

    def check(self, entry, reserve=False):
        phrase = term_key(entry.alias or entry.label)
        if not entry.alias and not entry.code and entry.fact_type != "diagnosis":
            # После переименования UUIDv5 по текущему названию уже другой.
            # Восстанавливаем только прежний автокод того же понятия.
            previous = {
                row.code
                for row in self.retired[entry.fact_type]
                if term_key(row.label) == phrase and row.unit == entry.unit
            }
            if len(previous) == 1:
                old_code = previous.pop()
                if _GENERATED.fullmatch(old_code or "") and old_code != local_code(entry.fact_type, entry.label):
                    entry.code = old_code
        code = reserved_code(entry)
        if self.generated_types.get(code, set()) - {entry.fact_type}:
            raise HTTPException(409, "Локальный код закреплён за другим типом понятия")
        key = (entry.fact_type, term_key(code)) if code else None
        if (
            key in self.codes
            or phrase in self.names
            or self.contains.get(phrase, set()) - {entry.fact_type}
            or any(
                term.pattern.fullmatch(phrase)
                or (term.fact_type != entry.fact_type and (
                    term.pattern.search(phrase)
                    # Часть шаблонов срабатывает только перед числом. Проверяем
                    # также положение перед значением, не принимая само число за термин.
                    or ((match := term.pattern.search(phrase + " 1")) and match.end() <= len(phrase))
                ))
                for term in self.catalog
            )
        ):
            raise HTTPException(409, "Название, синоним или код уже есть в словаре")
        if self.pending_names.get(phrase) not in (None, entry.id) or self.pending_codes.get(key) not in (
            None,
            entry.id,
        ):
            raise HTTPException(409, "Такое предложение уже ожидает решения эксперта")
        if entry.alias:
            return
        for row in self.retired[entry.fact_type]:
            same_label = term_key(row.label) == phrase
            same_code = row.code == code
            if (code and same_label != same_code) or (same_label and row.unit != entry.unit):
                raise HTTPException(409, "Код и исходные атрибуты отозванного термина связаны с историей")
        if key and reserve:
            self.pending_codes[key] = entry.id


def phrase_parts(phrase):
    """Те же границы, что у буквальных терминов в каталоге."""
    starts = [0, *(m.end() for m in re.finditer(r"\W", phrase))]
    ends = [*(m.start() for m in re.finditer(r"\W", phrase)), len(phrase)]
    for start in starts:
        for end in ends:
            if end > start:
                yield phrase[start:end]


def check_overlaps(phrases):
    """Найти включения между типами в одном наборе новых буквальных фраз."""
    for phrase, entry in phrases.items():
        for part in phrase_parts(phrase):
            if (inner := phrases.get(part)) and inner.fact_type != entry.fact_type:
                yield entry, inner


def load_versions(db, entries):
    """Загрузить историю изменяемых строк одним запросом, не читая весь архив."""
    ids = {e.id for e in entries}
    if ids:
        db.scalars(
            select(TerminologyProposal)
            .where(TerminologyProposal.id.in_(ids))
            .options(undefer(TerminologyProposal.versions))
        ).all()


def record_version(db: Database, entry: TerminologyProposal, now: datetime):
    entry.versions = [*entry.versions, jsonable_encoder(_view(entry))]
    entry.version += 1
    entry.updated_by = db.info["actor"]
    entry.updated_at = now


def local_code(kind: str, label: str) -> str:
    stable_id = uuid.uuid5(uuid.NAMESPACE_URL, f"clinical-system/{kind}/{term_key(label)}")
    return f"local:{stable_id.hex}"


def _record_decision(db: Database, entry: TerminologyProposal, status: str, now: datetime) -> None:
    entry.status = status
    entry.reviewed_by = db.info["actor"]
    entry.reviewed_at = now
    db.add(
        AuditEvent(actor=entry.reviewed_by, object_id=entry.id, action=f"terminology.{status}", status=200)
    )


def expert(db: Database):
    if db.info["account"].role != "expert":
        raise HTTPException(403, "Решение по словарю доступно только психиатру-эксперту")


def publish_own(db: Database, rows, entries, object_id):
    """Опубликовать новые записи эксперта в транзакции создания, сохранив общий аудит и откат."""
    from ..terminology_snapshots import save_snapshot

    expert(db)
    if not entries or any(e.created_by != db.info["actor"] or e.status != "pending" for e in entries):
        raise HTTPException(409, "Проверьте состав публикации")
    codes = {e.id: e.code for e in entries if e.fact_type == "diagnosis" and not e.alias}
    if not all(codes.values()):
        raise HTTPException(422, "Перед публикацией укажите код МКБ-10 для каждого нового диагноза")
    save_snapshot(db, rows, "baseline", None)
    complete = [*rows, *entries]
    moderate(db, complete, entries, "approved", codes)
    db.flush()
    save_snapshot(db, complete, "approve", object_id)


def find_entry(rows, entry_id):
    entry = next((row for row in rows if row.id == entry_id), None)
    if entry is None:
        raise HTTPException(404, "Предложение не найдено")
    return entry


def check_version(entry, version):
    if version != entry.version and (version is not None or entry.version != 1):
        raise HTTPException(409, "Запись изменилась. Обновите словарь.")


def change_status(db, entry, status, now):
    record_version(db, entry, now)
    _record_decision(db, entry, status, now)


def moderate(db, rows, selected, status, codes):
    """Проверить связанные строки под общей блокировкой с одиночным редактором."""
    expert(db)
    if any(entry.status != "pending" for entry in selected):
        raise HTTPException(409, "Строки уже проверены. Обновите список.")
    required = {r.id for r in selected if not r.alias and r.fact_type == "diagnosis" and status == "approved"}
    if set(codes) != required:
        raise HTTPException(422, "Проверьте код МКБ-10 каждого нового диагноза")
    now = datetime.now(UTC)
    targets = {entry.id for entry in selected if not entry.alias}
    children = [r for r in rows if r.target_id in targets and r.status == "pending"]
    load_versions(db, [*selected, *children])
    if status == "rejected":
        selected_ids = {row.id for row in selected}
        if any(child.id not in selected_ids for child in children):
            raise HTTPException(409, "Вместе с понятием выберите его ожидающие синонимы")
        for entry in selected:
            change_status(db, entry, status, now)
        return
    edits = base_edits(db)
    catalog = catalog_terms(rows, edits)
    check = Availability(rows, catalog)
    if any(check_overlaps({term_key(e.alias or e.label): e for e in selected})):
        raise HTTPException(409, "Выбранные формулировки перекрывают разные типы понятий. Проверьте строки.")
    # Сначала обрабатываем понятия, порядок строк в файле не важен.
    concepts = {e.id: e for e in selected if not e.alias}
    for entry in concepts.values():
        record_version(db, entry, now)
        if entry.fact_type == "diagnosis":
            entry.code = _code(entry.fact_type, codes[entry.id])
            if not entry.code:
                raise HTTPException(422, "Эксперт должен указать код МКБ-10 для нового диагноза")
        elif entry.code is None:
            entry.code = local_code(entry.fact_type, entry.label)
        check.check(entry, reserve=True)
    synced = set()
    for child in children:
        target = concepts[child.target_id]
        if child.code != target.code:
            record_version(db, child, now)
            child.code = target.code
            synced.add(child.id)
    for entry in concepts.values():
        _record_decision(db, entry, status, now)
    aliases = [e for e in selected if e.alias]
    if aliases:
        catalog = catalog_terms(rows, edits)
        check = Availability(rows, catalog)
        targets = {(t.fact_type, t.code, t.label): t.unit for t in catalog}
        ids = {(r.fact_type, r.code, r.label): r.id for r in rows if r.status == "approved" and not r.alias}
        for entry in aliases:
            key = entry.fact_type, entry.code, entry.label
            if key not in targets or ids.get(key) != entry.target_id or targets[key] != entry.unit:
                raise HTTPException(409, "Исходный термин изменился. Проверьте понятие и синоним.")
            check.check(entry)
        for entry in aliases:
            if entry.id not in synced:
                record_version(db, entry, now)
            _record_decision(db, entry, status, now)
