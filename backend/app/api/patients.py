"""Список карт, история операций и экспорт графа пациента."""

import uuid

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from sqlalchemy import func, select

from ..auth.access import Database, clinical_report
from ..ingest.destination import aliases_revision
from ..models import Document, IngestionRun, Patient
from ..rdf.export import export_patient, validate_graph
from .patient_lookup import require_patient

router = APIRouter(prefix="/api")


@router.get("/patients")
def patients(session: Database) -> list[dict]:
    cards = select(Patient).order_by(Patient.code)
    if session.info["account"].role == "expert":
        cards = cards.where(Patient.data_class == "synthetic")
    counts = {
        patient_id: (total, review)
        for patient_id, total, review in session.execute(
            select(Document.patient_id, func.count(), func.count().filter(Document.needs_review.is_(True)))
            .where(Document.is_current.is_(True))
            .group_by(Document.patient_id)
        )
    }
    return [
        {
            "code": p.code,
            "data_class": p.data_class,
            "aliases": p.aliases,
            "aliases_revision": aliases_revision(p),
            "documents": counts.get(p.id, (0, 0))[0],
            "needs_review": counts.get(p.id, (0, 0))[1],
        }
        for p in session.scalars(cards)
    ]


def _count(value) -> int | None:
    return len(value) if isinstance(value, list) else value


@router.get("/patients/{code}/runs")
def patient_runs(code: str, session: Database) -> list[dict]:
    patient = require_patient(session, code, include_code=True)
    runs = session.scalars(
        select(IngestionRun).where(IngestionRun.patient_id == patient.id).order_by(IngestionRun.started_at.desc())
    )
    return [
        {
            "id": str(r.id),
            "kind": r.kind,
            "report": clinical_report(r.report) if r.kind in {
                "fact_review", "extraction", "hypothesis", "suggestion", "measurement_review",
                "comparison_review", "comparison_assist", "context_assist",
                "fragment_assist", "fact_assist", "hint_review"
            } else None,
            "agent": r.agent,
            "title": r.report.get("title"),
            "file": r.report.get("file"),
            "reason": r.report.get("reason"),
            "affected_documents": _count(r.report.get("documents", r.report.get("documents_deleted"))),
            "changes": r.report.get("changes"),
            "status": r.status,
            "started_at": r.started_at.isoformat(),
            "totals": r.report.get("totals", {}),
        }
        for r in runs
    ]


@router.get("/runs/{run_id}")
def run_report(run_id: uuid.UUID, session: Database) -> dict:
    run = session.get(IngestionRun, run_id)
    if run is None:
        raise HTTPException(404, "приём не найден")
    return {"id": str(run.id), "status": run.status, "started_at": run.started_at.isoformat(), "report": clinical_report(run.report)}


@router.get("/patients/{code}/export.ttl")
def export_turtle(code: str, session: Database) -> Response:
    require_patient(session, code, include_code=True)
    data = export_patient(session, code).serialize(format="turtle")
    return Response(data, media_type="text/turtle; charset=utf-8")


@router.get("/patients/{code}/validate")
def validate_patient(code: str, session: Database) -> dict:
    require_patient(session, code, include_code=True)
    graph = export_patient(session, code)
    return {"triples": len(graph), **validate_graph(graph)}
