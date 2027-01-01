"""Одна задача на формулировку в карте, независимо от числа её источников."""

from sqlalchemy import select

from ..extraction.catalog import base_edits, catalog_terms, suggestion_key
from ..models import TerminologyProposal


def key(item):
    return suggestion_key(item["fact_type"], item.get("term_candidate") or item["label"], item.get("alias_candidate"))


def queue_state(db, rows, existing):
    """Словарь и очередь читаются одним запросом, чтобы не потерять заявку при её утверждении."""
    include_pending = any(hint.kind == "term" and not hint.decision for hint, _ in rows)
    statuses = ("approved", "pending") if include_pending else ("approved",)
    # Авторы и прочие данные заявок не нужны для сопоставления.
    entries = db.execute(
        select(
            TerminologyProposal.id, TerminologyProposal.target_id, TerminologyProposal.status,
            TerminologyProposal.fact_type, TerminologyProposal.label, TerminologyProposal.unit,
            TerminologyProposal.alias, TerminologyProposal.code,
        ).where(TerminologyProposal.status.in_(statuses))
    ).all()
    catalog = catalog_terms(entries, base_edits(db))
    if not include_pending:
        return catalog, set()
    blocked = {
        suggestion_key(e.fact_type, e.alias or e.label, {"label": e.label, "code": e.code} if e.alias else None)
        for e in entries if e.status == "pending"
    }
    # Снятие действует в пределах карты, заявка — до решения по общему словарю.
    for hint, _ in rows:
        item = hint.proposal
        if hint.kind == "term":
            if hint.decision == "dismiss":
                blocked.add(key(item))
        elif item.get("term_candidate") and not item.get("review_advice") and not item.get("code"):
            blocked.add(key(item))
    for fact in existing.values():
        if (fact.is_current and fact.confirmation_status != "rejected" and not fact.code
                and fact.value.get("term_candidate") and not fact.value.get("review_advice")):
            blocked.add(key(fact.value))
    return catalog, blocked
