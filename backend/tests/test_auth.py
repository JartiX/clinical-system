"""Проверка прав через HTTP на отдельной БД с вымышленными картами."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.main import app
from app.auth.access import COOKIE, token_hash
from app.auth.accounts import bootstrap
from app.config import settings
from app.db import get_session
from app.deidentification.masking import digest
from app.extraction.jobs import run_next
from app.models import Account, IngestionRun, LoginSession

PASSWORD = "пароль для теста"
HEADERS = {"X-Requested-With": "XMLHttpRequest"}
USERS = "/api/admin/users"
LOGIN = "/api/auth/login"
ME = "/api/auth/me"
LOGOUT = "/api/auth/logout"
AUDIT = "/api/admin/audit"
GATEWAY = "/api/admin/gateway"


@pytest.fixture
def client(session, engine, monkeypatch):
    bootstrap(session, "admin", PASSWORD)
    session.commit()

    def database():
        with Session(engine, expire_on_commit=False) as db:
            yield db

    monkeypatch.setattr(settings, "extraction_worker", False)
    monkeypatch.setattr(settings, "auth_cookie_secure", False)
    app.dependency_overrides[get_session] = database
    try:
        with TestClient(app, headers=HEADERS) as c:
            yield c
    finally:
        app.dependency_overrides.clear()


def login(client, name="admin", password=PASSWORD):
    result = client.post(LOGIN, json={"login": name, "password": password})
    result.raise_for_status()
    return result


def create(client, role):
    result = client.post(
        USERS, json={"login": role, "role": role, "password": PASSWORD}
    )
    assert result.status_code == 201
    return result.json()["id"]


def test_session_and_csrf(client, session):
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/api/patients").status_code == 401
    with pytest.raises(HTTPException):
        bootstrap(session, "another", PASSWORD)
    session.rollback()
    assert session.scalar(select(Account.password_hash)).startswith("$argon2id$")
    data = {"login": "admin", "password": PASSWORD}
    del client.headers["X-Requested-With"]
    assert client.post(LOGIN, json=data).status_code == 403
    client.headers.update(HEADERS)
    assert (
        client.post(
            LOGIN, json=data, headers={"Sec-Fetch-Site": "cross-site"}
        ).status_code
        == 403
    )
    bad = client.post(LOGIN, json={**data, "role": "doctor"})
    assert bad.status_code == 422 and PASSWORD not in bad.text
    result = login(client)
    cookie = result.headers["set-cookie"].lower()
    assert (
        "httponly" in cookie and "samesite=strict" in cookie and "expires" not in cookie
    )
    assert "no-store" in result.headers["cache-control"]
    token = client.cookies[COOKIE]
    assert session.scalar(select(LoginSession.token_hash)) == token_hash(token) != token
    assert client.get(ME, headers={"X-User-Id": "old"}).status_code == 401
    assert client.get(ME).json()["id"] == result.json()["id"]
    assert client.get(ME).json()["idle_seconds_left"] <= 1800
    assert client.post(LOGOUT).status_code == 204
    client.cookies.set(COOKIE, token, path="/api")
    assert client.get(ME).status_code == 401


def test_idle_timeout_and_password_change(client, session):
    login(client)
    past = datetime.now(UTC) - timedelta(minutes=29)
    session.execute(update(LoginSession).values(last_activity=past))
    session.commit()
    assert client.get(ME).is_success and client.get(USERS).is_success
    assert 0 < client.get(ME).json()["idle_seconds_left"] <= 60
    assert session.scalar(select(LoginSession.last_activity)) == past
    assert client.post("/api/auth/activity").status_code == 204
    assert session.scalar(select(LoginSession.last_activity)) > past
    session.execute(
        update(LoginSession).values(last_activity=past - timedelta(minutes=1))
    )
    session.commit()
    assert client.post("/api/auth/activity").status_code == 401
    assert client.get(ME).status_code == 401
    login(client)
    body = {"current_password": "wrong", "new_password": PASSWORD + "2"}
    assert client.post("/api/auth/password", json=body).status_code == 422
    body["current_password"] = PASSWORD
    assert client.post("/api/auth/password", json=body).status_code == 204
    assert client.get(ME).status_code == 401
    assert (
        client.post(LOGIN, json={"login": "admin", "password": PASSWORD}).status_code
        == 401
    )
    login(client, password=body["new_password"])


def test_admin_revocation_and_last_admin(client):
    admin = login(client).json()["id"]
    for fields in ({"role": "doctor"}, {"active": False}):
        assert client.patch(f"{USERS}/{admin}", json=fields).status_code == 409
    assert client.get("/api/patients").status_code == 403
    doctor = create(client, "doctor")
    duplicate = client.post(
        USERS, json={"role": "expert", "login": "DOCTOR", "password": PASSWORD}
    )
    assert duplicate.status_code == 409
    with TestClient(app, headers=HEADERS) as second:
        for fields in (
            {"role": "expert"},
            {"password": PASSWORD + "2"},
            {"active": False},
        ):
            login(second, "doctor", PASSWORD + "2" if "active" in fields else PASSWORD)
            for url in (USERS, AUDIT, GATEWAY):
                assert second.get(url).status_code == 403
            assert second.post(USERS, json={}).status_code == 403
            assert client.patch(f"{USERS}/{doctor}", json=fields).is_success
            assert second.get(ME).status_code == 401
        assert (
            second.post(
                LOGIN, json={"login": "doctor", "password": PASSWORD + "2"}
            ).status_code
            == 401
        )
    assert PASSWORD not in client.get(AUDIT).text
    assert "hash" not in client.get(USERS).text


def upload(client, code, classification):
    name = "беседа abcdefabcde12345.txt"
    raw = "Бессонница.".encode()
    return client.post(
        f"/api/patients/{code}/files",
        files={"files": (name, raw)},
        data={
            "data_class": classification,
            "privacy_approval": digest(code, [(name, raw)]),
        },
    )


def test_card_boundaries_and_journals(client, session):
    login(client)
    create(client, "doctor")
    create(client, "expert")
    login(client, "doctor")
    code = "HiddenCard"
    path = "/api/patients/" + code
    upload(client, code, "deidentified").raise_for_status()
    assert run_next(session)
    run = session.scalar(select(IngestionRun).where(IngestionRun.kind == "extraction"))
    run.report = {
        **run.report,
        "model_calls": [
            {
                "model": "demo",
                "at": datetime.now(UTC).isoformat(),
                "route": "local",
                "class": "deidentified",
                "elapsed_ms": 14,
                "cost_usd": "0.001",
                "status": "ok",
                "extra": "не показывать",
            }
        ],
    }
    session.commit()
    fact = client.get(path + "/facts").json()["facts"][0]["id"]
    doc = client.get(path + "/documents").json()[0]["id"]
    file = client.get(path + "/files").json()[0]["id"]
    report = f"/api/runs/{run.id}"
    for url in (path + "/facts", path + "/runs", report):
        result = client.get(url)
        assert result.is_success and "model_calls" not in result.text
    assert client.get(path + "/export.ttl").is_success
    login(client, "expert")
    assert client.get("/api/patients").json() == []
    for suffix in (
        "facts",
        "documents",
        "measurements",
        "files",
        "runs",
        "export.ttl",
        "validate",
    ):
        assert client.get(f"{path}/{suffix}").status_code == 404
    assert client.get(report).status_code == 404
    assert client.get(f"/api/documents/{doc}").status_code == 404
    assert (
        client.patch(f"/api/documents/{doc}", json={"doc_date": None}).status_code
        == 404
    )
    assert client.get(f"/api/facts/{fact}/versions").status_code == 404
    for url in (
        path + "/files/check",
        path + "/extract",
        f"/api/facts/{fact}/review",
        *(f"/api/files/{file}/{action}" for action in ("retract", "delete", "restore")),
    ):
        assert client.post(url, json={}).status_code == 404
    assert upload(client, code, "synthetic").status_code == 404
    assert upload(client, "Demo", "deidentified").status_code == 403
    upload(client, "Demo", "synthetic").raise_for_status()
    assert run_next(session)
    session.commit()
    visible = "/api/patients/Demo"
    assert client.get(visible + "/export.ttl").is_success
    item = client.get(visible + "/facts").json()["facts"][0]["id"]
    url = f"/api/facts/{item}/review"
    client.post(
        url, json={"status": "confirmed", "reviewer": "admin"}
    ).raise_for_status()
    assert client.get(visible + "/facts").json()["facts"][0]["reviewer"] == "expert"
    login(client)
    assert client.get(visible + "/facts").status_code == 403
    metrics = client.get(GATEWAY)
    assert metrics.json()[0]["elapsed_ms"] == 14 and "extra" not in metrics.text
    audit = client.get(AUDIT)
    assert code not in audit.text and "Бессонница" not in audit.text
    assert any(
        e["actor"] == "expert" and e["object_id"] == item and e["status"] == 200
        for e in audit.json()
    )
    assert any(
        e["actor"] == "expert" and e["object_id"] == doc and e["status"] == 404
        for e in audit.json()
    )
    first = client.get(AUDIT, params={"limit": 1}).json()[0]
    second = client.get(AUDIT, params={"limit": 1, "cursor": first["id"]}).json()[0]
    assert second["id"] == audit.json()[0]["id"]
    assert client.patch(AUDIT, json={}).status_code == 405
    assert client.delete(GATEWAY).status_code == 405


def test_bad_files_do_not_create_empty_card(client):
    login(client)
    create(client, "doctor")
    login(client, "doctor")
    result = client.post(
        "/api/patients/Bad/files",
        files={"files": ("bad.xlsx", b"broken")},
        data={"data_class": "synthetic"},
    )
    assert result.json()["run_id"] is None
    assert result.json()["report"]["totals"]["files_skipped"] == 1
    assert client.get("/api/patients").json() == []
