"""Актуальные связи источников и решения врача по ним."""

from collections import defaultdict
from datetime import UTC, datetime
from itertools import pairwise
from uuid import UUID

from sqlalchemy import select

from ..facts.repository import lock_patient, text_documents
from ..models import Document, Fact, FactSource, Fragment, IngestionRun, SourceFile
from .plans import Changed, digest

_REVIEW_METADATA = {
    "reviewer", "review_note", "review_advice", "model_suggestion", "model_subject",
    "quality_issue", "previous_quality_issue", "review_not_repeated", "requested_review",
    "dictionary_match", "alias_candidate", "source_method",
}


def _reports(db, patient, kind, field):
    return db.scalars(
        select(IngestionRun)
        .where(IngestionRun.patient_id == patient.id, IngestionRun.kind == kind, IngestionRun.report.has_key(field))
        .order_by(IngestionRun.finished_at.desc().nulls_last(), IngestionRun.started_at.desc(), IngestionRun.id.desc())
        .execution_options(populate_existing=True)
    )


def _results(db, patient):
    runs = list(_reports(db, patient, "context_assist", "chain_result"))
    if runs:
        return [(run.id, run.report["chain_result"]) for run in runs]
    legacy = _reports(db, patient, "context_assist", "context_batches").first()
    if not legacy:
        return []
    report = legacy.report
    return [(legacy.id, {
        "links": [
            {"kind": pair["kind"], "explanation": "", "sources": [pair["first"], pair["second"]]}
            for batch in report["context_batches"]
            for pair in batch["pairs"]
        ],
        "document_ids": report["document_ids"],
        "status": report["context_status"],
        "coverage": None,
        "discarded": report["discarded"],
        "skipped_fragments": report.get("skipped_fragments", legacy.status == "partial" and not report["discarded"]),
        "failed_batches": report.get("failed_batches", 0),
    })]


def _decisions(db, patient):
    decisions = {}
    for run in _reports(db, patient, "context_review", "link_id"):
        decisions.setdefault(run.report["link_id"], run)
    return decisions


def _clinical_value(fact):
    value = {key: val for key, val in fact.value.items() if key not in _REVIEW_METADATA}
    return digest(fact.fact_type, fact.code, fact.negated, value)


class _Evidence:
    def __init__(self, db, patient, links, scope=None):
        documents = (
            text_documents(patient.id)
            .join(SourceFile, SourceFile.id == Document.source_file_id)
            .where(
                Document.data_class == patient.data_class,
                SourceFile.patient_id == patient.id,
                SourceFile.data_class == patient.data_class,
                SourceFile.status == "active",
            )
        )
        ids = {UUID(source["fragment_id"]) for link in links for source in link["sources"]}
        if scope is not None:
            documents = documents.where(Document.id.in_(scope))
        if ids and scope is None:
            documents = documents.where(Document.fragments.any(Fragment.id.in_(ids)))
        docs = db.execute(
            documents.with_only_columns(Document, SourceFile.status_changed_at).execution_options(populate_existing=True)
        )
        self.documents = {doc.id: (doc, changed_at) for doc, changed_at in docs}
        self.fragments = {
            part.id: part
            for part in db.scalars(
                select(Fragment)
                .where(Fragment.id.in_(ids), Fragment.document_id.in_(self.documents))
                .execution_options(populate_existing=True)
            )
            if 0 <= part.start_offset < part.end_offset <= len(self.documents[part.document_id][0].text)
            and part.text == self.documents[part.document_id][0].text[part.start_offset : part.end_offset]
        }
        self.facts = defaultdict(list)
        for fact, source in db.execute(
            select(Fact, FactSource)
            .join(FactSource, FactSource.fact_id == Fact.id)
            .where(
                FactSource.fragment_id.in_(self.fragments),
                Fact.patient_id == patient.id,
                Fact.data_class == patient.data_class,
                Fact.is_current,
                Fact.confirmation_status != "rejected",
            )
            .execution_options(populate_existing=True)
        ):
            part = self.fragments[source.fragment_id]
            doc = self.documents[part.document_id][0]
            if (
                part.start_offset <= source.quote_start < source.quote_end <= part.end_offset
                and doc.text[source.quote_start : source.quote_end] == source.quote
            ):
                self.facts[source.fragment_id].append((fact, source))

    def _facts_at(self, fragment_id, start, end):
        for fact, source in self.facts[fragment_id]:
            left, right = max(start, source.quote_start), min(end, source.quote_end)
            if left >= right:
                continue
            focus = fact.value.get("measurement_position", fact.value.get("term_position"))
            if focus is None or type(focus) is int and left <= focus < right:
                yield fact

    def restore(self, link, scope=None):
        sources = []
        basis = []
        source_revisions = []
        documents = set()
        positions = []
        for pos in link["sources"]:
            part_id = UUID(pos["fragment_id"])
            part = self.fragments.get(part_id)
            if part is None or scope is not None and part.document_id not in scope:
                return None
            doc, changed_at = self.documents[part.document_id]
            start, end = pos["start"], pos["end"]
            if not part.start_offset <= start < end <= part.end_offset:
                return None
            quote = doc.text[start:end]
            if not quote.strip():
                return None
            facts = list(self._facts_at(part_id, start, end))
            position = (str(part_id), start, end)
            fact_ids = sorted({str(fact.id) for fact in facts})
            basis.append((position, doc.id, doc.version, doc.doc_date, doc.doc_type, quote,
                          sorted({_clinical_value(fact) for fact in facts})))
            source_revisions.append((position, changed_at, fact_ids))
            positions.append(position)
            documents.add(doc.id)
            sources.append({
                "fragment_id": str(part_id), "doc_id": str(doc.id), "title": doc.title, "date": doc.doc_date,
                "start": start, "end": end, "quote": quote,
                "before": doc.text[max(start - 120, part.start_offset) : start],
                "after": doc.text[end : min(end + 120, part.end_offset)],
                "fact_ids": fact_ids,
            })
        positions.sort()
        if len(positions) < 2 or any(
            left[0] == right[0] and left[2] > right[1] for left, right in pairwise(positions)
        ):
            return None
        key = digest(link["kind"], positions)
        return key, sources, documents, digest(sorted(basis)), sorted(source_revisions)


def annotate(db, patient, links):
    """Запомнить отпечаток оснований, доступных в момент разбора."""
    if not links:
        return
    evidence = _Evidence(db, patient, links)
    for link in links:
        if restored := evidence.restore(link):
            link["evidence"] = restored[3]


def _current(db, patient):
    results = _results(db, patient)
    if not results:
        return [], None, 0
    scopes = [{UUID(value) for value in report["document_ids"]} for _, report in results]
    evidence = _Evidence(db, patient, (link for _, report in results for link in report["links"]), set().union(*scopes))
    decisions = _decisions(db, patient)
    links = {}
    replaced_scopes = []
    stale = bool(scopes[0].difference(evidence.documents))
    for index, ((run_id, report), scope) in enumerate(zip(results, scopes, strict=True)):
        for link in report["links"]:
            restored = evidence.restore(link, scope)
            if not restored:
                stale |= index == 0
                continue
            key, sources, documents, basis, source_revisions = restored
            if key in links:
                continue
            review = decisions.get(key)
            reviewed = review.report["decision"] if review else None
            if not reviewed and any(documents <= newer for newer in replaced_scopes):
                continue
            decision = reviewed if review and review.report["evidence"] == basis else None
            needs_review = (
                review.report["evidence"] != basis if reviewed else link.get("evidence", basis) != basis
            )
            revision = digest(key, run_id, link["explanation"], basis, source_revisions, review.id if review else None)
            links[key] = ({
                "id": key, "kind": link["kind"], "explanation": link["explanation"], "sources": sources,
                "uncertain": bool(link.get("uncertain")),
                "revision": revision, "decision": decision, "needs_review": needs_review,
            }, basis)
        if report["status"] in {"empty", "ready"} or (
            report.get("coverage") and not report.get("failed_batches")
            and report["coverage"]["eligible"] == report["coverage"]["processed"]
        ):
            # Пройденная целиком область вытесняет прежние предложения только внутри себя.
            replaced_scopes.append(scope)
    latest = results[0][1]
    if stale:
        status = "partial" if links else "stale"
    elif links and latest["status"] in {"failed", "partial"}:
        status = "partial"
    elif links:
        status = "ready"
    else:
        status = latest["status"]
    # Короткие подцепочки того же вида уже видны в полном объяснении.
    # Самостоятельные решения врача при этом остаются доступны.
    positions = {
        key: {(s["fragment_id"], s["start"], s["end"]) for s in item["sources"]}
        for key, (item, _) in links.items()
    }
    visible = [
        pair for key, pair in links.items()
        if key in decisions or not any(
            pair[0]["kind"] == other["kind"] and positions[key] < positions[other_id]
            and other["decision"] != "rejected"
            for other_id, (other, _) in links.items()
        )
    ]
    return visible, {**latest, "status": status}, len(scopes[0])


def current_links(db, patient):
    links, latest, documents = _current(db, patient)
    latest = latest or {}
    return {
        "links": [item for item, _ in links],
        "status": latest.get("status", "none"),
        "documents": documents,
        "coverage": latest.get("coverage"),
        "discarded": latest.get("discarded", 0),
        "skipped_fragments": latest.get("skipped_fragments", False),
        "failed_batches": latest.get("failed_batches", 0),
    }


def decide(db, patient, id, revision, decision, actor):
    lock_patient(db, patient.id)
    links, _, _ = _current(db, patient)
    for item, basis in links:
        if item["id"] == id and item["revision"] == revision:
            break
    else:
        raise Changed("Связь или её основания изменились. Обновите результаты разбора.")
    if decision not in (None, "confirmed", "rejected"):
        raise ValueError("Недопустимое решение")
    now = datetime.now(UTC)
    db.add(IngestionRun(
        patient_id=patient.id, kind="context_review", agent=actor, started_at=now, finished_at=now,
        status="done", report={"link_id": id, "evidence": basis, "decision": decision},
    ))
    return {"ok": True}
