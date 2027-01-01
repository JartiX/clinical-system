"""Версии базовых формулировок на синтетических записях и таблицах."""

import uuid

from sqlalchemy import select

from app.extraction.catalog import active_catalog, base_terms, terms
from app.extraction.rules import extract
from app.extraction.term_matching import normalize_candidate
from app.models import TerminologyBaseEdit
from app.terminology.exchange import Planner, parse

from . import test_auth, test_terminology
from .test_auth import login
from .test_facts_api import BASE, upload, work
from .test_terminology import URL, decide, propose
from .test_terminology_import import detail, load, moderate, preview, versions

client = test_auth.client
doctor = test_terminology.doctor
HEIGHT = "8302-2"
SYNTHETIC_HEIGHT = "Продольный размер тела"
REASON = "Согласовано для учебного сценария"


def term(client, code):
    results = client.get(URL)
    results.raise_for_status()
    return next(row for row in results.json()["terms"] if row["code"] == code)


def edit_url(concept):
    return f"{URL}/base/{concept['base_id']}"


def prepare(client, concept, **changes):
    body = {"version": concept["version"], **changes}
    response = client.post(edit_url(concept) + "/preview", json=body)
    response.raise_for_status()
    return response.json(), body


def commit(client, concept, plan, body, **changes):
    return client.post(
        edit_url(concept) + "/edit",
        json={
            **body,
            "token": plan["token"],
            "verified": True,
            "reason": REASON,
            **changes,
        },
    )


def test_base_edit_preserves_measurement_contract_and_restores_as_version(doctor, session):
    original = term(doctor, HEIGHT)
    path = edit_url(original)
    body = {"version": 1, "label": SYNTHETIC_HEIGHT}
    assert doctor.get(path + "/versions").json()[0]["version"] == 1
    assert doctor.post(path + "/preview", json=body).status_code == 403
    assert commit(doctor, original, {"token": "a" * 64}, body).status_code == 403
    login(doctor, "expert")
    plan, body = prepare(doctor, original, label=SYNTHETIC_HEIGHT)
    assert plan["current"]["label"] == original["label"]
    assert plan["proposed"]["label"] == SYNTHETIC_HEIGHT and plan["proposed"]["version"] == 2
    assert session.scalar(select(TerminologyBaseEdit)) is None
    assert commit(doctor, original, plan, body, verified=False).status_code == 422
    assert commit(doctor, original, plan, body, reason="  ").status_code == 422
    assert commit(doctor, original, plan, body, label="Новый размер корпуса").status_code == 409
    result = commit(doctor, original, plan, body)
    result.raise_for_status()
    changed = term(doctor, HEIGHT)
    assert result.json()["reason"] == REASON and result.json()["updated_by"] == "expert"
    assert changed["label"] == SYNTHETIC_HEIGHT and changed["version"] == 2
    assert commit(doctor, original, plan, body).status_code == 409
    for key in (
        "base_id",
        "original_label",
        "fact_type",
        "code",
        "unit",
        "calculation",
        "extension",
    ):
        assert changed[key] == original[key]
    with active_catalog(session):
        edited = next(term for term in terms() if term.code == HEIGHT)
        shipped = next(term for term in base_terms() if term.code == HEIGHT)
        assert shipped.pattern.pattern in edited.pattern.pattern
        assert edited.unit_pattern == shipped.unit_pattern
        for label in (original["label"], SYNTHETIC_HEIGHT):
            assert normalize_candidate("measurement", label) == (
                HEIGHT,
                SYNTHETIC_HEIGHT,
            )
            (measurement,) = extract(f"{label} 1.72 м.", None, "progress_note")
            assert (
                measurement["code"],
                measurement["amount"],
                measurement["unit"],
            ) == (HEIGHT, 1.72, "м")

    plan, body = prepare(doctor, changed, restore_version=original["version"])
    commit(doctor, changed, plan, body).raise_for_status()
    history = doctor.get(path + "/versions").json()
    assert [(row["version"], row["label"], row["reason"]) for row in history] == [
        (3, original["label"], REASON),
        (2, SYNTHETIC_HEIGHT, REASON),
        (1, original["label"], None),
    ]
    with active_catalog(session):
        assert normalize_candidate("measurement", SYNTHETIC_HEIGHT) == (
            None,
            SYNTHETIC_HEIGHT,
        )
        assert normalize_candidate("measurement", original["label"]) == (
            HEIGHT,
            original["label"],
        )


def test_base_edit_updates_active_and_waiting_alias_links(doctor, session):
    original = term(doctor, HEIGHT)
    alias_target = {
        "fact_type": "measurement",
        "code": HEIGHT,
        "label": original["label"],
    }
    active_alias = propose(doctor, **alias_target, alias="Продольный размер")
    pending = load(
        doctor,
        f"fact_type;label;code;alias\nmeasurement;{original['label']};{HEIGHT};Вертикальный размах тела\n",
    )
    (pending_alias,) = pending["rows"]
    login(doctor, "expert")
    decide(doctor, active_alias, "approved").raise_for_status()
    plan, body = prepare(doctor, original, label=SYNTHETIC_HEIGHT)
    assert (plan["approved_aliases"], plan["pending_aliases"]) == (1, 1)
    commit(doctor, original, plan, body).raise_for_status()
    assert moderate(doctor, pending).status_code == 409
    batch = detail(doctor, pending)
    (alias,) = batch["rows"]
    assert (
        alias["id"],
        alias["target_id"],
        alias["status"],
        alias["label"],
        alias["version"],
    ) == (
        pending_alias["id"],
        pending_alias["target_id"],
        "pending",
        SYNTHETIC_HEIGHT,
        pending_alias["version"] + 1,
    )
    assert [row["status"] for row in versions(doctor, active_alias)] == [
        "approved",
        "approved",
        "pending",
    ]
    moderate(doctor, batch).raise_for_status()
    with active_catalog(session):
        for name in (active_alias["alias"], pending_alias["alias"]):
            assert normalize_candidate("measurement", name) == (
                HEIGHT,
                SYNTHETIC_HEIGHT,
            )
        (measurement,) = extract(f"{SYNTHETIC_HEIGHT} 172 см.", None, "progress_note")
        assert measurement["code"] == HEIGHT and measurement["amount"] == 172
    login(doctor, "doctor")
    newest = propose(doctor, **alias_target, alias="Вертикальная протяжённость корпуса")
    assert newest["status"] == "pending" and newest["label"] == SYNTHETIC_HEIGHT


def test_csv_requires_expert_to_resolve_new_name_on_another_installation(doctor):
    original = term(doctor, HEIGHT)
    login(doctor, "expert")
    plan, body = prepare(doctor, original, label=SYNTHETIC_HEIGHT)
    commit(doctor, original, plan, body).raise_for_status()
    previous_names = (
        "fact_type;label;code;unit;alias\n"
        f"measurement;{original['label']};{HEIGHT};см;\n"
        f"measurement;{original['label']};{HEIGHT};см;Вертикальный размер корпуса\n"
    )
    imported = preview(doctor, previous_names)["rows"]
    assert [row["status"] for row in imported] == ["duplicate", "new"]
    assert imported[1]["label"] == SYNTHETIC_HEIGHT
    batch = load(doctor, previous_names)
    moderate(doctor, batch).raise_for_status()
    raw = doctor.get(URL + "/export.csv").content
    assert all(row["status"] == "duplicate" for row in preview(doctor, raw)["rows"])

    lines, _ = parse(raw, "{}")
    Planner([]).prepare(lines)
    differences = [line for line in lines if line.status != "duplicate"]
    assert len(differences) == 2
    for line in differences:
        assert line.status == "conflict" and line.entry is None
        assert HEIGHT in line.message and original["label"] in line.message and "эксперт" in line.message


def test_base_edit_checks_invalid_and_conflicting_names_and_stale_preview(doctor, session):
    original = term(doctor, HEIGHT)
    propose(doctor, fact_type="event", label="Учебный пример отсчёта")
    propose(
        doctor,
        fact_type="measurement",
        label=original["label"],
        code=HEIGHT,
        alias="Стоячая длина корпуса",
    )
    login(doctor, "expert")
    path = edit_url(original) + "/preview"
    for label in (
        "=HYPERLINK(A2)",
        "+пример",
        "@команда",
        ".*",
        "Номер 1234",
        "Учебный\nпример",
    ):
        response = doctor.post(path, json={"version": 1, "label": label})
        assert response.status_code == 422 and label not in response.text
    for label in (
        "Вес",
        "Стоячая длина корпуса",
        "Учебный пример",
        "Оцениваем паническое расстройство",
    ):
        assert doctor.post(path, json={"version": 1, "label": label}).status_code == 409
    for key, value in (
        ("unit", "кг"),
        ("code", "29463-7"),
        ("calculation", "weight"),
        ("pattern", ".*"),
    ):
        response = doctor.post(path, json={"version": 1, "label": SYNTHETIC_HEIGHT, key: value})
        assert response.status_code == 422 and value not in response.text
    assert doctor.get(f"{URL}/base/{uuid.uuid4()}/versions").status_code == 404
    plan, body = prepare(doctor, original, label=SYNTHETIC_HEIGHT)
    propose(doctor, fact_type="symptom", label="Ощущение учебного качания")
    assert commit(doctor, original, plan, body).status_code == 409
    assert session.scalar(select(TerminologyBaseEdit)) is None


def test_reviewed_fact_and_its_evidence_survive_rename_and_rollback(doctor, engine):
    upload(doctor, "Бессонница.", "беседа 2025-03-10.txt")
    work(engine)
    (fact,) = doctor.get(BASE + "/facts").json()["facts"]
    doctor.post("/api/facts/" + fact["id"] + "/review", json={"status": "confirmed"}).raise_for_status()
    (reviewed,) = doctor.get(BASE + "/facts").json()["facts"]
    login(doctor, "expert")
    original = term(doctor, reviewed["code"])
    label = "Расстройство засыпания (учебный вариант)"
    plan, body = prepare(doctor, original, label=label)
    commit(doctor, original, plan, body).raise_for_status()

    def rerun():
        doctor.post(BASE + "/extract", json={}).raise_for_status()
        work(engine)
        return doctor.get(BASE + "/facts").json()["facts"]

    (after_rename,) = rerun()
    assert after_rename == reviewed
    upload(doctor, label + ".", "беседа 2025-03-11.txt")
    work(engine)
    facts = doctor.get(BASE + "/facts").json()["facts"]
    (new,) = [row for row in facts if row["label"] == label]
    assert new["code"] == reviewed["code"]
    assert new["review_reason"] == "meaning" and not new["batch_eligible"]
    url = "/api/facts/" + new["id"] + "/review"
    assert doctor.post(url, json={"status": "confirmed"}).status_code == 422
    doctor.post(url, json={"status": "confirmed", "verified_context": True}).raise_for_status()
    changed = term(doctor, reviewed["code"])
    plan, body = prepare(doctor, changed, restore_version=1)
    commit(doctor, changed, plan, body).raise_for_status()
    before_rerun = doctor.get(BASE + "/facts").json()["facts"]
    after_rollback = rerun()
    assert sorted(after_rollback, key=lambda row: row["id"]) == sorted(
        before_rerun, key=lambda row: row["id"]
    )
    assert all(row["status"] == "confirmed" and row["code"] == reviewed["code"] for row in after_rollback)


def test_short_alias_keeps_complete_name_and_value(doctor, session):
    login(doctor, "expert")
    entry = propose(doctor, fact_type="measurement", label="Кортизол крови", unit="мг/л")
    accepted = decide(doctor, entry, "approved").raise_for_status().json()
    alias = propose(doctor, fact_type="measurement", label="Кортизол крови",
                    code=accepted["code"], alias="Кортизол")
    decide(doctor, alias, "approved").raise_for_status()
    with active_catalog(session):
        for phrase in ("Кортизол крови 20 мг/л.", "Кортизол 20 мг/л."):
            (result,) = extract(phrase, None, "consultation")
            assert result["amount"] == 20 and result["code"] == accepted["code"]
            assert result["review_reason"] == "meaning"


def test_extension_cannot_shadow_drug_before_dose(doctor):
    assert doctor.post(URL, json={"fact_type": "event", "label": "Приём Лирики"}).status_code == 409
    (result,) = extract("Прием Лирики 75 мг.", None, "consultation")
    assert result["code"] == "N03AX16" and result["dose"] == "75 мг"


def test_combined_icd_reference_does_not_remove_review_flag(doctor, session):
    login(doctor, "expert")
    source = term(doctor, "F41.1")
    plan, body = prepare(doctor, source, label="Длительное беспокойство")
    commit(doctor, source, plan, body).raise_for_status()
    with active_catalog(session):
        for suffix in ("", " F41.1"):
            (result,) = extract("Длительное беспокойство" + suffix + ".", None, "consultation")
            assert result["review_reason"] == "meaning" and result["dictionary_match"]


def test_personal_terms_cannot_leak_into_moderation_or_csv_preview(doctor):
    name = "Петров Иван"
    for entry in ({"fact_type": "symptom", "label": name},
                  {"fact_type": "symptom", "label": "Тремор", "code": "tremor", "alias": name}):
        response = doctor.post(URL, json=entry)
        assert response.status_code == 422 and name not in response.text
    result = preview(doctor, f"fact_type;label;code;alias\nsymptom;Тремор;tremor;{name}\n")
    assert result["rows"][0]["status"] == "invalid" and name not in str(result)
    assert not doctor.get(URL).json()["proposals"]
