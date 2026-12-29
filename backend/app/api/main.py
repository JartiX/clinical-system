"""HTTP API поверх хранилища: пациенты, документы, измерения, приём файлов, выгрузка."""

import uuid
import zipfile
from datetime import date
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..auth.access import access, clinical_report
from ..auth.routes import router as auth_router
from ..content import ContentError, get_content
from ..db import get_session
from ..deidentification.masking import verify_package
from ..documents import EditError, edit_document
from ..extraction.jobs import worker_lifespan
from ..files import FileActionError, delete_file, list_files, restore_file, retract_file
from ..ingest.pipeline import (
    IncomingFile,
    IngestError,
    UploadChanged,
    aliases_revision,
    find_name_conflicts,
    ingest_files,
    upload_revision,
)
from ..ingest.questionnaires import confirmation_issue, table_names
from ..models import Document, Fact, Fragment, IngestionRun, Patient, VocabularyEntry
from ..rdf.export import export_patient, validate_graph
from .assistant import router as assistant_router
from .context_links import router as links_router
from .document_rules import router as document_rules_router
from .facts import router as facts_router
from .guideline_checks import router as check_router
from .guidelines import router as guideline_router
from .hypotheses import router as hypotheses_router
from .instruments import router as instruments_router
from .measurements import router as measurement_router
from .reference_data import router as reference_data_router
from .repetitions import router as repetitions_router
from .suggestions import router as suggestions_router
from .terminology import router as terminology_router
from .terminology_imports import router as terminology_imports_router
from .terminology_snapshots import router as terminology_snapshots_router

# документация под /api, чтобы открываться через прокси веб-интерфейса
app = FastAPI(
    dependencies=[Depends(access, scope="function")],
    lifespan=worker_lifespan,
    title="Система поддержки клинического рассуждения",
    version="0.1.0",
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)


@app.middleware("http")
async def private_response(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Стандартный ответ проверки содержит исходные поля, в том числе пароли.
    if request.url.path.startswith(("/api/auth/", "/api/admin/")):
        return JSONResponse(status_code=422, content={"detail": "Проверьте поля и роль пользователя"})
    if request.url.path.startswith("/api/terminology"):
        return JSONResponse(status_code=422, content={"detail": "Проверьте поля словаря"})
    if request.url.path.startswith("/api/guidelines/"):
        return JSONResponse(status_code=422, content={"detail": "Проверьте поля рекомендации, источник и версию."})
    if request.url.path.startswith("/api/instruments"):
        return JSONResponse(status_code=422, content={"detail": "Проверьте код, название, количество и длину пунктов, варианты и баллы опросника."})
    if "/assistant/" in request.url.path or request.url.path.endswith("/assist"):
        return JSONResponse(status_code=422, content={"detail": "Проверьте выделение, состав данных и подтверждение."})
    return await request_validation_exception_handler(request, exc)


app.include_router(auth_router)
app.include_router(assistant_router)
SessionDep = Annotated[Session, Depends(get_session)]
app.include_router(facts_router)
app.include_router(check_router)
app.include_router(guideline_router)
app.include_router(hypotheses_router)
app.include_router(instruments_router)
app.include_router(measurement_router)
app.include_router(reference_data_router)
app.include_router(document_rules_router)
app.include_router(repetitions_router)
app.include_router(suggestions_router)
app.include_router(terminology_imports_router)
app.include_router(terminology_snapshots_router)
app.include_router(terminology_router)
app.include_router(links_router)


def _patient(session: Session, code: str) -> Patient:
    patient = session.scalar(select(Patient).where(Patient.code == code))
    if patient is None:
        raise HTTPException(404, f"пациент {code} не найден")
    return patient


def _labels(session: Session) -> dict[tuple[str, str], str]:
    return {(v.kind, v.code): v.label for v in session.scalars(select(VocabularyEntry))}


def _doc_summary(doc: Document, labels: dict, fragments: int | None = None) -> dict:
    return {
        "id": str(doc.id),
        "title": doc.title,
        "doc_type": doc.doc_type,
        "doc_type_label": labels.get(("document_type", doc.doc_type), doc.doc_type),
        "specialty": doc.author_specialty,
        "specialty_label": labels.get(("specialty", doc.author_specialty or ""), doc.author_specialty),
        "doc_date": doc.doc_date.isoformat() if doc.doc_date else None,
        "doc_date_precision": doc.doc_date_precision,
        "date_source": doc.date_source,
        "needs_review": doc.needs_review,
        "review_notes": doc.review_notes,
        "version": doc.version,
        "is_current": doc.is_current,
        "data_class": doc.data_class,
        "file_name": doc.source_file.file_name,
        "source_file_id": str(doc.source_file_id),
        "source_file_status": doc.source_file.status,
        "fragments": fragments,
    }


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/vocabulary")
def vocabulary(session: SessionDep, kind: str | None = None) -> list[dict]:
    q = select(VocabularyEntry).order_by(VocabularyEntry.kind, VocabularyEntry.id)
    if kind:
        q = q.where(VocabularyEntry.kind == kind)
    return [
        {"kind": v.kind, "code": v.code, "label": v.label, "description": v.description}
        for v in session.scalars(q)
    ]


@app.get("/api/patients")
def patients(session: SessionDep) -> list[dict]:
    cards = select(Patient).order_by(Patient.code)
    if session.info["account"].role == "expert":
        cards = cards.where(Patient.data_class == "synthetic")
    counts = dict(
        session.execute(
            select(Document.patient_id, func.count())
            .where(Document.is_current.is_(True))
            .group_by(Document.patient_id)
        ).all()
    )
    review = dict(
        session.execute(
            select(Document.patient_id, func.count())
            .where(Document.is_current.is_(True), Document.needs_review.is_(True))
            .group_by(Document.patient_id)
        ).all()
    )
    return [
        {
            "code": p.code,
            "data_class": p.data_class,
            "aliases": p.aliases,
            "aliases_revision": aliases_revision(p),
            "documents": counts.get(p.id, 0),
            "needs_review": review.get(p.id, 0),
        }
        for p in session.scalars(cards)
    ]


@app.get("/api/patients/{code}/documents")
def patient_documents(code: str, session: SessionDep) -> list[dict]:
    patient = _patient(session, code)
    labels = _labels(session)
    fragment_counts = dict(
        session.execute(
            select(Fragment.document_id, func.count())
            .join(Document, Document.id == Fragment.document_id)
            .where(Document.patient_id == patient.id, Document.is_current.is_(True))
            .group_by(Fragment.document_id)
        ).all()
    )
    docs = session.scalars(
        select(Document)
        .where(Document.patient_id == patient.id, Document.is_current.is_(True))
        .options(selectinload(Document.source_file))
        .order_by(Document.doc_date.asc().nulls_last(), Document.title)
    ).all()
    return [_doc_summary(d, labels, fragment_counts.get(d.id, 0)) for d in docs]


@app.get("/api/documents/{doc_id}")
def document(doc_id: uuid.UUID, session: SessionDep, patient_code: str | None = None) -> dict:
    doc = session.scalar(
        select(Document)
        .where(Document.id == doc_id)
        .options(selectinload(Document.fragments), selectinload(Document.source_file))
    )
    if doc is None or (patient_code is not None and doc.patient.code != patient_code):
        raise HTTPException(404, "документ не найден")
    labels = _labels(session)
    versions = session.execute(
        select(Document.id, Document.version, Document.created_at, Document.is_current)
        .where(Document.patient_id == doc.patient_id, Document.logical_key == doc.logical_key)
        .order_by(Document.version)
    ).all()
    return {
        **_doc_summary(doc, labels, len(doc.fragments)),
        "text": doc.text,
        "source_start": doc.source_start,
        "source_end": doc.source_end,
        "fragments": [
            {
                "id": str(f.id),
                "ordinal": f.ordinal,
                "kind": f.kind,
                "start": f.start_offset,
                "end": f.end_offset,
                "attributes": f.attributes,
            }
            for f in doc.fragments
        ],
        "versions": [
            {"id": str(v.id), "version": v.version, "created_at": v.created_at.isoformat(), "is_current": v.is_current}
            for v in versions
        ],
    }


@app.get("/api/patients/{code}/measurements")
def patient_measurements(code: str, session: SessionDep) -> list[dict]:
    from ..instruments import scoring_key

    def eligible(fact, issue):
        instrument, _ = scoring_key(fact.value, session)
        return bool(
            instrument and instrument.loinc_total and instrument.loinc_total == fact.code
            and fact.confirmation_status == "confirmed" and not issue
        )

    patient = _patient(session, code)
    facts = session.scalars(
        select(Fact)
        .where(
            Fact.patient_id == patient.id,
            Fact.is_current.is_(True),
            Fact.fact_type == "measurement",
            Fact.value.has_key("instrument"),
        )
        .options(selectinload(Fact.sources))
        .order_by(Fact.occurred_start)
    ).all()
    fragment_docs = dict(
        session.execute(
            select(Fragment.id, Fragment.document_id).where(
                Fragment.id.in_([s.fragment_id for f in facts for s in f.sources])
            )
        ).all()
    )
    result = []
    for f in facts:
        issue = confirmation_issue(f.value, session)
        result.append({
            "id": str(f.id),
            "version": f.version,
            "can_confirm": issue is None,
            "confirmation_issue": issue,
            "model_eligible": eligible(f, issue),
            "instrument_version": f.value.get("instrument_version", 1),
            "code": f.code,
            "date": f.occurred_start.isoformat() if f.occurred_start else None,
            "epistemic_status": f.epistemic_status,
            "confirmation_status": f.confirmation_status,
            "value": f.value,
            "sources": [
                {
                    "fragment_id": str(s.fragment_id),
                    "document_id": str(fragment_docs.get(s.fragment_id)),
                    "quote_start": s.quote_start,
                    "quote_end": s.quote_end,
                }
                for s in f.sources
            ],
        })
    return result


class FileFingerprint(BaseModel):
    name: str
    sha256: str


class FilesCheck(BaseModel):
    files: list[FileFingerprint]
    expected_existing: bool | None = None


@app.post("/api/patients/{code}/files/check")
def check_files(code: str, body: FilesCheck, session: SessionDep) -> dict:
    """Перед загрузкой: какие файлы совпадают по имени с уже загруженными, но отличаются содержимым."""
    patient_id = session.scalar(select(Patient.id).where(Patient.code == code).with_for_update())
    if body.expected_existing is not None and body.expected_existing != (patient_id is not None):
        raise HTTPException(409, "Список карт изменился. Проверьте код пациента и назначение файлов.")
    files = [(f.name, f.sha256) for f in body.files]
    return {"conflicts": find_name_conflicts(session, code, files), "revision": upload_revision(session, code, files)}


@app.post("/api/tables/names")
def table_names_preview(
    files: Annotated[list[UploadFile], File(description="файлы для загрузки; учитываются только таблицы опросников")],
    data_class: Annotated[str, Form()],
) -> dict:
    """Перед загрузкой: имена из колонки имени в таблицах, чтобы выбрать пациента, не открывая таблицу."""
    if data_class != "synthetic":
        raise HTTPException(422, "Предпросмотр имён разрешён только для синтетических таблиц")
    content = get_content()
    result = []
    for f in files:
        name = f.filename or "без_имени"
        rule = content.match_file(name)
        if rule is None or rule.splitter != "table":
            continue
        entry = {"file": name, "has_name_column": False, "names": [], "unnamed_rows": 0, "error": None}
        try:
            found = table_names(name, f.file.read(), content)
        except (ValueError, OSError, KeyError, zipfile.BadZipFile) as e:  # битая таблица — только предупреждение
            entry["error"] = f"не удалось прочитать таблицу: {e}"
        else:
            entry |= {
                "has_name_column": found.has_name_column,
                "names": [{"name": n, "rows": c} for n, c in found.names],
                "unnamed_rows": found.unnamed_rows,
            }
        result.append(entry)
    return {"tables": result}


@app.post("/api/patients/{code}/files")
def upload_files(
    code: str,
    session: SessionDep,
    files: Annotated[list[UploadFile], File(description="файлы пациента")],
    data_class: Annotated[str, Form()],
    expected_existing: Annotated[bool | None, Form()] = None,
    checked_revision: Annotated[str | None, Form(pattern="^[a-f0-9]{64}$")] = None,
    expected_aliases: Annotated[str | None, Form(pattern="^[a-f0-9]{64}$")] = None,
    privacy_approval: Annotated[str | None, Form()] = None,
    aliases: Annotated[list[str] | None, Form(description="имена пациента в опросниках, по одному в поле")] = None,
    separate: Annotated[list[str] | None, Form(description="файлы, которые сохранить отдельно при совпадении имени")] = None,
) -> dict:
    if data_class not in {"synthetic", "deidentified"}:
        raise HTTPException(422, "Обработайте персональные данные локально до загрузки")
    if session.info["account"].role == "expert" and data_class != "synthetic":
        raise HTTPException(403, "Эксперту доступны только синтетические данные")
    incoming = [IncomingFile(f.filename or "без_имени", f.file.read()) for f in files]
    if len({item.name for item in incoming}) != len(incoming):
        raise HTTPException(422, "В одной загрузке имена файлов должны различаться. Загрузите их по очереди.")
    if data_class == "deidentified":
        if not privacy_approval or aliases or separate:
            raise HTTPException(422, "Нужен подтверждённый пакет без дополнительных имён")
        try:
            verify_package(code, [(f.name, f.data) for f in incoming], privacy_approval)
        except ValueError as exc:
            raise HTTPException(422, "Пакет не прошёл проверку. Подготовьте его заново.") from exc
    try:
        run = ingest_files(
            session,
            code,
            incoming,
            data_class=data_class,
            aliases=[a.strip() for a in (aliases or []) if a.strip()],
            agent=session.info["actor"],
            content=get_content(),
            separate=set(separate or ()),
            background=True,
            expected_existing=expected_existing,
            checked_revision=checked_revision,
            expected_aliases=expected_aliases,
        )
    except UploadChanged as e:
        session.rollback()
        raise HTTPException(409, str(e)) from e
    except (IngestError, ContentError) as e:
        session.rollback()
        raise HTTPException(422, str(e)) from e
    if run.id is None:
        return {"run_id": None, "report": clinical_report(run.report)}
    session.info["object_id"] = run.patient_id
    if privacy_approval and data_class == "deidentified":
        run.report = {**run.report, "privacy_approved": True}
    session.flush()
    return {"run_id": str(run.id), "report": clinical_report(run.report)}


def _count(value) -> int | None:
    return len(value) if isinstance(value, list) else value


@app.get("/api/patients/{code}/runs")
def patient_runs(code: str, session: SessionDep) -> list[dict]:
    patient = _patient(session, code)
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


@app.get("/api/runs/{run_id}")
def run_report(run_id: uuid.UUID, session: SessionDep) -> dict:
    run = session.get(IngestionRun, run_id)
    if run is None:
        raise HTTPException(404, "приём не найден")
    return {"id": str(run.id), "status": run.status, "started_at": run.started_at.isoformat(), "report": clinical_report(run.report)}


@app.get("/api/patients/{code}/export.ttl")
def export_turtle(code: str, session: SessionDep) -> Response:
    _patient(session, code)
    data = export_patient(session, code).serialize(format="turtle")
    return Response(data, media_type="text/turtle; charset=utf-8")


@app.get("/api/patients/{code}/validate")
def validate_patient(code: str, session: SessionDep) -> dict:
    _patient(session, code)
    graph = export_patient(session, code)
    return {"triples": len(graph), **validate_graph(graph)}


class DocumentPatch(BaseModel):
    """Поля, которые можно поправить вручную; не переданные поля не меняются."""

    doc_date: date | None = None
    doc_type: str | None = None
    specialty: str | None = None


@app.patch("/api/documents/{doc_id}")
def patch_document(doc_id: uuid.UUID, patch: DocumentPatch, session: SessionDep) -> dict:
    changes = patch.model_dump(exclude_unset=True)
    if "doc_type" in changes and changes["doc_type"] is None:
        raise HTTPException(422, "вид документа не может быть пустым")
    try:
        doc = edit_document(session, doc_id, changes, agent=session.info["actor"], content=get_content())
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except EditError as e:
        session.rollback()
        raise HTTPException(422, str(e)) from e
    session.flush()
    return document(doc.id, session)


@app.get("/api/patients/{code}/files")
def patient_files(code: str, session: SessionDep) -> list[dict]:
    try:
        return list_files(session, code)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


class RetractBody(BaseModel):
    reason: str


class DeleteBody(BaseModel):
    reason: str
    confirm_name: str


def _file_action(session: Session, action):
    try:
        result = action()
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except FileActionError as e:
        session.rollback()
        raise HTTPException(422, str(e)) from e
    session.flush()
    return result


@app.post("/api/files/{file_id}/retract")
def retract(file_id: uuid.UUID, body: RetractBody, session: SessionDep) -> dict:
    sf = _file_action(session, lambda: retract_file(session, file_id, body.reason, agent=session.info["actor"]))
    return {"id": str(sf.id), "status": sf.status}


@app.post("/api/files/{file_id}/restore")
def restore(file_id: uuid.UUID, session: SessionDep) -> dict:
    sf = _file_action(session, lambda: restore_file(session, file_id, agent=session.info["actor"]))
    return {"id": str(sf.id), "status": sf.status}


@app.post("/api/files/{file_id}/delete")
def remove(file_id: uuid.UUID, body: DeleteBody, session: SessionDep) -> dict:
    return _file_action(session, lambda: delete_file(session, file_id, body.reason, body.confirm_name, agent=session.info["actor"]))
