"""Проверка очереди терминов на синтетических источниках и общем словаре."""

from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from app.assistant.hints import collect
from app.models import Account, AssistantHint, Document, Fact, TerminologyProposal

from . import test_assistant_workflows as flow
from .test_facts_api import BASE, upload, work
from .test_term_discovery import _response

client = flow.client
model = flow.model
DICTIONARY = "/api/terminology"
PHRASE = "звон в ушах"
TEXT = "Обсудили звон в ушах"


def _queue(client, count):
    queue = client.get(flow.HINTS).raise_for_status().json()
    assert queue["pending"] == len(queue["hints"]) == count
    assert client.get(BASE + "/facts").json()["assistant_pending"] == count
    return queue["hints"]


def _competing(client, url, body):
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(client.post, url, json=body) for _ in range(2)]
        return sorted(job.result(timeout=12).status_code for job in jobs)


def _login(client, session, name):
    if not session.scalar(select(Account).where(Account.login == name)):
        doctor = session.scalar(select(Account).where(Account.login == "врач"))
        session.add(Account(login=name, role="expert", password_hash=doctor.password_hash))
        session.commit()
    client.post("/api/auth/login", json={"login": name, "password": "синтетический-пароль"}).raise_for_status()


def _term(kind="symptom", alias=None):
    item = {
        "term_only": True, "fact_type": kind, "label": PHRASE, "term_candidate": PHRASE,
        "start": 0, "end": len(TEXT), "term_position": TEXT.index(PHRASE),
    }
    if alias:
        item["alias_candidate"] = {"phrase": PHRASE, **alias}
    return item


def test_dismiss_once_for_all_sources_and_undo_only_by_reviewer(client, engine, session, model):
    upload(client, TEXT + ".")
    upload(client, TEXT + " вчера.", "беседа 2025-03-05.txt")
    work(engine)
    docs = session.scalars(select(Document)).all()
    assert len(docs) == 2
    for doc in docs:
        collect(session, doc, [_term()], {}, focused=True)
    session.commit()
    (hint,) = _queue(client, 1)
    path = flow.HINTS + "/" + hint["id"]
    body = {"decision": "dismiss", "revision": hint["revision"]}
    assert _competing(client, path, body) == [200, 409]
    _queue(client, 0)
    upload(client, TEXT + " сегодня.", "консультация 2025-04-04.txt")
    work(engine)
    doc = next(d for d in session.scalars(select(Document)) if "сегодня" in d.text)
    model.response = _response("symptom", TEXT, PHRASE, date="2020-01-01")
    url = BASE + "/documents/" + str(doc.id) + "/assist"
    body = {"quote": TEXT, "start": 0, "end": len(TEXT), "version": doc.version}
    token = client.post(url, json=body).raise_for_status().json()["token"]
    result = client.post(url, json={**body, "confirmed": True, "token": token}).raise_for_status().json()
    assert not result["ids"] and not result["count"]
    _queue(client, 0)
    _login(client, session, "эксперт")
    assert client.post(path, json={"decision": "restore"}).status_code == 409
    _login(client, session, "врач")
    client.post(path, json={"decision": "restore"}).raise_for_status()
    _queue(client, 1)


def test_pending_then_approval_and_revocation(client, engine, session, model):
    upload(client, TEXT + ".")
    work(engine)
    model.response = _response("symptom", TEXT, PHRASE, date="2020-01-01")
    initial = flow._submit(client, TEXT + ".", PHRASE)
    (hint,) = _queue(client, 1)
    request = {"fact_type": "symptom", "label": "Звон  в ушах"}
    assert _competing(client, DICTIONARY, request) == [201, 409]
    (proposal,) = session.scalars(select(TerminologyProposal)).all()
    assert proposal.status == "pending"
    _queue(client, 0)
    assert not flow._submit(client, TEXT + ".", PHRASE)["ids"]
    assert client.post(flow.HINTS + "/" + hint["id"], json={
        "decision": "dismiss", "revision": hint["revision"],
    }).status_code == 409
    target = DICTIONARY + "/" + str(proposal.id) + "/decision"
    assert client.post(target, json={"status": "approved"}).status_code == 403
    _login(client, session, "эксперт")
    client.post(target, json={"status": "approved"}).raise_for_status()
    _queue(client, 0)
    client.post(target, json={"status": "revoked"}).raise_for_status()
    assert [_queue(client, 1)[0]["id"]] == initial["ids"]
    assert session.scalar(select(Fact)) is None
    assert len(session.scalars(select(AssistantHint)).all()) == 1


def test_distinct_types_and_targets_remain_independent(client, engine, session):
    upload(client, TEXT + ".")
    work(engine)
    target = {"label": "Тремор", "code": "tremor"}
    other = {"label": "Бессонница", "code": "insomnia"}
    doc = session.scalar(select(Document))
    items = [_term(), _term("event"), _term(alias=target), _term(alias=other)]
    collect(session, doc, items, {}, focused=True)
    session.commit()
    _queue(client, 4)
    entry = client.post(DICTIONARY, json={
        "fact_type": "symptom", **target, "alias": PHRASE,
    }).raise_for_status().json()
    remaining = _queue(client, 3)
    assert not any(h["proposal"].get("alias_candidate", {}).get("code") == target["code"] for h in remaining)
    assert not any(entry["id"] in str(h) for h in remaining)
    _login(client, session, "эксперт")
    client.post(DICTIONARY + "/" + entry["id"] + "/decision", json={"status": "rejected"}).raise_for_status()
    _queue(client, 4)


def test_dismiss_is_private_to_one_chart_but_dictionary_is_shared(client, engine, session):
    upload(client, TEXT + ".")
    work(engine)
    upload(client, TEXT + " вчера.", code="OtherTest")
    work(engine)
    for doc in session.scalars(select(Document)):
        collect(session, doc, [_term()], {}, focused=True)
    session.commit()
    (first,) = _queue(client, 1)
    url = "/api/patients/OtherTest/assistant/hints"
    (second,) = client.get(url).raise_for_status().json()["hints"]
    body = {"decision": "dismiss", "revision": first["revision"]}
    assert client.post(url + "/" + first["id"], json=body).status_code == 409
    client.post(flow.HINTS + "/" + first["id"], json=body).raise_for_status()
    _queue(client, 0)
    assert client.get(url).json()["hints"] == [second]
    client.post(DICTIONARY, json={"fact_type": "symptom", "label": PHRASE}).raise_for_status()
    assert client.get(url).json() == {"pending": 0, "hints": []}
