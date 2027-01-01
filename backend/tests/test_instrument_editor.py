"""Проверка редакций и расчёта на вымышленных заполнениях через HTTP."""

import csv
import io
from copy import deepcopy
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.content import ContentError, Instrument
from app.facts.model_fields import checked_measurement
from app.ingest.questionnaires import can_confirm
from app.instruments import seed_instruments, with_instruments
from app.models import Fact, InstrumentEdition

from . import test_auth

client = test_auth.client
ROOT = "/api/instruments"
FORM = {
    "code": "TEST_FORM",
    "name": "Проверка, форма",
    "items": ["Тестовый пункт А", 'Тестовый пункт "Б"'],
    "scoring": "sum",
    "answers": [{"label": "Нет", "score": 0}, {"label": "Есть", "score": 2}],
}


@pytest.fixture(autouse=True)
def seeded(session, content):
    seed_instruments(session, content)
    session.commit()


@pytest.fixture
def expert(client):
    test_auth.login(client)
    test_auth.create(client, "expert")
    test_auth.login(client, "expert")
    return client


def draft(form, version=0):
    return {"payload": form, "base_version": version, "reason": "Сверено в тесте"}


def publish(client, form, version=0):
    body = draft(form, version)
    preview = client.post(ROOT + "/preview", json=body)
    preview.raise_for_status()
    response = client.post(
        ROOT + "/publish",
        json=body | {"preview_token": preview.json()["preview_token"], "verified": True},
    )
    response.raise_for_status()
    return response.json()


def upload(client, patient, items, answer):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(["Отметка времени", *items])
    writer.writerow(["01.02.2025", *([answer] * len(items))])
    base = f"/api/patients/{patient}"
    client.post(
        base + "/files",
        files={"files": ("анкета.csv", out.getvalue().encode())},
        data={"data_class": "synthetic"},
    ).raise_for_status()
    return client.get(base + "/measurements").json()


def confirm(client, patient, record):
    return client.post(
        f"/api/patients/{patient}/measurements/{record['id']}/review",
        json={"status": "confirmed", "version": record["version"]},
    )


def test_roles_and_validation(client, session):
    assert client.get(ROOT).status_code == 401
    test_auth.login(client)
    test_auth.create(client, "doctor")
    test_auth.create(client, "expert")
    assert client.post(ROOT + "/publish", json=draft(FORM)).status_code == 403
    test_auth.login(client, "doctor")
    assert client.get(ROOT).status_code == client.get(ROOT + "/PHQ9/export").status_code == 200
    for op in ["/preview", "/publish"]:
        assert client.post(ROOT + op, json=draft(FORM)).status_code == 403
    assert client.post(ROOT + "/import", files={"file": ("file.csv", b"x")}).status_code == 403
    test_auth.login(client, "expert")
    original = client.get(ROOT + "/PHQ9").json()["payload"]
    for change in (
        {"items": ["ИМЯ"]},
        {"items": ["Телефон"]},
        {"items": ["[ДЕМО] Заголовок"]},
        {"items": ["Все", "всё"]},
        {"items": [original["items"][0]]},
        {"items": ["=1+1"]},
        {"scoring": "eval"},
        {"scoring": None},
        {"answers": []},
        {"answers": FORM["answers"] * 2},
        {"answers": FORM["answers"] + [{"label": "нет ключа", "score": None}]},
        {"code": "private string"},
        {"loinc_total": "44261-6"},
    ):
        result = client.post(ROOT + "/preview", json=draft(FORM | change))
        assert result.status_code == 422 and "private string" not in result.text
    assert client.post(ROOT + "/publish", json=draft(FORM) | {"reason": " "}).status_code == 422
    assert session.scalar(select(InstrumentEdition).filter_by(code="TEST_FORM")) is None


def test_preview_csv_editions_and_imported_totals(expert, session):
    path = ROOT + "/TEST_FORM"
    preview = expert.post(ROOT + "/preview", json=draft(FORM))
    assert preview.json()["version"] == 1
    assert expert.get(path).status_code == 404
    first = publish(expert, FORM)
    assert first["author"] == "expert" and first["created_at"]
    assert (
        expert.post(
            ROOT + "/publish",
            json=draft(FORM) | {"preview_token": preview.json()["preview_token"], "verified": True},
        ).status_code
        == 409
    )
    assert expert.post(ROOT + "/preview", json=draft(FORM | {"code": "SECOND"})).status_code == 422
    csv_file = expert.get(path + "/export?version=1").content
    imported = expert.post(ROOT + "/import", files={"file": ("форма.csv", csv_file)})
    assert imported.json() == FORM
    for raw in [b"private,patient\n", csv_file.replace(b",1,", b",2,", 1), b"\xff"]:
        failure = expert.post(ROOT + "/import", files={"file": ("форма.csv", raw)})
        assert failure.status_code == 422 and "private" not in failure.text
    (old,) = upload(expert, "First", FORM["items"], "Есть")
    assert old["can_confirm"] and old["value"]["total"] == 4 and old["instrument_version"] == 1
    updated = deepcopy(FORM)
    updated["answers"][1]["score"] = 5
    publish(expert, updated, 1)
    (new,) = upload(expert, "Second", FORM["items"], "Есть")
    assert new["can_confirm"] and new["value"]["total"] == 10 and new["instrument_version"] == 2
    assert not can_confirm(new["value"] | {"instrument_version": 1}, session)
    assert not can_confirm(new["value"] | {"instrument_version": 5}, session)
    assert not can_confirm(new["value"] | {"items": old["value"]["items"]}, session)
    (unchanged,) = upload(expert, "First", FORM["items"], "Есть")
    assert unchanged == old
    confirm(expert, "First", old).raise_for_status()
    assert not expert.get("/api/patients/First/measurements").json()[0]["model_eligible"]
    prior = expert.get(path + "?version=1").json()
    restored = publish(expert, prior["payload"], 2)
    assert [row["version"] for row in restored["history"]] == [3, 2, 1]
    assert expert.get(path + "?version=2").json()["payload"] == updated
    confirm(expert, "Second", new).raise_for_status()
    (third,) = upload(expert, "Third", FORM["items"], "Есть")
    assert third["value"]["total"] == 4 and third["instrument_version"] == 3


def test_missing_key_stays_missing_after_publication(expert):
    free = FORM | {"scoring": None, "answers": []}
    publish(expert, free)
    (old,) = upload(expert, "Unscored", free["items"], "Есть")
    assert old["value"]["total"] is None and not old["can_confirm"]
    publish(expert, FORM, 1)
    assert confirm(expert, "Unscored", old).status_code == 422
    (new,) = upload(expert, "Scored", FORM["items"], "Есть")
    assert new["value"]["total"] == 4 and new["can_confirm"]


def test_shared_scale_and_legacy_results(expert, session):
    phq = expert.get(ROOT + "/PHQ9").json()["payload"]
    gad = expert.get(ROOT + "/GAD7").json()["payload"]
    label = phq["answers"][0]["label"]
    (old,) = upload(expert, "Legacy", phq["items"], label)
    fact = session.scalar(select(Fact))
    fact.value = {k: v for k, v in fact.value.items() if k != "instrument_version"}
    session.commit()
    phq["items"][0] = "Вымышленная подпись"
    phq["answers"][0]["score"] = 7
    publish(expert, phq, 1)
    confirm(expert, "Legacy", old).raise_for_status()
    assert expert.get("/api/patients/Legacy/measurements").json()[0]["model_eligible"]
    forms = upload(expert, "Together", phq["items"] + gad["items"], label)
    assert {(f["code"], f["value"]["total"]) for f in forms} == {
        ("PHQ9", 63),
        ("70274-6", 0),
    }
    assert all(f["can_confirm"] for f in forms)


def test_demo_frequencies_stay_separate_from_clinical_scores(expert, content):
    headers = [
        header for header, (code, _) in content.item_index.items()
        if code == "PHQ9" and header.startswith("[демо] ")
    ]
    assert len(headers) == 9
    (record,) = upload(expert, "Training", headers, "Несколько дней")
    assert record["value"]["demo_total"] == 9
    assert record["value"]["total"] is None and not record["can_confirm"]
    assert confirm(expert, "Training", record).status_code == 422


def test_demonstration_headers_never_use_a_published_key(expert, content):
    primary = expert.get(ROOT + "/PRIMARY").json()["payload"]
    assert primary["scoring"] is None and all(a["score"] is None for a in primary["answers"])
    headers = [
        header
        for header, (code, _) in content.item_index.items()
        if code == "PRIMARY" and header.startswith("[демо] ")
    ]
    assert len(headers) == 119
    # Намеренно несовместимый тестовый ключ, чтобы заметить его применение к демонстрации.
    label = primary["answers"][0]["label"]
    primary["answers"] = [{"label": label, "score": 42}, {"label": "Тест", "score": 13}]
    primary["scoring"] = "sum"
    publish(expert, primary, 1)
    (demo,) = upload(expert, "DemoOnly", headers, label)
    assert not demo["can_confirm"] and demo["value"]["total"] is None and demo["value"]["demo_domains"]
    assert all(item["score"] is None for item in demo["value"]["items"])
    assert confirm(expert, "DemoOnly", demo).status_code == 422
    (mixed,) = upload(expert, "Mixed", [headers[0], *primary["items"][1:]], label)
    assert not mixed["can_confirm"] and mixed["value"]["total"] is None and mixed["value"]["issues"]


def test_proof_and_verification(expert):
    body = draft(FORM)
    assert expert.post(ROOT + "/publish", json=body).status_code == 422
    token = expert.post(ROOT + "/preview", json=body).json()["preview_token"]
    request = body | {"verified": True, "preview_token": token}
    for change in ({"verified": False}, {"verified": 1}, {"reason": " "}):
        assert expert.post(ROOT + "/publish", json=request | change).status_code == 422
    for change in (
        {"preview_token": "0" * 64},
        {"payload": FORM | {"name": "После проверки"}},
    ):
        assert expert.post(ROOT + "/publish", json=request | change).status_code == 409
    expert.post(ROOT + "/publish", json=request).raise_for_status()
    assert expert.post(ROOT + "/preview", json=draft(FORM, 1)).status_code == 422
    publish(expert, FORM | {"items": ["Заменили"]}, 1)
    assert expert.post(ROOT + "/preview", json=draft(FORM | {"code": "OTHER"})).status_code == 422


def test_frozen_supply_and_code_conflict(expert, session, content):
    base = expert.get(ROOT + "/PHQ9").json()
    assert base["standard"] and base["fixed_count"]
    phq = base["payload"]
    first = publish(expert, FORM)
    assert not first["standard"] and not first["fixed_count"]
    changed = deepcopy(content)
    changed.instruments["PHQ9"].items[1] = "Из другой поставки"
    changed.instruments["PHQ9"].loinc_total = "другой код"
    changed.answer_scales["frequency_2w"] = {}
    changed.instruments["TEST_FORM"] = Instrument(
        "TEST_FORM", "Другое", None, None, 1, "123", items={1: "Другое"}
    )
    assert not seed_instruments(session, changed)
    session.commit()
    assert expert.get(ROOT + "/PHQ9").json() == base
    assert expert.get(ROOT + "/TEST_FORM").json() == first
    live = with_instruments(session, changed)
    assert live.instruments["PHQ9"].loinc_total == "44261-6"
    assert live.instruments["PHQ9"].items[1] == phq["items"][0]
    assert len(live.answer_scales["frequency_2w"]) == 4
    (custom,) = upload(expert, "Custom", FORM["items"], "Есть")
    assert not can_confirm({k: v for k, v in custom["value"].items() if k != "instrument_version"}, session)
    assert publish(expert, phq | {"name": "Название"}, 1)["standard"]
    phq["answers"][0]["score"] = 4
    assert not publish(expert, phq, 2)["standard"]

    changed.instruments["MORE"] = Instrument(
        "MORE",
        "Дополнительный",
        "frequency_2w",
        "sum",
        1,
        None,
        items={1: "Новый пункт"},
    )
    with pytest.raises(ContentError, match="Шкала"):
        seed_instruments(session, changed)


def test_threshold_and_standard_limits_are_frozen(expert, session, content):
    catalog = {row["code"]: row for row in expert.get(ROOT).json()}
    assert [
        (catalog[code]["standard_score_max"], catalog[code]["consultation_threshold"])
        for code in ("PHQ9", "GAD7", "PRIMARY")
    ] == [(27, 10), (21, 10), (None, None)]
    new = deepcopy(content)
    new.instruments["EXTRA"] = Instrument(
        "EXTRA",
        "Вымышленная шкала",
        "synthetic_scale",
        "sum",
        2,
        "test-123",
        items={1: "Проверочное поле 1", 2: "Проверочное поле 2"},
        consultation_threshold=7,
    )
    new.answer_scales["synthetic_scale"] = {"а": ("А", 0), "б": ("Б", 5)}
    assert seed_instruments(session, new) == 1
    session.commit()
    base = expert.get(ROOT + "/EXTRA").json()
    assert base["standard_score_max"] == 10 and base["consultation_threshold"] == 7
    form = base["payload"]
    (result,) = upload(expert, "Before", form["items"], "Б")
    confirm(expert, "Before", result).raise_for_status()
    fact = session.scalar(select(Fact).where(Fact.is_current, Fact.code == "test-123"))
    term = SimpleNamespace(code="test-123", unit="балл", unit_pattern=None)
    assert checked_measurement(fact, term)["amount"] == 10
    new.instruments["EXTRA"].consultation_threshold = 1
    assert not seed_instruments(session, new)
    session.commit()
    published = publish(expert, form | {"name": "Изменённая", "items": ["Изменение", "Другое"]}, 1)
    assert not published["standard"]
    assert published["standard_name"] == "Вымышленная шкала"
    assert published["standard_code"] == "test-123" and published["consultation_threshold"] == 7
    (after,) = upload(expert, "After", published["payload"]["items"], "Б")
    assert result["code"] == "test-123" and after["code"] == "EXTRA"
    confirm(expert, "After", after).raise_for_status()
    changed = session.scalar(select(Fact).where(Fact.is_current, Fact.code == "EXTRA"))
    with pytest.raises(ValueError):
        checked_measurement(changed, term)
    assert checked_measurement(fact, term)["amount"] == 10
