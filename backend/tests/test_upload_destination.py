"""Веб-форма различает создание карты, пополнение и проверку версии файла."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256

from . import test_facts_api
from .test_facts_api import BASE

client = test_facts_api.client
URL = BASE + "/files"
NAME = "беседа 2026-04-04.txt"


def _file(text):
    return NAME, text.encode()


def _send(client, text, existing, **fields):
    return client.post(
        URL,
        data={"data_class": "synthetic", "expected_existing": existing, **fields},
        files={"files": _file(text)},
    )


def _check(client, text):
    files = [{"name": NAME, "sha256": sha256(text.encode()).hexdigest()}]
    return client.post(URL + "/check", json={"files": files}).raise_for_status().json()


def test_explicit_creation_and_existing_never_switch_implicitly(client):
    assert _send(client, "Бессонница.", True).status_code == 409
    assert not client.get("/api/patients").json()
    with ThreadPoolExecutor(max_workers=2) as pool:
        actions = [pool.submit(_send, client, text, False) for text in ("Бессонница.", "Тревога.")]
        assert sorted(f.result(timeout=12).status_code for f in actions) == [200, 409]
    assert len(client.get(URL).json()) == 1
    assert _send(client, "Тремор.", False).status_code == 409
    verify = {"expected_existing": False, "files": [{"name": NAME, "sha256": "0" * 64}]}
    check = client.post(URL + "/check", json=verify)
    assert check.status_code == 409 and "conflicts" not in check.json()
    assert len(client.get(URL).json()) == 1


def test_file_changed_between_check_and_upload(client):
    text = "Бессонница."
    initial = _check(client, text)
    assert not initial["conflicts"]
    _send(client, text, False, checked_revision=initial["revision"]).raise_for_status()
    edit = "Тревога."
    choice = _check(client, edit)
    assert choice["conflicts"][0]["file"] == NAME
    _send(client, "Тремор.", True).raise_for_status()
    assert (
        _send(client, edit, True, checked_revision=choice["revision"], aliases="Синтетический").status_code
        == 409
    )
    assert not client.get("/api/patients").json()[0]["aliases"]
    assert len(client.get(URL).json()) == 2
    new_choice = _check(client, edit)
    assert new_choice["revision"] != choice["revision"]
    assert _send(client, "Другой текст.", True, checked_revision=new_choice["revision"]).status_code == 409
    later = _send(client, edit, True, checked_revision=new_choice["revision"], separate=NAME)
    assert later.raise_for_status().json()["report"]["files"][0]["renamed_from"] == NAME
    assert len(client.get(URL).json()) == 3


def test_duplicate_names_in_one_drop_are_not_versions(client):
    response = client.post(
        URL,
        data={"data_class": "synthetic"},
        files=[("files", _file(text)) for text in ("Тремор.", "Слабость.")],
    )
    assert response.status_code == 422
    assert not client.get("/api/patients").json()


def test_aliases_changed_in_another_tab_do_not_add_unselected_rows(client):
    _send(client, "Начальная запись.", False, aliases="Анкета А").raise_for_status()
    initial = client.get("/api/patients").json()[0]
    assert initial["aliases"] == ["Анкета А"]
    later = "Другая запись."
    revision = _check(client, later)["revision"]
    client.post(
        URL,
        data={"data_class": "synthetic", "aliases": "Анкета Б"},
        files={"files": ("консультация 2026-03-01.txt", "Тремор.".encode())},
    ).raise_for_status()
    update = _send(
        client, later, True, checked_revision=revision, expected_aliases=initial["aliases_revision"]
    )
    assert update.status_code == 409 and "Имена" in update.json()["detail"]
    assert len(client.get(URL).json()) == 2
    latest = client.get("/api/patients").json()[0]
    assert latest["aliases_revision"] != initial["aliases_revision"]
    _send(
        client, later, True, checked_revision=revision, expected_aliases=latest["aliases_revision"]
    ).raise_for_status()
