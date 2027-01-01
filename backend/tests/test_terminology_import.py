"""Обмен клиническими терминами на синтетических данных."""

import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.extraction.catalog import Term, active_catalog, base_terms
from app.extraction.term_matching import normalize_candidate
from app.models import AuditEvent
from app.terminology.exchange import LIMIT, MAX_ROWS, Planner, export_parts, parse

from . import test_auth, test_terminology
from .test_auth import login
from .test_terminology import URL, decide, propose

client = test_auth.client
doctor = test_terminology.doctor
IMPORTS = URL + "/imports"
DATA = """тип;название;код;единица;синоним
Симптом;Ощущение покачивания;;;Чувство качки
symptom;Ощущение покачивания;;;
measurement;Индекс активности;;%;
symptom;Тремор;tremor;;
событие;Смена места работы;;;
event;Смена  места работы;;;
"""
ADMIN = "/api/admin/terminology"


def send(c, raw=DATA, token=None, edits=None, **fields):
    data = {"edits": json.dumps(edits or {})}
    if token:
        data.update(token=token, confirmed="true")
    return c.post(
        IMPORTS + ("" if token else "/preview"),
        data={**data, **fields},
        files={"file": ("test.csv", raw, "text/csv")},
    )


def preview(c, raw=DATA, edits=None):
    response = send(c, raw, edits=edits)
    response.raise_for_status()
    return response.json()


def load(c, raw=DATA, edits=None):
    token = preview(c, raw, edits)["token"]
    response = send(c, raw, token, edits)
    assert response.status_code == 201, response.text
    return detail(c, response.json())


def detail(c, batch):
    r = c.get(IMPORTS + "/" + batch["id"])
    r.raise_for_status()
    return r.json()


def moderate(c, batch, ids=None, status="approved", codes=None):
    return c.post(
        IMPORTS + "/" + batch["id"] + "/decision",
        json={
            "revision": batch["revision"],
            "ids": [row["id"] for row in batch["rows"]] if ids is None else ids,
            "status": status,
            "codes": codes or {},
        },
    )


def rollback(c, batch):
    return c.post(IMPORTS + "/" + batch["id"] + "/rollback", json={"revision": batch["revision"]})


def edit(c, row, label, **params):
    return c.post(f"{URL}/{row['id']}/edit", json={"version": row["version"], "label": label, **params})


def versions(c, row):
    return c.get(f"{URL}/{row['id']}/versions").json()


@pytest.mark.parametrize(("sep", "enc"), [("\t", "cp1251"), (",", "utf-8-sig"), (";", "utf-8")])
def test_preview_is_read_only_and_accepts_tables(doctor, sep, enc):
    data = DATA.replace(";", sep).encode(enc)
    rows = preview(doctor, data)["rows"]
    assert [r["status"] for r in rows] == ["new", "new", "new", "duplicate", "new", "duplicate"]
    assert [r["line"] for r in rows] == [2, 3, 4, 5, 6, 7]
    assert doctor.get(IMPORTS).json() == [] and doctor.get(URL).json()["proposals"] == []
    assert (
        doctor.get(URL + "/template.csv").content.decode("utf-8-sig") == "fact_type;label;code;unit;alias\r\n"
    )


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\xef\xbb\xbf\xff",
        b"fact_type,label\n\x00",
        b"a" * (LIMIT + 1),
        b"fact_type,label",
        b"fact_type,label\n" + b"event,Demo\n" * (MAX_ROWS + 1),
        b'fact_type,label\nevent,"unclosed',
        b"fact_type,label,label\nevent,Demo,Demo",
        b"fact_type,label,quote\nevent,Demo,Demo",
    ],
    ids=lambda data: f"bytes-{len(data)}",
)
def test_reject_damaged_or_ambiguous_documents(raw):
    with pytest.raises(HTTPException) as exc:
        parse(raw, "{}")
    assert exc.value.status_code in {422, 413}


def test_corrections_exclusions_and_privacy(doctor, session):
    raw = 'тип,название,единица\nизмерение,Индекс активности,неверно\nсимптом,"Иванов Иван Иванович",\nсобытие,=команда,\n\nсобытие,Смена места работы,лишнее,поле'
    p = preview(doctor, raw)
    assert "Иванов" not in str(p) and "=команда" not in str(p)
    assert {r["status"] for r in p["rows"]} == {"invalid"}
    assert send(doctor, raw, p["token"]).status_code == 422
    assert doctor.get(IMPORTS).json() == []
    edits = {
        "2": {
            "fact_type": "measurement",
            "label": "Индекс активности",
            "unit": "%",
            "code": None,
            "alias": None,
        },
        "3": None,
        "4": None,
        "6": None,
    }
    assert send(doctor, raw, edits={"5": None}).status_code == 422
    assert send(doctor, raw, edits={"1": {}}).status_code == 422
    batch = load(doctor, raw, edits)
    assert batch["excluded"] == [3, 4, 6] and batch["rows"][0]["unit"] == "%"
    assert len(batch["rows"]) == 1 and "Иванов" not in str(batch)
    assert not any("Иванов" in action for action in session.scalars(select(AuditEvent.action)))


def test_preview_guard_conflicts_and_duplicate_codes(doctor):
    raw = """fact_type;label;code;unit;alias
event;Новая запись;local:one;;
event;Другой вариант;local:one;;
measurement;Рост;8302-2;кг;
event;отменил сертралин;;;
event;Демоощущение;;;
symptom;Новое демоощущение;;;
symptom;Тремор;local:other;;
symptom;Другое понятие;;;Нет исходного
event;Демонстрация;;;
event;Демонстрация;local:other;;
"""
    p = preview(doctor, raw)
    assert [row["status"] for row in p["rows"]] == ["conflict"] * 4 + ["new"] + ["conflict"] * 5
    assert send(doctor, raw, p["token"]).status_code == 422
    assert doctor.get(IMPORTS).json() == []


def test_bind_to_content_account_state_and_repeat_after_timeout(doctor):
    t = preview(doctor)["token"]
    assert send(doctor, DATA, t, confirmed="false").status_code == 422
    assert send(doctor, DATA + "\n", t).status_code == 409
    assert send(doctor, DATA, t, {"2": None}).status_code == 409
    login(doctor, "expert")
    assert send(doctor, DATA, t).status_code == 409
    login(doctor, "doctor")
    propose(doctor, fact_type="event", label="Перемена климата")
    assert send(doctor, DATA, t).status_code == 409
    new = preview(doctor)["token"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: send(doctor, DATA, new), range(2)))
    assert all(r.status_code == 201 for r in results)
    assert results[0].json()["id"] == results[1].json()["id"]
    assert len(doctor.get(IMPORTS).json()) == 1
    assert all(row["status"] == "duplicate" for row in preview(doctor)["rows"])
    login(doctor, "expert")
    rollback(doctor, results[0].json()).raise_for_status()
    login(doctor, "doctor")
    assert send(doctor, DATA, new).json()["rolled_back_at"]
    assert len(doctor.get(IMPORTS).json()) == 1


def test_permissions_and_technical_backup(doctor):
    batch = load(doctor)
    row = batch["rows"][1]
    assert moderate(doctor, batch).status_code == 403 and rollback(doctor, batch).status_code == 403
    assert doctor.get(ADMIN).status_code == 403
    original = doctor.get(URL + "/export.csv").content
    assert "покачивания" not in original.decode("utf-8-sig")
    login(doctor, "expert")
    assert doctor.get(ADMIN + "/export.csv").status_code == 403
    assert decide(doctor, row, "approved").status_code == 409
    assert moderate(doctor, batch, [str(uuid4())]).status_code == 409
    assert moderate(doctor, batch, [row["id"], row["id"]]).status_code == 409
    login(doctor)
    assert doctor.get(ADMIN + "/export.csv").content == original
    assert doctor.get(ADMIN).json() == {"terms": len(base_terms()), "aliases": 0, "pending": 4, "imports": 1}
    for path in (
        URL,
        URL + "/template.csv",
        IMPORTS,
        IMPORTS + "/" + batch["id"],
        f"{URL}/{row['id']}/versions",
    ):
        assert doctor.get(path).status_code == 403
    assert send(doctor).status_code == 403
    assert edit(doctor, row, "Другое название").status_code == 403
    assert moderate(doctor, batch).status_code == 403 and rollback(doctor, batch).status_code == 403


def test_edit_stale_review_and_archiving(doctor):
    batch = load(doctor)
    row = batch["rows"][2]
    edited = edit(doctor, row, "Индекс дневной активности").json()
    assert edited["version"] == 2 and edited["unit"] == "%"
    assert edit(doctor, row, "Другое название").status_code == 409
    login(doctor, "expert")
    assert moderate(doctor, batch).status_code == 409
    updated = edit(doctor, edited, "Индекс ночной активности").json()
    login(doctor, "doctor")
    assert edit(doctor, updated, "Другое название").status_code == 403
    assert [r["version"] for r in versions(doctor, row)] == [3, 2, 1]
    login(doctor, "expert")
    batch = detail(doctor, batch)
    partial = moderate(doctor, batch, [row["id"]]).json()
    assert partial["counts"]["approved"] == 1
    assert rollback(doctor, batch).status_code == 409
    result = rollback(doctor, partial).json()
    assert result["counts"]["rejected"] == 3 and result["counts"]["revoked"] == 1
    assert rollback(doctor, result).status_code == 409
    assert edit(doctor, result["rows"][2], "Другой индекс").status_code == 409
    assert len(versions(doctor, row)) == 5


def test_code_confirmation_and_atomic_moderation(doctor):
    batch = load(
        doctor,
        "тип,название,синоним\nдиагноз,Мигрень с аурой,\nдиагноз,Мигрень с аурой,Демоаура\nдиагноз,Мигрень без ауры,",
    )
    a, alias, c = [e["id"] for e in batch["rows"]]
    login(doctor, "expert")
    assert moderate(doctor, batch, [a], "rejected").status_code == 409
    assert moderate(doctor, batch, [alias]).status_code == 409
    assert moderate(doctor, batch).status_code == 422
    for bad, status in [("local:unsafe", 422), ("F41.1", 409), ("G43.1", 409)]:
        assert moderate(doctor, batch, codes={a: "G43.1", c: bad}).status_code == status
        assert detail(doctor, batch) == batch
    partial = moderate(doctor, batch, [a], codes={a: "G43.1"}).json()
    assert partial["rows"][1]["code"] == "G43.1" and partial["rows"][1]["status"] == "pending"
    updated = moderate(doctor, partial, [alias]).json()
    rejected = moderate(doctor, updated, [c], "rejected").json()
    assert rejected["counts"]["approved"] == 2 and rejected["counts"]["rejected"] == 1


def test_export_rename_restore_and_external_dependency(doctor, session):
    batch = load(doctor)
    assert batch["duplicates"] == [5, 7]
    login(doctor, "expert")
    result = moderate(doctor, batch)
    result.raise_for_status()
    published = result.json()
    alias, term = published["rows"][:2]
    assert alias["version"] == term["version"] == 2
    new_label = "Ощущение покачивания при ходьбе"
    assert edit(doctor, term, new_label, code="local:other").status_code == 422
    assert edit(doctor, term, alias["alias"]).status_code == 409
    changed = edit(doctor, term, new_label).json()
    assert changed["version"] == 3 and changed["code"] == term["code"]
    assert decide(doctor, term, "revoked", version=2).status_code == 409
    with active_catalog(session):
        assert normalize_candidate("symptom", alias["alias"]) == (term["code"], new_label)
    assert [r["label"] for r in versions(doctor, alias)] == [new_label, term["label"], term["label"]]
    raw = doctor.get(URL + "/export.csv").content
    assert all(r["status"] == "duplicate" for r in preview(doctor, raw)["rows"])
    lines, _ = parse(raw, "{}")
    Planner([]).prepare(lines)
    assert sum(line.status == "new" for line in lines) == 4
    assert sum(line.status == "duplicate" for line in lines) == len(base_terms())
    assert any(
        line.entry and line.entry.label == new_label and line.entry.code == term["code"] for line in lines
    )
    assert doctor.post(URL, json={"fact_type": "symptom", "label": term["label"]}).status_code == 409
    login(doctor, "doctor")
    assert edit(doctor, changed, "Другое название").status_code == 403
    external = propose(
        doctor, fact_type="symptom", label=new_label, code=term["code"], alias="Покачивание на ходу"
    )
    login(doctor, "expert")
    current = detail(doctor, published)
    assert current["blockers"] == 1 and rollback(doctor, current).status_code == 409
    decide(doctor, external, "approved").raise_for_status()
    assert rollback(doctor, current).status_code == 409
    decide(doctor, external, "revoked").raise_for_status()
    rollback(doctor, current).raise_for_status()
    with active_catalog(session):
        assert normalize_candidate("symptom", alias["alias"]) == (None, alias["alias"])
    assert len(versions(doctor, changed)) == 4
    assert all(not t["extension"] for t in doctor.get(URL).json()["terms"])


def test_cross_type_overlap_is_independent_of_order_and_entry_point(doctor):
    batch = load(doctor, "тип,название\nсимптом,Дневное ощущение качания")
    login(doctor, "expert")
    moderate(doctor, batch).raise_for_status()
    for word in ("ощущение качания", "Новое дневное ощущение качания"):
        assert preview(doctor, "тип,название\nсобытие," + word)["rows"][0]["status"] == "conflict"
        assert doctor.post(URL, json={"fact_type": "event", "label": word}).status_code == 409
    second = load(doctor, "тип,название\nсобытие,Вечерняя прогулка")
    approved = moderate(doctor, second).json()["rows"][0]
    assert edit(doctor, approved, "Ощущение качания").status_code == 409
    lines, _ = parse(doctor.get(URL + "/export.csv").content, "{}")
    Planner([]).prepare(lines)
    assert sum(line.status == "new" for line in lines) == 2
    assert all(line.status in {"new", "duplicate"} for line in lines)


def test_same_icd_in_different_alphabets(doctor):
    p = preview(
        doctor,
        "тип;название;код;синоним\nдиагноз;Демотермин;Ф43.7;\nдиагноз;Демотермин;Ф43.7;Демосиноним\nдиагноз;Паническое расстройство;Ф41.0;Другая формулировка",
    )
    assert [r["status"] for r in p["rows"]] == ["new"] * 3
    assert [r["code"] for r in p["rows"]] == ["F43.7", "F43.7", "F41.0"]


def test_automatic_link_update_is_not_expert_edit(doctor):
    batch = load(doctor)
    login(doctor, "expert")
    changed = moderate(doctor, batch, [batch["rows"][1]["id"]]).json()
    alias = changed["rows"][0]
    assert alias["status"] == "pending" and alias["updated_by"] == "expert" and not alias["edited_by"]
    login(doctor, "doctor")
    edit(doctor, alias, "Вариант формулировки").raise_for_status()
    login(doctor, "expert")
    row = detail(doctor, batch)["rows"][0]
    assert row["edited_by"] == "doctor"
    expert = edit(doctor, row, "Проверенная формулировка").json()
    login(doctor, "doctor")
    assert edit(doctor, expert, "Другая формулировка").status_code == 403


def test_split_large_dictionary_with_related_aliases():
    catalog = [
        *base_terms(),
        Term(
            "symptom",
            "local:demo",
            "Тестовый симптом",
            aliases=tuple(
                f"Демонстрационная формулировка {i // 1000} {i % 1000}" for i in range(MAX_ROWS + 1)
            ),
        ),
    ]
    total = 0
    with zipfile.ZipFile(io.BytesIO(export_parts(catalog))) as archive:
        assert len(archive.namelist()) >= 2
        for name in archive.namelist():
            raw = archive.read(name)
            lines, _ = parse(raw, "{}")
            Planner([]).prepare(lines)
            assert all(l.status in {"new", "duplicate"} for l in lines)
            assert len(lines) <= MAX_ROWS and len(raw) <= LIMIT
            total += sum(bool(l.entry and l.entry.alias) for l in lines)
    assert total == MAX_ROWS + 1


def test_parts_and_access(doctor):
    for path in (URL, ADMIN):
        if path == ADMIN:
            assert doctor.get(ADMIN + "/export.zip").status_code == 403
            login(doctor)
        csv = doctor.get(path + "/export.csv")
        parts = doctor.get(path + "/export.zip")
        assert parts.status_code == csv.status_code == 200
        with zipfile.ZipFile(io.BytesIO(parts.content)) as archive:
            assert archive.read("terminology-0001.csv") == csv.content
    assert doctor.get(URL + "/export.zip").status_code == 403


def test_csv_rollback_preserves_confirmed_fact_after_reextraction(doctor, engine):
    from .test_facts_api import BASE, upload, work

    batch = load(doctor)
    login(doctor, "expert")
    approved = moderate(doctor, batch).json()
    login(doctor, "doctor")
    upload(doctor, "По вечерам бывает чувство качки.", "беседа 2026-02-19.txt")
    work(engine)
    (fact,) = doctor.get(BASE + "/facts").json()["facts"]
    assert fact["code"] == approved["rows"][1]["code"]
    confirmed = (
        doctor.post(
            "/api/facts/" + fact["id"] + "/review", json={"status": "confirmed", "verified_context": True}
        )
        .raise_for_status()
        .json()
    )
    assert confirmed["version"] == fact["version"] + 1
    before = doctor.get("/api/facts/" + confirmed["id"] + "/versions").json()
    login(doctor, "expert")
    rollback(doctor, approved).raise_for_status()
    login(doctor, "doctor")
    doctor.post(BASE + "/extract", json={"use_model": False}).raise_for_status()
    work(engine)
    (saved,) = doctor.get(BASE + "/facts").json()["facts"]
    assert saved["id"] == confirmed["id"] and saved["code"] == fact["code"] and saved["status"] == "confirmed"
    assert doctor.get("/api/facts/" + saved["id"] + "/versions").json() == before


def test_revoke_imported_parent_with_unreviewed_synonym(doctor):
    batch = load(doctor)
    login(doctor, "expert")
    partial = moderate(doctor, batch, [batch["rows"][1]["id"]]).json()
    decide(doctor, partial["rows"][1], "revoked", version=2).raise_for_status()
    current = detail(doctor, batch)
    assert current["rows"][0]["status"] == "rejected"
    assert current["rows"][1]["status"] == "revoked"
    assert current["counts"]["pending"] == 2
