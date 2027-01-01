"""Сверка цепочек на синтетических источниках без запросов к поставщику."""

import json
import re
from datetime import date

import pytest

from app.assistant import chain_analysis
from app.model_gateway import GatewayError


def _row(identifier, text, *, doc="doc", ordinal=0, start=0, day=1, facts=None):
    return {
        "fragment_id": identifier, "doc_id": doc, "ordinal": ordinal, "start": start,
        "date": date(2026, 1, day), "type": "interview", "text": text, "facts": facts or [],
    }


def _parse(prompt):
    instructions, data = prompt.split("\nДАННЫЕ\n", 1)
    return instructions.splitlines()[0], json.loads(data)


def _answer(links):
    return json.dumps({"links": links}, ensure_ascii=False)


def _confirmed(group, data):
    return {
        "group": group["id"], "status": "confirmed", "kind": group["kind"],
        "explanation": ". ".join(f"Утверждение описано [{key}]" for key in group["sources"]) + ".",
        "excluded": [],
        "sources": [
            {"id": key, "sentences": [data["sources"][key]["sentences"][0]["id"]]} for key in group["sources"]
        ],
    }


def test_model_groups_seven_chains_and_checks_full_evidence_beyond_first_documents():
    rows = []
    for number in range(7):
        for day, text in enumerate((
            "Назначено 50 мг.", "Я остался на прежних 25 мг.", "Через неделю увеличил дозу до 50 мг.",
        ), 1):
            rows.append(_row(f"{number}-{day}", f"Режим {number}. {text}",
                             doc=f"{number}-{day}", start=11, day=day))
    for number in range(44):
        rows.append(_row(f"aux-{number}", f"Запись {number} без назначения.", ordinal=number, doc="other"))
    stages, visited = [], set()

    def complete(prompt):
        stage, data = _parse(prompt)
        stages.append(stage)
        if stage == "Чтение фрагментов":
            visited.update(item["text"] for item in data)
            return _answer([{"id": item["id"], "quote": item["text"], "signal": "plan_actual"}
                            for item in data if item["text"].startswith("Режим")])
        if stage == "Подбор групп":
            return _answer([
                {"kind": "plan_actual", "sources": [item["id"] for item in data if item["quote"].startswith(f"Режим {number}.")]}
                for number in range(7)
            ])
        assert stage == "Проверка групп"
        verified = []
        for group in data["groups"]:
            item = _confirmed(group, data)
            for source in item["sources"]:
                source["sentences"] = [part["id"] for part in data["sources"][source["id"]]["sentences"]]
            verified.append(item)
        return _answer(verified)

    result = chain_analysis.analyze(rows, complete, workers=3)
    assert visited == {row["text"] for row in rows}
    assert result["processed"] == {row["fragment_id"] for row in rows}
    assert result["discarded"] == result["failed_batches"] == 0
    assert len(result["links"]) == 7
    for link in result["links"]:
        assert "[s" not in link["explanation"]
        assert len(link["sources"]) == 3
        assert all(part["start"] == 11 for part in link["sources"])
    assert stages.index("Подбор групп") > max(i for i, stage in enumerate(stages) if stage == "Чтение фрагментов")


def test_read_requests_keep_context_and_reuse_unchanged_document():
    text = "Соседняя запись. " * 390 + "Уточнение в конце документа без извлечённых фактов."
    rows = [_row("left", "Про сертралин спрашивает врач.", doc="d"),
            _row("middle", text, doc="d", ordinal=1),
            _row("right", "Дальше обсуждали сон.", doc="d", ordinal=2)]
    calls = {}
    pending = []

    def complete(prompt):
        stage, data = _parse(prompt)
        assert stage == "Чтение фрагментов"
        pending.append(prompt)
        calls.setdefault(prompt, data)
        return _answer([])

    assert chain_analysis.analyze(rows, complete)["processed"] == {"left", "middle", "right"}
    original = pending[:]
    middle = [item["text"] for prompt in original for item in calls[prompt] if item["text"] in text]
    assert len(middle) > 1
    assert middle[0].startswith("Соседняя запись.") and middle[-1].endswith("извлечённых фактов.")
    assert middle[-1][:16] in middle[0]
    pending.clear()
    extra = _row("earlier", "Более ранняя запись.", doc="a")
    chain_analysis.analyze([extra, *reversed(rows)], complete)
    assert set(original) < set(pending)


@pytest.mark.parametrize("change", ["unknown_sentence", "different_source", "partial", "missing_verdict", "reject"])
def test_verification_rejects_unproven_evidence_and_requires_verdict_for_every_group(change):
    rows = [_row("left", "Пациент не принимал препарат. Позднее был контроль."),
            _row("right", "Врач назначил препарат.", ordinal=1),
            _row("third", "Родственник о приёме не знает.", ordinal=2)]

    def complete(prompt):
        stage, data = _parse(prompt)
        if stage == "Чтение фрагментов":
            return _answer([{"id": item["id"], "quote": item["text"].split(".")[0] + ".", "signal": "topic"}
                            for item in data])
        if stage == "Подбор групп":
            return _answer([{"kind": "plan_actual", "sources": [item["id"] for item in data]}])
        (group,) = data["groups"]
        entry = _confirmed(group, data)
        if change == "unknown_sentence":
            entry["sources"][0]["sentences"] = ["q-invented"]
        if change == "different_source":
            entry["sources"][0]["sentences"] = entry["sources"][1]["sentences"]
        if change == "partial":
            entry["excluded"] = [entry["sources"].pop()["id"]]
        if change == "missing_verdict":
            return _answer([])
        if change == "reject":
            entry = {"group": group["id"], "status": "rejected", "reason": "uncertain"}
        return _answer([entry])

    result = chain_analysis.analyze(rows, complete)
    assert result["links"] == []
    assert result["processed"] == {"left", "right", "third"}
    assert result["discarded"] == (change != "reject")
    assert result["failed_batches"] == 0


def test_batch_failure_does_not_remove_successful_document():
    rows = [_row("okay", "Есть сведения."), _row("failing", "Сведения недоступны.", doc="other")]

    def complete(prompt):
        if "недоступны" in prompt:
            raise GatewayError("unavailable")
        return _answer([])

    assert chain_analysis.analyze(rows, complete) == {
        "links": [], "processed": {"okay"}, "discarded": 0, "failed_batches": 1,
    }


def test_numbered_sentence_keeps_negation_and_uses_absolute_coordinates():
    left = "Сначала обсуждали сон. Пациент не принимал препарат. Позднее был контроль."
    right = "Врач назначил препарат."
    rows = [_row("left", left, start=80), _row("right", right, ordinal=1, start=180)]

    def complete(prompt):
        stage, data = _parse(prompt)
        if stage == "Чтение фрагментов":
            return _answer([{"id": item["id"], "quote": "принимал препарат" if item["text"] == left else right,
                             "signal": "plan_actual"} for item in data])
        if stage == "Подбор групп":
            return _answer([{"kind": "plan_actual", "sources": [item["id"] for item in data]}])
        (group,) = data["groups"]
        entry = _confirmed(group, data)
        for source in entry["sources"]:
            source["sentences"] = [part["id"] for part in data["sources"][source["id"]]["sentences"]
                                   if "препарат" in part["text"]]
        return _answer([entry])

    (link,) = chain_analysis.analyze(rows, complete)["links"]
    parts = {item["fragment_id"]: item for item in link["sources"]}
    assert left[parts["left"]["start"] - 80:parts["left"]["end"] - 80] == "Пациент не принимал препарат."
    assert parts["right"] == {"fragment_id": "right", "start": 180, "end": 180 + len(right)}


def test_large_map_queries_every_page_pair_and_reassembles_overlapping_proposals(monkeypatch):
    monkeypatch.setattr(chain_analysis, "_MAP_CONTEXT", len(chain_analysis._MAP) + 580)
    rows = [_row(f"row-{i}", f"Тема {i}.", ordinal=i, doc="doc") for i in range(6)]
    seen_pairs, verified_sizes = set(), []

    def complete(prompt):
        stage, data = _parse(prompt)
        if stage == "Чтение фрагментов":
            return _answer([{"id": item["id"], "quote": item["text"], "signal": "topic"} for item in data])
        if stage == "Подбор групп":
            seen = {int(re.search(r"\d+", item["quote"]).group()) for item in data}
            seen_pairs.update((a, b) for a in seen for b in seen if a < b)
            references = [item["id"] for item in data if item["quote"] in {"Тема 0.", "Тема 2.", "Тема 4."}]
            return _answer([{"kind": "reference", "sources": references}] if len(references) >= 2 else [])
        verified_sizes.extend(len(group["sources"]) for group in data["groups"])
        return _answer([_confirmed(group, data) for group in data["groups"]])

    result = chain_analysis.analyze(rows, complete)
    assert len(seen_pairs) == 15
    assert max(verified_sizes) == 3
    assert any(len(link["sources"]) == 3 for link in result["links"])
    assert result["failed_batches"] == 0
