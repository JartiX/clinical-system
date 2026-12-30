"""Публикация новых терминов экспертом и обычный маршрут предложений врача."""

from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from app.extraction.catalog import active_catalog
from app.extraction.term_matching import normalize_candidate
from app.models import (
    AuditEvent,
    TerminologyImport,
    TerminologyProposal,
    TerminologySnapshot,
)

from . import test_auth, test_terminology
from .test_auth import login
from .test_terminology import URL, decide, propose
from .test_terminology_import import DATA, IMPORTS, detail, preview, rollback

client = test_auth.client
doctor = test_terminology.doctor
BODY = {"fact_type": "medication", "label": "Примерол", "code": "N00ZZ10"}


def publish(client, raw, token):
    return client.post(
        IMPORTS + "/publish", data={"token": token, "confirmed": "true"},
        files={"file": ("sample.csv", raw, "text/csv")},
    )


def test_direct_publication_is_expert_only_and_does_not_promote_pending(doctor, session):
    assert doctor.post(URL + "/publish", json=BODY).status_code == 403
    submitted = propose(doctor, **BODY)
    token = preview(doctor)["token"]
    assert publish(doctor, DATA, token).status_code == 403
    login(doctor)
    assert doctor.post(URL + "/publish", json=BODY).status_code == 403
    login(doctor, "expert")
    assert doctor.post(URL + "/publish", json=BODY).status_code == 409
    (row,) = doctor.get(URL).json()["proposals"]
    assert row["status"] == "pending" and row["id"] == submitted["id"]
    assert not session.scalar(select(TerminologySnapshot))
    assert decide(doctor, submitted, "approved").status_code == 200


def test_expert_publishes_article_then_alias_with_version_and_rollback(doctor, session):
    login(doctor, "expert")
    path = URL + "/publish"
    term = doctor.post(path, json=BODY)
    assert term.status_code == 201
    saved = term.json()
    assert saved["created_by"] == saved["reviewed_by"] == "expert"
    assert saved["status"] == "approved" and saved["reviewed_at"]
    alias = {**BODY, "alias": "Примерид"}
    entry = doctor.post(path, json=alias)
    assert entry.status_code == 201
    assert entry.json()["target_id"] == saved["id"]
    assert doctor.post(path, json=alias).status_code == 409
    with active_catalog(session):
        assert normalize_candidate("medication", alias["alias"]) == ("N00ZZ10", BODY["label"])
    assert [r.action for r in session.scalars(select(TerminologySnapshot).order_by(TerminologySnapshot.number))] == [
        "baseline", "approve", "approve",
    ]
    assert len(session.scalars(select(AuditEvent).filter_by(action="terminology.approved")).all()) == 2
    assert decide(doctor, saved, "revoked", version=1).status_code == 409
    assert decide(doctor, saved, "revoked", version=saved["version"]).status_code == 200
    assert {row["status"] for row in doctor.get(URL).json()["proposals"]} == {"revoked"}
    with active_catalog(session):
        assert normalize_candidate("medication", alias["alias"]) == (None, alias["alias"])


def test_invalid_publication_never_leaves_a_pending_row_or_snapshot(doctor, session):
    login(doctor, "expert")
    for data in (
        {"label": "Пример состояния", "fact_type": "diagnosis"},
        {**BODY, "code": "INVALID"}, {**BODY, "label": "номер карты"},
        {**BODY, "status": "approved"},
    ):
        assert doctor.post(URL + "/publish", json=data).status_code == 422
    raw = DATA + "diagnosis;Учебное состояние;;;\n"
    assert publish(doctor, raw, preview(doctor, raw)["token"]).status_code == 422
    for model in (TerminologyProposal, TerminologySnapshot, TerminologyImport):
        assert not session.scalar(select(model))


def test_csv_direct_publication_is_atomic_and_replay_safe(doctor, session):
    login(doctor, "expert")
    raw = DATA + "diagnosis;Учебное состояние;Z03.8;;\n"
    token = preview(doctor, raw)["token"]
    created = publish(doctor, raw, token)
    assert created.status_code == 201, created.text
    result = detail(doctor, created.json())
    assert result["counts"]["approved"] == 5 and not result["counts"]["pending"]
    assert all(r["reviewed_by"] == "expert" for r in result["rows"])
    assert len(session.scalars(select(TerminologySnapshot)).all()) == 2
    assert publish(doctor, raw, token).json()["id"] == result["id"]
    assert rollback(doctor, result).status_code == 200
    assert publish(doctor, raw, token).json()["counts"]["revoked"] == 5
    assert len(session.scalars(select(TerminologySnapshot)).all()) == 3


def test_stale_preview_of_expert_cannot_publish_new_rows(doctor):
    login(doctor, "expert")
    token = preview(doctor)["token"]
    assert doctor.post(URL + "/publish", json=BODY).status_code == 201
    assert publish(doctor, DATA, token).status_code == 409
    assert not doctor.get(IMPORTS).json()


def test_simultaneous_publication_preserves_single_version(doctor, session):
    login(doctor, "expert")
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _: doctor.post(URL + "/publish", json=BODY).status_code, range(2)))
    assert sorted(statuses) == [201, 409]
    assert len(session.scalars(select(TerminologyProposal)).all()) == 1
    assert len(session.scalars(select(TerminologySnapshot)).all()) == 2
