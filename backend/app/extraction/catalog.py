"""Справочник терминов для разбора фраз и сверки атрибутов модели."""

import csv
import re
from dataclasses import dataclass
from functools import lru_cache

from ..config import settings


@dataclass(frozen=True)
class Term:
    fact_type: str
    code: str | None
    label: str
    pattern: re.Pattern | None = None
    unit_pattern: re.Pattern | None = None
    unit: str | None = None
    calculation: str | None = None


@lru_cache
def terms() -> list[Term]:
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
