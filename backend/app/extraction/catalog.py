"""Справочник терминов для разбора фраз и сверки атрибутов модели."""

import csv
import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import TerminologyProposal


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
            )
            for row in rows
        ]


def term_key(value: str) -> str:
    return " ".join(value.casefold().replace("ё", "е").split())


def _literal(phrase: str) -> str:
    return r"\s+".join(re.escape(word) for word in term_key(phrase).split())


def _literal_unit(unit: str | None) -> re.Pattern | None:
    if not unit:
        return None
    pattern = _literal(unit).replace("/", r"\s*/\s*")
    return re.compile(rf"\s*{pattern}(?![\w/²³^]|\s*[/^])", re.IGNORECASE)


def catalog_terms(entries: Iterable[TerminologyProposal]) -> list[Term]:
    """Объединить исходный каталог и действующие решения эксперта."""
    catalog = {(term.fact_type, term.code, term.label): term for term in base_terms()}
    targets = {}
    aliases = defaultdict(list)
    for entry in entries:
        if entry.status != "approved":
            continue
        key = (entry.fact_type, entry.code, entry.label)
        if entry.alias is not None:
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
    for key, candidates in aliases.items():
        term = catalog.get(key)
        if term is None:
            continue
        phrases = tuple(
            sorted((alias for target, alias in candidates if target == targets.get(key)), key=term_key)
        )
        if phrases:
            alternatives = "|".join(
                rf"(?<!\w){_literal(phrase)}(?!\w)" for phrase in sorted(phrases, key=len, reverse=True)
            )
            catalog[key] = replace(
                term, pattern=re.compile(rf"(?:{alternatives}|{term.pattern.pattern})"), aliases=phrases
            )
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


@contextmanager
def active_catalog(session: Session) -> Iterator[None]:
    """Зафиксировать каталог для одной операции извлечения или сверки."""
    entries = session.scalars(select(TerminologyProposal).where(TerminologyProposal.status == "approved"))
    token = _active_terms.set(catalog_terms(entries))
    try:
        yield
    finally:
        _active_terms.reset(token)
