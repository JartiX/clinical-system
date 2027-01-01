"""Цитаты из нескольких файлов и история решений на синтетических данных."""

import pytest
from sqlalchemy import select

from app.extraction.pipeline import extract_patient, refresh
from app.facts.courses import summarize
from app.facts.repository import as_dict, load_facts, review_fact
from app.facts.schema import Review
from app.files import delete_file, restore_file, retract_file
from app.ingest.pipeline import IncomingFile, ingest_files
from app.models import Fact, FactSource, Patient, SourceFile


@pytest.mark.parametrize("decision", [None, "confirmed", "rejected"])
def test_base_dictionary_keeps_a_previous_term_at_the_same_position(session, content, monkeypatch, decision):
    from app.extraction.rules import extract

    text = "Беспокоит сонливость."
    # Загрузка уже запускает правила. В исходном словаре термина ещё нет.
    monkeypatch.setattr("app.extraction.pipeline.extract", lambda *_: [])
    run = ingest_files(
        session, "TEST-T", [IncomingFile("запись.txt", text.encode())], data_class="synthetic", content=content
    )
    patient = session.get(Patient, run.patient_id)
    original = {
        "label": "сонливость", "term_candidate": "сонливость", "term_position": text.index("сонливость"),
        "fact_type": "symptom", "author": "clinician", "precision": "unknown", "start": 0, "end": len(text),
        "source_method": "model", "review_reason": "meaning", "subject": "patient",
    }
    assert not load_facts(session, patient.id)
    monkeypatch.setattr("app.extraction.pipeline.route_for", lambda _: object())
    monkeypatch.setattr("app.extraction.pipeline.model_candidates", lambda *_, discovery: ([original], 0))
    extract_patient(session, patient, use_model=True)
    (prior,) = load_facts(session, patient.id)
    assert prior.value["term_candidate"] == "сонливость"
    if decision:
        prior = review_fact(session, prior.id, Review(status=decision, reviewer="Врач", verified_context=True))
    monkeypatch.setattr("app.extraction.pipeline.extract", extract)
    extract_patient(session, patient)
    (current,) = load_facts(session, patient.id)
    assert current.logical_key == prior.logical_key
    assert current.confirmation_status == (decision or "unconfirmed")
    if decision:
        assert current.id == prior.id
    else:
        assert current.code == "sleepiness" and current.value["review_reason"] == "meaning"


def test_missing_term_only_after_full_repeat(session, content, monkeypatch):
    source = "Слышится шелест в ушах."
    run = ingest_files(
        session, "TEST-R", [IncomingFile("запись.txt", source.encode())], data_class="synthetic", content=content
    )
    patient = session.get(Patient, run.patient_id)
    item = {
        "label": "шелест в ушах", "term_candidate": "шелест в ушах", "term_position": source.index("шелест"),
        "fact_type": "symptom", "author": "patient", "precision": "unknown", "start": 0, "end": len(source),
        "source_method": "model", "review_reason": "meaning", "subject": "patient",
    }
    results = [item]
    monkeypatch.setattr("app.extraction.pipeline.route_for", lambda _: object())
    monkeypatch.setattr("app.extraction.pipeline.model_candidates", lambda *_, discovery: (results, 0))

    def run_again(**options):
        extract_patient(session, patient, **options)
        (fact,) = load_facts(session, patient.id)
        assert fact.sources[0].quote == source
        return fact

    first = run_again(use_model=True)
    results.clear()
    assert run_again().id == first.id
    assert run_again(use_model=True, model_documents=set()).id == first.id
    missing = run_again(use_model=True)
    assert missing.version == first.version + 1 and missing.value["quality_issue"] == "not_repeated"
    assert run_again().id == run_again(use_model=True).id == missing.id
    results.append(item)
    returned = run_again(use_model=True)
    assert returned.version == missing.version + 1 and "quality_issue" not in returned.value
    results.clear()
    missing = run_again(use_model=True)
    confirmed = review_fact(session, missing.id, Review(status="confirmed", reviewer="Врач", verified_context=True))
    assert "quality_issue" not in confirmed.value and run_again(use_model=True).id == confirmed.id


@pytest.fixture
def shared_fact(session, content, monkeypatch):
    files = [
        IncomingFile(f"консультация 2025-03-10 {letter}.txt", f"Синтетическое событие {letter}.".encode())
        for letter in "AB"
    ]
    run = ingest_files(session, "SYN-S", files, data_class="synthetic", content=content)
    patient = session.get(Patient, run.patient_id)
    calls = []

    def proposals(doc, gateway, candidates, *, discovery):
        assert not candidates
        calls.append(doc.id)
        return [
            {
                "fact_type": "event",
                "label": "Событие",
                "date": "2025-03-10",
                "precision": "day",
                "author": "clinician",
                "source_method": "model",
                "start": 0,
                "end": len(doc.text),
            }
        ], 0

    monkeypatch.setattr("app.extraction.pipeline.route_for", lambda _: object())
    monkeypatch.setattr("app.extraction.pipeline.model_candidates", proposals)
    extract_patient(session, patient, use_model=True)
    (fact,) = load_facts(session, patient.id)
    assert len(fact.sources) == 2
    a, b = session.scalars(select(SourceFile).order_by(SourceFile.file_name))
    yield fact, a, b
    assert len(calls) == 2


@pytest.mark.parametrize("removed", ["A", "B"])
def test_restore_shared_model_evidence_then_delete(session, shared_fact, removed):
    fact, a, b = shared_fact
    review_fact(session, fact.id, Review(status="confirmed", reviewer="Первый"))
    retract_file(session, a.id, "Проверка", "А")
    (single,) = load_facts(session, fact.patient_id)
    assert [s.quote for s in single.sources] == ["Синтетическое событие B."]
    review_fact(session, single.id, Review(status="rejected", reviewer="Второй"))
    session.commit()
    session.expire_all()
    restore_file(session, a.id, "А")
    (restored,) = load_facts(session, fact.patient_id)
    assert {s.quote for s in restored.sources} == {"Синтетическое событие A.", "Синтетическое событие B."}
    assert (restored.confirmation_status, restored.value["reviewer"]) == ("rejected", "Второй")

    deleted, kept = (a, "B") if removed == "A" else (b, "A")
    delete_file(session, deleted.id, "Ошибка", deleted.file_name, "А")
    (current,) = load_facts(session, fact.patient_id)
    assert [s["quote"] for s in as_dict(current)["sources"]] == [f"Синтетическое событие {kept}."]
    assert (current.confirmation_status, current.value["reviewer"]) == ("rejected", "Второй")
    session.commit()
    session.expire_all()
    assert not session.scalar(select(Fact.id).where(~Fact.sources.any()))
    assert set(session.scalars(select(FactSource.quote))) == {f"Синтетическое событие {kept}."}


def test_missing_shared_model_fact_keeps_only_active_sources(session, shared_fact, monkeypatch):
    fact, a, _ = shared_fact
    monkeypatch.setattr("app.extraction.pipeline.model_candidates", lambda *_, discovery: ([], 0))
    extract_patient(session, session.get(Patient, fact.patient_id), use_model=True)
    (missing,) = load_facts(session, fact.patient_id)
    assert missing.supersedes_id == fact.id and len(missing.sources) == 2
    assert missing.value["quality_issue"] == "not_repeated" and missing.value["review_reason"] == "meaning"
    retract_file(session, a.id, "Проверка", "А")
    (remaining,) = load_facts(session, fact.patient_id)
    assert [s.quote for s in remaining.sources] == ["Синтетическое событие B."]
    restore_file(session, a.id, "А")
    (restored,) = load_facts(session, fact.patient_id)
    assert len(restored.sources) == 2 and restored.value["quality_issue"] == "not_repeated"


def test_distinct_consultations_keep_separate_evidence(session, content):
    text = "Консультация кардиолога. Консультация офтальмолога. Консультация кардиолога."
    run = ingest_files(
        session, "TEST-CONS", [IncomingFile("запись.txt", text.encode())], data_class="synthetic", content=content
    )
    patient = session.get(Patient, run.patient_id)
    initial = load_facts(session, patient.id)
    assert sorted(len(f.sources) for f in initial) == [1, 2]
    assert all(len({s.quote for s in f.sources}) == 1 for f in initial)
    assert extract_patient(session, patient)["unchanged"] == 2
    assert {f.id for f in load_facts(session, patient.id)} == {f.id for f in initial}


def test_adjacent_result_fields_do_not_count_as_two_visits(session, content):
    source = "Исход госпитализации: выписан. Результат госпитализации: улучшение."
    run = ingest_files(
        session, "TEST-RESULT", [IncomingFile("запись.txt", source.encode())], data_class="synthetic", content=content
    )
    (event,) = load_facts(session, run.patient_id)
    assert len(event.sources) == 2 and event.value["review_reason"] == "meaning"
    assert "_outcome" not in event.value


def test_reviewed_evidence_does_not_regain_an_unrelated_previous_sentence(session, content, monkeypatch):
    from app.facts.repository import save_version
    from app.models import IngestionRun

    text = "Соседняя фраза. Приём препарата."
    pos = text.index("Приём")
    item = {
        "fact_type": "medication", "code": "drug", "label": "Препарат", "author": "clinician",
        "precision": "unknown", "negated": False, "uncertain": False, "start": pos, "end": len(text),
        "subject": "unclear", "review_reason": "subject",
        "evidence": [{"start": 0, "end": pos - 1}, {"start": pos, "end": len(text)}],
    }
    monkeypatch.setattr("app.extraction.pipeline.extract", lambda *_: [item.copy()])
    run = ingest_files(
        session, "TEST-CTX", [IncomingFile("запись.txt", text.encode())], data_class="synthetic", content=content
    )
    patient = session.get(Patient, run.patient_id)
    (original,) = load_facts(session, patient.id)
    review = IngestionRun(patient_id=patient.id, kind="extraction_review", agent="Проверка", status="done")
    session.add(review)
    session.flush()
    value = {**original.value, "review_reason": "meaning", "subject": "patient"}
    primary = [s for s in original.sources if s.quote_start == pos]
    saved = save_version(session, review, original.logical_key, patient.data_class, value, primary, original)
    session.flush()
    extract_patient(session, patient)
    (current,) = load_facts(session, patient.id)
    assert current.id == saved.id and [z.quote for z in current.sources] == [text[pos:]]


def test_reclassified_mention_leaves_its_old_group_only_once(session, content, monkeypatch):
    phrases = ("Приём препарата.", "Приём препарата в плане.")
    source = " ".join(phrases)
    split = False

    def proposals(*_):
        return [
            {
                "fact_type": "medication", "code": "drug", "label": "Препарат", "author": "clinician",
                "precision": "unknown", "negated": False, "uncertain": False, "review_reason": "meaning",
                "start": source.index(phrase), "end": source.index(phrase) + len(phrase),
                **({"intent": "prescription"} if split and i else {"quality_issue": "action"} if not split else {}),
            }
            for i, phrase in enumerate(phrases)
        ]

    monkeypatch.setattr("app.extraction.pipeline.extract", proposals)
    run = ingest_files(
        session, "TEST-S", [IncomingFile("запись.txt", source.encode())], data_class="synthetic", content=content
    )
    patient = session.get(Patient, run.patient_id)
    (original,) = load_facts(session, patient.id)
    assert len(original.sources) == 2
    split = True
    extract_patient(session, patient)
    current = load_facts(session, patient.id)
    assert len(current) == 2
    assert {f.value.get("intent"): [s.quote for s in f.sources] for f in current} == {
        None: [phrases[0]], "prescription": [phrases[1]]
    }
    assert extract_patient(session, patient)["unchanged"] == 2


@pytest.mark.parametrize("method", ["rules", "model"])
def test_local_repeat_keeps_reviewed_label_and_detects_new_intent(session, content, monkeypatch, method):
    from app.facts.repository import save_version
    from app.models import IngestionRun

    source = "Запланировано событие."
    item = {
        "fact_type": "event", "code": "visit", "label": "Событие", "author": "clinician",
        "precision": "unknown", "negated": False, "uncertain": False, "start": 0, "end": len(source),
    }
    monkeypatch.setattr("app.extraction.pipeline.extract", lambda *_: [item.copy()])
    run = ingest_files(
        session, "TEST-Q", [IncomingFile("запись.txt", source.encode())], data_class="synthetic", content=content
    )
    patient = session.get(Patient, run.patient_id)
    (original,) = load_facts(session, patient.id)
    review = IngestionRun(patient_id=patient.id, kind="extraction_review", agent="Проверка", status="done")
    session.add(review)
    session.flush()
    value = {**original.value, "code": None, "label": "План события", "quality_issue": "action", "review_reason": "meaning"}
    value["source_method"] = method
    updated = save_version(session, review, original.logical_key, patient.data_class, value, original.sources, original)
    session.flush()
    for mode in (None, "prescription"):
        if mode:
            item["intent"] = mode
        report = extract_patient(session, patient)
        assert report["unchanged"] == 1 and not report["created"]
        (current,) = load_facts(session, patient.id)
        assert current.id == updated.id and current.value["label"] == "План события"

    # Новая автоматическая версия с уточнением не отменяет предыдущую сверку.
    item.update(intent="mention", model_suggestion={"intent": "prescription"}, review_reason="meaning")
    extract_patient(session, patient)
    (revised,) = load_facts(session, patient.id)
    assert revised.id != updated.id and revised.value["label"] == "План события"
    assert revised.value["model_suggestion"] == {"intent": "prescription"}
    for _ in range(2):
        repeat = extract_patient(session, patient)
        assert repeat["unchanged"] == 1 and not repeat["created"]
        (latest,) = load_facts(session, patient.id)
        assert latest.id == revised.id


def test_repeat_preserves_missing_quote_and_original_doubt(session, shared_fact, monkeypatch):
    fact, _, _ = shared_fact
    patient = session.get(Patient, fact.patient_id)
    full = True
    issue = True

    def proposals(doc, *_, discovery):
        if not full and doc.text.endswith("B."):
            return [], 0
        item = {**fact.value, "start": 0, "end": len(doc.text) - 1, "review_reason": "meaning"}
        if issue:
            item["quality_issue"] = "date"
        return [item], 0

    monkeypatch.setattr("app.extraction.pipeline.model_candidates", proposals)

    def repeat(**options):
        extract_patient(session, patient, **options)
        (current,) = load_facts(session, fact.patient_id)
        assert len(current.sources) == 2
        assert current.logical_key == fact.logical_key
        return current

    original = repeat(use_model=True)
    assert original.value["quality_issue"] == "date"
    full = issue = False
    missing = repeat(use_model=True)
    assert missing.value["quality_issue"] == "not_repeated" and missing.value["review_reason"] == "meaning"
    assert repeat().id == repeat(use_model=True).id == missing.id
    full = True
    returned = repeat(use_model=True)
    assert returned.value["quality_issue"] == "date"
    assert repeat(use_model=True).id == returned.id


def test_repeated_dose_and_document_date_keep_history_and_separate_denials(session, content, monkeypatch):
    text = "Синтетическое упоминание препарата 50 мг."
    run = ingest_files(
        session, "TEST-P", [IncomingFile("консультация 2025-03-10.txt", text.encode())],
        data_class="synthetic", content=content,
    )
    patient = session.get(Patient, run.patient_id)
    proposal = {
        "label": "Препарат", "code": "demo", "fact_type": "medication", "author": "clinician",
        "precision": "unknown", "start": 0, "end": len(text), "source_method": "model",
        "action": "taking", "intent": "actual",
    }
    results = [proposal]
    monkeypatch.setattr("app.extraction.pipeline.route_for", lambda _: object())
    monkeypatch.setattr("app.extraction.pipeline.model_candidates", lambda *_, discovery: (results, 0))

    def repeat():
        extract_patient(session, patient, use_model=True)
        return load_facts(session, patient.id)

    (first,) = repeat()
    proposal.update(start=text.index("препарата"), date="2025-03-10", precision="day", label="Тестовый препарат")
    (dated,) = repeat()
    assert dated.supersedes_id == first.id and dated.value["date"] == "2025-03-10"
    proposal.update(dose="50 мг")
    (dosed,) = repeat()
    assert dosed.supersedes_id == dated.id and dosed.value["dose"] == "50 мг"
    assert [f.id for f in load_facts(session, patient.id, key=first.logical_key)] == [dosed.id, dated.id, first.id]
    assert repeat()[0].id == dosed.id
    results.extend([
        {**proposal, "negated": True, "action": "not_taking"},
        {**proposal, "date": "2025-03-09"},
    ])
    assert {(f.value["date"], f.negated) for f in repeat()} == {
        ("2025-03-10", False), ("2025-03-10", True), ("2025-03-09", False)
    }
    assert len(repeat()) == 3


def test_missing_rules_require_review_and_never_retain_calculations(session, content, monkeypatch):
    text = "Принимает сертралин 50 мг. Рост 160 см. Вес 80 кг."
    run = ingest_files(
        session, "TEST-C", [IncomingFile("консультация 2025-03-10.txt", text.encode())],
        data_class="synthetic", content=content,
    )
    patient = session.get(Patient, run.patient_id)
    original = load_facts(session, patient.id)
    assert any(f.value.get("derived") for f in original)
    assert summarize([as_dict(f) for f in original])["courses"]
    monkeypatch.setattr("app.extraction.pipeline.route_for", lambda _: object())
    monkeypatch.setattr("app.extraction.pipeline.extract", lambda *_: [])
    monkeypatch.setattr("app.extraction.pipeline.model_candidates", lambda *_, discovery: ([], 0))
    extract_patient(session, patient, use_model=True)
    missing = load_facts(session, patient.id)
    assert {f.supersedes_id for f in missing} == {f.id for f in original if not f.value.get("derived")}
    assert all(f.value["quality_issue"] == "not_repeated" and f.value["review_reason"] for f in missing)
    assert not summarize([as_dict(f) for f in missing])["courses"]
    drug = next(f for f in missing if f.fact_type == "medication")
    with pytest.raises(ValueError, match="Подтвердите смысл"):
        review_fact(session, drug.id, Review(status="confirmed", reviewer="Врач"))


def test_restore_does_not_revive_retired_proposals(session, shared_fact):
    fact, a, _ = shared_fact
    # Историческая запись, снятая с показа до отзыва файла.
    fact.is_current = False
    session.flush()
    assert not load_facts(session, fact.patient_id)
    retract_file(session, a.id, "Проверка", "А")
    restore_file(session, a.id, "А")
    assert not load_facts(session, fact.patient_id)


def test_restore_recalculates_bmi_with_latest_measurement_decision(session, content):
    files = [
        IncomingFile(f"консультация 2025-03-10 {letter}.txt", f"{letter}. Рост 160 см. Вес 80 кг.".encode())
        for letter in "AB"
    ]
    run = ingest_files(session, "SYN-M", files, data_class="synthetic", content=content)
    extract_patient(session, session.get(Patient, run.patient_id))
    a, b = session.scalars(select(SourceFile).order_by(SourceFile.file_name))
    original = load_facts(session, run.patient_id)
    bmi = next(f for f in original if f.value.get("derived"))
    assert len(bmi.sources) == 4
    retract_file(session, a.id, "Проверка", "А")
    height = next(f for f in load_facts(session, run.patient_id) if f.value.get("amount") == 160)
    review_fact(session, height.id, Review(status="rejected", reviewer="Врач"))
    refresh(session, run.patient_id)
    assert not any(f.value.get("derived") for f in load_facts(session, run.patient_id))
    restore_file(session, a.id, "А")
    assert not any(f.value.get("derived") for f in load_facts(session, run.patient_id))
    delete_file(session, b.id, "Ошибка", b.file_name, "А")
    assert not any(f.value.get("derived") for f in load_facts(session, run.patient_id))
    delete_file(session, a.id, "Ошибка", a.file_name, "А")
    assert not session.scalar(select(Fact.id))
    assert not session.scalar(select(FactSource.id))
