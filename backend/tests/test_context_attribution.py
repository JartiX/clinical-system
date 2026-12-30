"""Проверка автора, адресата и субъекта на вымышленных источниках."""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.assistant.hints import collect
from app.assistant.plans import digest
from app.extraction.rules import extract
from app.extraction.subject_context import patient_subject_supported
from app.models import AssistantHint, Document, Fact

from . import test_assistant_workflows as flow
from .test_facts_api import BASE, upload, work

client = flow.client


def _item(text, phrase=None, **changes):
    phrase = phrase or text
    start = text.index(phrase)
    return {
        "start": start,
        "end": start + len(phrase),
        "author": "clinician",
        "subject": "unclear",
        "model_subject": "patient",
        "review_reason": "subject",
        "fact_type": "symptom",
        "label": "Дрожание век",
        "negated": False,
        "source_method": "model",
        "uncertain": False,
        "precision": "unknown",
        **changes,
    }


@pytest.mark.parametrize(
    "sentence,code,expected",
    [
        ("Тревога появляется, когда у брата тремор.", "anxiety", True),
        ("Тревога появляется, когда у брата тремор.", "tremor", False),
        ("Тревога возникает, когда у сестры тревога.", "anxiety", False),
        ("У матери бессонница, после чего появилась тревога.", "insomnia", False),
        ("Бессонница связана с болезнью отца.", "insomnia", True),
        ("Отмечает тревогу, связанную с тремором брата.", "tremor", False),
    ],
)
def test_secondary_person_cannot_own_another_clause(sentence, code, expected):
    doc = SimpleNamespace(text=sentence, doc_type="progress_note")
    assert patient_subject_supported(doc, _item(sentence, code=code)) is expected


def test_explicit_actor_resets_previous_topic_without_erasing_other_facts():
    text = "Рассказ о сестре. После этого пациент заметил тремор."
    (fact,) = extract(text, None, "progress_note")
    assert not fact.get("review_reason") and fact["code"] == "tremor"
    text = "Рассказ о сестре. После этого у матери пациентки тремор."
    assert not extract(text, None, "progress_note")


@pytest.mark.parametrize(
    "text",
    [
        "Сестре рассказывает, что испытывает тревогу.",
        "Рассказала другу, что испытывает тревогу.",
        "Стал опасаться коллег, избегать встреч. Появилась тревога.",
        "О случившемся родителям не рассказал. Жалобы на тревогу.",
        "Осмотр врачей-специалистов. Жалобы на тревогу.",
        "Родителям говорит, что испытывает тревогу.",
        "Выписан в сопровождении старшей сестры. Жалобы на тревогу.",
        "Наблюдается у психотерапевта. У пациента тревога.",
        "У пациента страх людей и тревога.",
        "Острой психотики нет. Жалобы на тревогу.",
    ],
)
def test_family_as_recipient_or_companion(text):
    (fact,) = extract(text, None, "psychiatric_exam")
    assert fact["code"] == "anxiety" and not fact.get("review_reason")
    doc = SimpleNamespace(text=text, doc_type="psychiatric_exam")
    assert patient_subject_supported(
        doc, _item(text, "тревогу" if "тревогу" in text else "тревога")
    )


@pytest.mark.parametrize(
    "prefix",
    [
        "У матери ",
        "Со слов мамы, у ребёнка ",
        "Сестра говорит, что у неё ",
        "Сестре кажется, что у неё ",
        "У коллеги тремор. ",
        "Рассказал о приятеле. ",
        "Мать: У меня тремор. ",
        "У врача выявлено ",
        "У третьего лица ",
        "У ■■■ ",
        "Пациентка спрашивает, у неё ",
    ],
)
def test_second_opinion_cannot_override_another_person_or_hidden_source(prefix):
    text = prefix + "дрожание век"
    doc = SimpleNamespace(text=text, doc_type="psychiatric_exam")
    assert not patient_subject_supported(doc, _item(text, "дрожание век"))


@pytest.mark.parametrize(
    "text,author,expected",
    [
        ("Пациент: У меня дрожание век.", "patient", True),
        ("Врач: У меня дрожание век.", "patient", False),
        ("Мать: У меня дрожание век.", "informant", False),
        ("Мать: У пациента дрожание век.", "informant", True),
        ("Дрожание век.", "patient", False),
        ("У меня дрожание век?", "patient", False),
        ("У меня дрожание век, а у вас?", "patient", False),
    ],
)
def test_speaker_and_question(text, author, expected):
    doc = SimpleNamespace(text=text, doc_type="interview_transcript")
    assert patient_subject_supported(doc, _item(text, author=author)) == expected


@pytest.mark.parametrize("negative", [False, True])
def test_recheck_keeps_warning_and_requires_clinician_review(
    client, session, engine, negative
):
    text = (
        "Сестре говорит, что " + ("не " if negative else "") + "замечает дрожание век"
    )
    upload(client, text)
    work(engine)
    doc = session.scalar(select(Document))
    scope = "denied" if negative else "affirmed"
    proposal = _item(
        text, quality_issue="incomplete", negated=negative, negation_scope=scope
    )
    assert len(collect(session, doc, [proposal], {}, focused=True)) == 1
    session.commit()
    (hint,) = client.get(flow.HINTS).raise_for_status().json()["hints"]
    assert hint["kind"] == "proposal" and hint["action"] == "add"
    fields = hint["proposal"]
    assert fields["subject"] == "patient" and fields["review_reason"] == "meaning"
    assert fields["negated"] is negative and fields["quality_issue"] == "incomplete"
    assert fields["author"] == "clinician" and fields["negation_scope"] == scope
    assert not session.scalar(select(Fact))
    client.post(
        flow.HINTS + "/" + hint["id"],
        json={
            "decision": "add",
            "revision": hint["revision"],
        },
    ).raise_for_status()
    (created,) = client.get(BASE + "/facts").json()["facts"]
    assert created["status"] == "unconfirmed" and created["review_reason"] == "meaning"


def test_selection_of_another_person_survives_changed_model_only(
    client, session, engine
):
    text = "У сестры дрожание век"
    upload(client, text)
    work(engine)
    doc = session.scalar(select(Document))
    proposal = _item(text, model_subject="unclear")
    assert collect(session, doc, [proposal], {}, focused=True)
    session.commit()
    (hint,) = client.get(flow.HINTS).json()["hints"]
    assert hint["action"] == "patient"
    client.post(
        flow.HINTS + "/" + hint["id"],
        json={
            "decision": "other",
            "revision": hint["revision"],
        },
    ).raise_for_status()
    session.expire_all()
    repeated = dict(proposal, model_subject="patient", quality_issue="subject")
    assert not collect(session, doc, [repeated], {}, focused=True)
    assert session.scalar(select(AssistantHint)).decision == "other"
    assert not session.scalar(select(Fact))


def test_prior_subject_review_and_current_proposal_have_one_identity(
    client, session, engine
):
    text = "Сестре говорит, что замечает дрожание век"
    upload(client, text)
    work(engine)
    doc = session.scalar(select(Document))
    payload = _item(text)
    entry = AssistantHint(
        document_id=doc.id,
        proposal=payload,
        kind="context",
        digest=digest("context", None, payload),
    )
    session.add(entry)
    session.commit()
    (before,) = client.get(flow.HINTS).json()["hints"]
    assert before["proposal"]["subject"] == "patient" and before["kind"] == "proposal"
    assert collect(session, doc, [payload], {}, focused=True) == [str(entry.id)]
    session.commit()
    assert len(list(session.scalars(select(AssistantHint)))) == 1
    assert session.scalar(select(AssistantHint)).proposal["subject"] == "unclear"
    assert client.get(BASE + "/facts").json()["assistant_pending"] == 1
    assert client.get(flow.HINTS).json()["hints"] == [before]
