"""Сверка с заранее размеченными синтетическими случаями через реальное хранилище."""

import json
import re
from pathlib import Path

import pytest
from sqlalchemy import select

from app.facts.overview import overview
from app.ingest.pipeline import IncomingFile, ingest_files
from app.models import Patient
from app.rdf.export import export_patient, validate_graph


def _label(name):
    # В независимой разметке встречаются полное название и сокращение одного понятия.
    aliases = {
        "хроническая обструктивная болезнь лёгких": "хобл",
        "сахарный диабет 2-го типа": "сахарный диабет 2 типа",
    }
    return aliases.get(name.casefold(), name.casefold())


def _matches(expected, actual, doc_id):
    if "label" in expected and _label(expected["label"]) != _label(actual["label"]):
        return False
    if any(expected.get(k) != actual.get(k) for k in ("fact_type", "date", "negated")):
        return False
    # В ранней разметке для «50 мг в сутки» записана только масса. Проверяем и массу, и период.
    dose = expected.get("dose")
    if (
        dose
        and not dose.endswith("/сут")
        and any(
            re.search(re.escape(dose) + r"\s+в\s+(?:день|сутки)\b", s["quote"])
            for s in actual["sources"]
            if s["doc_id"] == doc_id
        )
    ):
        dose += "/сут"
    if dose != actual.get("dose"):
        return False
    # Допуск половины последнего разряда только для расчётной величины.
    tolerance = 0.050001 if actual.get("derived") else 0
    if "amount" in expected and (
        actual.get("amount") is None or abs(actual["amount"] - expected["amount"]) > tolerance
    ):
        return False
    return any(s["doc_id"] == doc_id and expected["evidence"] in s["quote"] for s in actual["sources"])


@pytest.mark.parametrize(
    ("filename", "size", "count"),
    [
        ("extraction_cases.json", 10, 32),
        ("unseen_documents.json", 8, 22),
        ("clinical_review_cases.json", 12, 31),
    ],
)
def test_synthetic_cases(session, content, filename, size, count):
    path = Path(__file__).parent / "fixtures" / filename
    cases = json.loads(path.read_text(encoding="utf-8"))
    matched = expected_total = predicted = 0
    misses, extras = [], []
    for case in cases:
        files = []
        docs = {}
        for i, doc in enumerate(case["documents"]):
            title = "беседа" if doc["doc_type"] == "interview_transcript" else "консультация"
            name = f"{title} {doc['date']} {i}.txt"
            files.append(IncomingFile(name, doc["text"].encode()))
            docs[name] = doc
        code = case["id"]
        run = ingest_files(session, code, files, data_class="synthetic", content=content)
        session.commit()
        by_id = {f["documents"][0]["id"]: docs[f["file"]] for f in run.report["files"]}
        patient = session.scalar(select(Patient).where(Patient.code == code))
        view = overview(session, patient)
        assert not view["failed"] and not view["pending"]
        assert bool(view["conflicts"]) == case.get("conflict", False), code
        assert validate_graph(export_patient(session, code))["conforms"], code
        facts = view["facts"]
        predicted += len(facts)
        for f in facts:
            assert f["sources"]
            for src in f["sources"]:
                doc = by_id[src["doc_id"]]
                assert doc["text"][src["start"] : src["end"]] == src["quote"] != ""
                if doc["doc_type"] == "interview_transcript":
                    assert f["author"] == "patient"
        for doc_id, doc in by_id.items():
            for expected in doc["expected"]:
                expected_total += 1
                match = next((f for f in facts if _matches(expected, f, doc_id)), None)
                if match is None:
                    misses.append((code, expected))
                else:
                    matched += 1
                    facts.remove(match)
        extras.extend((code, f["label"]) for f in facts)
    print(f"Случаев {len(cases)}, верно {matched}, лишних {len(extras)}, пропущено {len(misses)}")
    assert len(cases) == size and expected_total == count
    if misses or extras:
        print(misses, extras)
    assert matched == predicted == expected_total, (misses, extras)
