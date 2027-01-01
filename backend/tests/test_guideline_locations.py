"""Переходы к проверенным местам без произвольного поиска в PDF."""

from hashlib import sha256
from types import SimpleNamespace

import pytest

from app.assistant.plans import digest
from app.hypotheses import finding_locations as locations

from . import test_guideline_checks as flow
from .test_auth import PASSWORD, USERS, login
from .test_guideline_pdf import _pdf

client, expert, edit, worker = flow.client, flow.expert, flow.edit, flow.worker

TITLE = "Проверка результатов"
POINT = "Рекомендуется сверить исходное значение."


def _check():
    pdf, snapshot = _pdf("1", "2", "3"), {"items": []}
    return SimpleNamespace(
        pages=3, snapshot=snapshot, pdf=pdf, fingerprint=digest(sha256(pdf).hexdigest(), snapshot),
    )


@pytest.fixture
def sheets(monkeypatch):
    locations._regions.clear()
    layers = {
        1: [("3.1.2 Проверка", .90, .92), ("результатов", .93, .95)],
        2: [("• Рекомендуется сверить", .11, .13), ("исходное значение.", .15, .16)],
    }
    calls = []

    def lines(sheet, page):
        calls.append(page)
        return layers.get(page, [])

    monkeypatch.setattr(locations, "page_lines", lines)
    yield layers, calls
    locations._regions.clear()


def _issue():
    return {
        "page": 2, "kind": "addition",
        "candidate": {"section_no": "3.1.2", "section": TITLE, "section_page": 1, "text": POINT},
    }


def test_heading_and_point_are_separate_and_reuse_geometry(sheets):
    _, calls = sheets
    check, issue = _check(), _issue()
    found = locations.finding_locations(check, issue)
    assert found["section"]["page"] == 1 and found["section"]["top"] > .88
    assert found["point"]["page"] == 2 and found["point"]["bottom"] < .2
    assert locations.finding_locations(check, issue) == found and calls == [1, 2]


def test_same_page_continuation_and_clipping(sheets):
    layers, calls = sheets
    check, issue = _check(), _issue()
    issue["candidate"]["section_page"] = 2
    layers[2].insert(0, ("3.1.2. " + TITLE, .002, .05))
    layers[3] = [layers[2].pop()]
    assert set(locations.finding_locations(check, issue)) == {"section"}
    assert calls == [2]
    found = locations.finding_locations(check, {**issue, "end_page": 3})
    assert found["section"]["top"] == 0
    assert found["point"]["page"] == 2 and found["point"]["bottom"] < .15
    assert calls == [2, 2, 3]


def test_no_highlighting_for_repetition_table_of_contents_or_wrong_version(sheets):
    layers, calls = sheets
    check, issue = _check(), _issue()
    check.fingerprint = "invalid"
    assert not locations.finding_locations(check, issue) and not calls
    check = _check()
    layers[1] = [("3.1.2 " + TITLE + " ....... 2", .1, .2)]
    layers[2].append((POINT, .2, .3))
    assert not locations.finding_locations(check, issue)
    assert not locations.finding_locations(check, {**issue, "page": 4})
    assert not locations.finding_locations(check, {"page": 2, "quote": "пусто"})
    assert calls == [1, 2]


def test_unreadable_or_impossible_geometry_does_not_invent_coordinates(sheets):
    layers, _ = sheets
    layers[1] = []
    layers[2] = [(POINT, .9, 1.1)]
    assert locations.finding_locations(_check(), _issue()) == {}


def test_access_and_response_are_limited_to_report_finding(expert, edit, worker, sheets):
    url = flow._start(expert, edit)
    for _ in range(3):
        assert worker.run()
    report = expert.get(url).json()
    layers, calls = sheets
    layers[3] = [(report["passages"][0]["text"], .2, .3)]
    endpoint = url + "/locations/"
    path = endpoint + report["findings"][0]["key"]
    assert expert.get(endpoint + "3-99").status_code == 404 and not calls
    response = expert.get(path)
    assert response.status_code == 200 and set(response.json()) == {"point"}
    assert set(response.json()["point"]) == {"page", "top", "bottom"}
    login(expert, "doctor")
    assert expert.get(path).status_code == 403
    login(expert)
    assert expert.post(USERS, json={"login": "peer", "password": PASSWORD, "role": "expert"}).status_code == 201
    login(expert, "peer")
    assert expert.get(path).status_code == 404
