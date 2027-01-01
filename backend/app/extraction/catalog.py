"""Справочник терминов для разбора фраз и сверки атрибутов модели."""

import csv
import hashlib
import json
import re
import uuid
from collections import defaultdict
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import TerminologyBaseEdit, TerminologyProposal


@dataclass(frozen=True)
class Term:
    fact_type: str
    code: str | None
    label: str
    pattern: re.Pattern | None = None
    unit_pattern: re.Pattern | None = None
    unit: str | None = None
    calculation: str | None = None
    aliases: tuple[str, ...] = ()
    extension: bool = False
    unit_requires_match: bool = False
    base_id: uuid.UUID | None = None
    original_label: str | None = None
    original_pattern: re.Pattern | None = None
    version: int | None = None


@lru_cache
def base_terms() -> list[Term]:
    with (settings.content_dir / "clinical_terms.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        return [
            Term(
                row["fact_type"],
                row["code"] or None,
                row["label"],
                re.compile(rf"(?<!\w)(?:{row['pattern']})(?!\w)"),
                re.compile(rf"\s*(?:{row['unit_pattern']})(?!\w)") if row["unit_pattern"] else None,
                row["unit"] or None,
                row["calculation"].strip() or None,
                base_id=uuid.uuid5(
                    uuid.NAMESPACE_URL, f"clinical-system/base/{row['fact_type']}/{row['code']}"
                ),
                original_label=row["label"],
                version=1,
            )
            for row in rows
        ]


def term_key(value: str) -> str:
    return " ".join(value.casefold().replace("ё", "е").split())


def suggestion_key(kind: str, phrase: str, alias: dict | None = None):
    """Различать новые термины и синонимы разных понятий, включая переименованные."""
    target = (alias.get("code") or term_key(alias["label"])) if alias else None
    return kind, term_key(phrase), target


def _literal(phrase: str) -> str:
    return r"\s+".join(re.escape(word) for word in term_key(phrase).split())


def _literal_unit(unit: str | None) -> re.Pattern | None:
    if not unit:
        return None
    pattern = _literal(unit).replace("/", r"\s*/\s*")
    return re.compile(rf"\s*{pattern}(?![\w/²³^]|\s*[/^])", re.IGNORECASE)


def base_edits(session: Session) -> list[TerminologyBaseEdit]:
    return list(session.scalars(select(TerminologyBaseEdit)))


def _with_phrases(pattern: re.Pattern, labels: Iterable[str]) -> re.Pattern:
    literals = {term_key(label) for label in labels}
    alternatives = [
        rf"(?<!\w){_literal(phrase)}(?!\w)"
        for phrase in sorted(literals, key=lambda value: (-len(value), value))
        if not pattern.fullmatch(phrase)
    ]
    if not alternatives:
        return pattern
    return re.compile("|".join((*alternatives, pattern.pattern)), pattern.flags)


def catalog_terms(
    entries: Iterable[TerminologyProposal], edits: Iterable[TerminologyBaseEdit] = ()
) -> list[Term]:
    """Объединить исходный каталог и действующие решения эксперта."""
    updated = {edit.id: edit for edit in edits}
    catalog = {}
    bases = {}
    labels = {}
    for term in base_terms():
        edit = updated.get(term.base_id)
        key = term.fact_type, term.code, edit.label if edit else term.label
        if edit:
            if edit.label != term.label:
                labels[key] = (term.label, edit.label)
            term = replace(term, label=edit.label, version=edit.version, original_pattern=term.pattern)
        catalog[key] = term
        bases[term.fact_type, term.code] = key
    targets = {}
    aliases = defaultdict(list)
    for entry in entries:
        if entry.status != "approved":
            continue
        key = (entry.fact_type, entry.code, entry.label)
        if entry.alias is not None:
            if entry.target_id is None:
                # У базового понятия нет строки-предложения. Его идентичность задают тип и код.
                key = bases.get((entry.fact_type, entry.code), key)
            aliases[key].append((entry.target_id, entry.alias))
            continue
        targets[key] = entry.id
        catalog[key] = Term(
            entry.fact_type,
            entry.code,
            entry.label,
            re.compile(rf"(?<!\w){_literal(entry.label)}(?!\w)"),
            _literal_unit(entry.unit),
            entry.unit,
            extension=True,
            unit_requires_match=entry.fact_type == "measurement",
        )
    # Синоним сохраняет атрибуты понятия и перестаёт действовать вместе с ним.
    for key, term in catalog.items():
        phrases = tuple(
            sorted(
                (alias for target, alias in aliases.get(key, ()) if target == targets.get(key)),
                key=term_key,
            )
        )
        if phrases or key in labels:
            pattern = _with_phrases(term.pattern, (*labels.get(key, ()), *phrases))
            catalog[key] = replace(term, pattern=pattern, original_pattern=term.pattern, aliases=phrases)
    return list(catalog.values())


_active_terms: ContextVar[list[Term] | None] = ContextVar("active_terms", default=None)


def catalog_revision() -> str:
    """Снимок понятий и их распознавания без текстов карт."""
    entries = sorted(
        (
            t.fact_type,
            t.label,
            t.code or "",
            t.pattern.pattern,
            t.unit or "",
            t.unit_pattern.pattern if t.unit_pattern else "",
            t.calculation or "",
        )
        for t in terms()
    )
    return hashlib.sha256(json.dumps(entries, ensure_ascii=False).encode()).hexdigest()


def terms() -> list[Term]:
    catalog = _active_terms.get()
    return catalog if catalog is not None else base_terms()


def relevant_revision(text: str, codes=()) -> str:
    """Учитывать только совпадения в источнике и уже предложенные коды.

    Новые синонимы, которых нет в тексте, не меняют смысл завершённой части.
    """
    folded = text.lower().replace("ё", "е")
    keys = set(codes)
    entries = []
    for term in terms():
        spans = [(m.start(), m.end()) for m in term.pattern.finditer(folded)]
        if spans or (term.fact_type, term.code) in keys:
            entries.append((
                term.fact_type, term.code or "", term.label, term.unit or "",
                term.unit_pattern.pattern if term.unit_pattern else "", term.calculation or "", spans,
            ))
    return hashlib.sha256(json.dumps(sorted(entries), ensure_ascii=False).encode()).hexdigest()


@contextmanager
def active_catalog(session: Session) -> Iterator[None]:
    """Зафиксировать каталог для одной операции извлечения или сверки."""
    entries = session.scalars(select(TerminologyProposal).where(TerminologyProposal.status == "approved"))
    token = _active_terms.set(catalog_terms(entries, base_edits(session)))
    try:
        yield
    finally:
        _active_terms.reset(token)
