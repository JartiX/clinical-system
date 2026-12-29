"""Дополнительные правила для документов, которые поставка не распознала."""

import re
from dataclasses import replace
from itertools import islice
from pathlib import Path

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from .content import Content, FileRule, normalize
from .models import DocumentRuleVersion


def current_rules(session: Session) -> list[DocumentRuleVersion]:
    row = DocumentRuleVersion
    latest = select(row.rule_id, func.max(row.version)).group_by(row.rule_id)
    return list(session.scalars(
        select(row).where(tuple_(row.rule_id, row.version).in_(latest)).order_by(row.rule_id)
    ))


def compile_rule(payload: dict) -> FileRule:
    # Сохраняем знаки внутри фразы, включая плюс и дефис. Метасимволы не исполняются.
    literal = re.escape(normalize(payload["phrase"]))
    return FileRule(
        re.compile(r"(?<!\w)" + literal + r"(?!\w)"),
        payload["doc_type"], payload["specialty"], payload["splitter"], payload["match"],
    )


def with_document_rules(session: Session, content: Content) -> Content:
    rules = tuple(compile_rule(v.payload) for v in current_rules(session) if v.payload["active"])
    return replace(content, document_rules=rules) if rules or content.document_rules else content


def document_matches(rules: tuple[FileRule, ...], file_name: str, text: str) -> list[FileRule]:
    """Сравниваем только имя без расширения и пять первых непустых строк по отдельности."""
    path = Path(file_name)
    if not rules or path.suffix.lower() in {".csv", ".xlsx"}:
        return []
    name = normalize(path.stem)
    head = list(islice((normalize(line) for line in text.split("\n") if line.strip()), 5))
    return [
        rule for rule in rules
        if any(rule.pattern.search(line) for line in ([name] if rule.match == "name" else head))
    ]
