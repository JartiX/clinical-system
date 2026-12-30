"""Повторная подача переименованных понятий с сохранением идентичности."""

import pytest

from . import test_auth, test_terminology
from .test_auth import login
from .test_terminology import URL, decide, propose
from .test_terminology_import import edit, load, moderate, preview

client = test_auth.client
doctor = test_terminology.doctor
HEADER = "fact_type;label;code;unit;alias\n"
ORIGINAL = "Индекс покачивания"
RENAMED = "Индекс равновесия"


@pytest.fixture
def withdrawn(doctor):
    entry = propose(doctor, fact_type="measurement", label=ORIGINAL, unit="%")
    login(doctor, "expert")
    approved = decide(doctor, entry, "approved").raise_for_status().json()
    renamed = edit(doctor, approved, RENAMED).raise_for_status().json()
    assert renamed["code"] == approved["code"]
    return decide(doctor, renamed, "revoked", version=renamed["version"]).raise_for_status().json()


def test_resubmission_after_rename_preserves_generated_code(doctor, withdrawn):
    body = {"fact_type": "measurement", "label": RENAMED, "unit": "%"}
    for change in ({"label": ORIGINAL}, {"unit": "кг"}, {"code": "local:replacement"}):
        assert doctor.post(URL, json=body | change).status_code == 409
    pending = propose(doctor, **body)
    assert pending["code"] == withdrawn["code"]
    assert doctor.post(URL, json=body).status_code == 409
    assert edit(doctor, pending, "Другой показатель").status_code == 409
    approved = decide(doctor, pending, "approved").raise_for_status().json()
    assert approved["code"] == withdrawn["code"] and approved["id"] != withdrawn["id"]
    previous = next(p for p in doctor.get(URL).json()["proposals"] if p["id"] == withdrawn["id"])
    assert previous["status"] == "revoked"


def test_import_may_not_reassign_a_retired_code(doctor, withdrawn):
    code = withdrawn["code"]
    for row in (f"measurement;Новый показатель;{code};%;", f"symptom;Покачивание;{code};;"):
        assert preview(doctor, HEADER + row)["rows"][0]["status"] == "conflict"
    batch = load(doctor, HEADER + f"measurement;{RENAMED};;%;")
    published = moderate(doctor, batch).raise_for_status().json()
    assert published["rows"][0]["code"] == code
