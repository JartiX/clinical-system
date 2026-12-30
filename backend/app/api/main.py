"""Сборка HTTP API, защита ответов и служебные маршруты."""

from fastapi import Depends, FastAPI
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import select

from ..auth.access import Database, access
from ..auth.routes import router as auth_router
from ..extraction.jobs import worker_lifespan
from ..models import VocabularyEntry
from .assistant import router as assistant_router
from .context_links import router as links_router
from .document_rules import router as document_rules_router
from .documents import router as documents_router
from .facts import router as facts_router
from .files import router as files_router
from .guideline_checks import router as check_router
from .guidelines import router as guideline_router
from .hypotheses import router as hypotheses_router
from .instruments import router as instruments_router
from .measurements import router as measurement_router
from .patients import router as patients_router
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
app.include_router(patients_router)
app.include_router(documents_router)
app.include_router(files_router)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/vocabulary")
def vocabulary(session: Database, kind: str | None = None) -> list[dict]:
    q = select(VocabularyEntry).order_by(VocabularyEntry.kind, VocabularyEntry.id)
    if kind:
        q = q.where(VocabularyEntry.kind == kind)
    return [
        {"kind": v.kind, "code": v.code, "label": v.label, "description": v.description}
        for v in session.scalars(q)
    ]
