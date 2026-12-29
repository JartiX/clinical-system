"""Сопоставление связанных записей без генерации новых клинических утверждений."""

from datetime import date

import pytest

from app.assistant.grouping import group_facts
from app.assistant.review import _differences
from app.extraction.rules import extract
from app.facts.courses import summarize
from app.facts.medication import daily_count
from app.facts.model_fields import fact_records
from app.models import Fact, FactSource

from . import test_facts_api
from .test_facts_api import BASE, upload, work

client = test_facts_api.client


def _entry(key, day, **fields):
    return {
        "id": key,
        "status": "confirmed",
        "sources": [{"doc_id": key, "quote": "Пример"}],
        "author": "patient",
        "label": "Пример",
        "code": "A",
        "date": day,
        "precision": "day",
        "fact_type": "medication",
        "action": "taking",
        "intent": "actual",
        "negated": False,
        "dose": "50 мг",
        **fields,
    }


def _group(*items):
    conflicts = summarize(list(items))["conflicts"]
    (group,) = group_facts(list(items), conflicts)
    return group


@pytest.mark.parametrize(
    "value", ["0,05 г", "50000 мкг", "50 mg", "50 мг/сут", "1 таб.", "5 мл", "часть таблетки"]
)
def test_equivalent_and_incompatible_doses_do_not_show_a_change(value):
    first = _entry("first", "2026-02-01")
    later = _entry("later", "2026-02-03", dose=value)
    group = _group(later, first)
    assert not group["changes"] and not group["conflicts"]
    assert group["fact_ids"] == ["first", "later"]


@pytest.mark.parametrize("action", ["stop", "prescribed", "taking", "change"])
def test_negated_action_is_not_a_change(action):
    start = _entry("one", "2026-03-01")
    not_done = _entry("two", "2026-03-05", negated=True, action=action, dose="25 мг")
    group = _group(start, not_done)
    assert not group["changes"] and not group["plan_and_actual"]
    assert not list(_differences({"type": "medication", **start}, {"type": "medication", **not_done}))


def test_contradiction_is_not_treated_as_a_sequence():
    first = _entry("one", "2026-02-01", end_date="2026-02-06", end_precision="day")
    later = _entry("two", "2026-02-03", dose="10 мг")
    group = _group(first, later)
    assert not group["changes"] and group["conflicts"][0]["kind"] == "dose"
    later.update(date="2026-02-10", status="unconfirmed")
    later_stopped = _entry("stop", "2026-02-14", dose=None, action="not_taking", negated=True)
    group = _group(later_stopped, first, later)
    assert group["changes"] == [
        {"kind": "dose", "fact_ids": ["one", "two"]},
        {"kind": "intake", "fact_ids": ["two", "stop"]},
    ]


def test_plan_and_report_are_two_independent_series():
    plan = _entry("plan", "2026-01-01", action="prescribed", intent="prescription")
    actual = _entry("report", "2026-01-05", dose="25 мг")
    group = _group(plan, actual)
    assert group["plan_and_actual"] and group["conflicts"] and not group["changes"]
    plan["date_approximate"] = True
    group = _group(plan, actual)
    assert not group["plan_and_actual"] and not group["conflicts"] and not group["changes"]
    assert group["gaps"][0]["fact_ids"] == ["plan"]


def test_daily_frequency_comparison_and_safe_fields():
    a = _entry("a", "2026-01-01", frequency="1 раз в сутки")
    b = _entry("b", "2026-01-04", frequency="дважды в день")
    c = _entry("c", "2026-01-05", frequency="2 р/д")
    assert _group(c, a, b)["changes"] == [{"kind": "frequency", "fact_ids": ["a", "b"]}]
    assert not daily_count("2 раза в сутки ПРИВАТНО")
    assert not daily_count("по необходимости")
    assert not daily_count("утром")
    fact = Fact(fact_type="medication", code="N06AB06", value=b, negated=False)
    assert fact_records({"F1": fact})["F1"]["times_per_day"] == 2
    fact.value = {**b, "frequency": "1 раз в день ПРИВАТНО"}
    record = fact_records({"F1": fact})["F1"]
    assert "times_per_day" not in record and "ПРИВАТНО" not in str(record)


@pytest.mark.parametrize(
    "patch",
    [
        {"date_approximate": True},
        {"precision": "month"},
        {"precision": "year"},
        {"uncertain": True},
        {"date": None},
        {"comparisons": [{"id": "a", "decision": "same_event"}]},
        {"comparisons": [{"id": "a", "decision": "unresolved"}]},
        {"comparisons": [{"id": "a"}]},
    ],
)
def test_unknown_or_repeated_event_is_not_a_change(patch):
    earlier = _entry("a", "2026-06-03")
    later = {**_entry("b", "2026-07-12", dose="100 мг"), **patch}
    assert not _group(earlier, later)["changes"]


def test_no_mixing_subjects_roles_or_unsubstantiated_information():
    entry = _entry("x", "2026-03-01")
    for patch in (
        {"subject": "other"},
        {"subject": "unclear"},
        {"review_reason": "meaning"},
        {"status": "rejected"},
        {"code": None},
        {"code": "B"},
        {"fact_type": "symptom"},
        {"sources": []},
    ):
        assert not group_facts([entry, {**entry, "id": "other", **patch}], [])
    actual = _entry("actual", "2026-03-02", dose="25 мг", comparisons=[{"id": "a", "decision": "separate"}])
    assert _group(entry, actual)["changes"]


def test_multiple_values_on_one_day_are_not_a_trend():
    def item(key, day, amount, **other):
        return _entry(key, day, fact_type="measurement", amount=amount, unit="мг/л", **other)

    a = item("a", "2026-02-01", 1)
    b = item("b", "2026-02-01", 2)
    c = item("c", "2026-02-02", 3)
    group = _group(a, b, c)
    assert group["conflicts"][0]["fact_ids"] == ["a", "b"]
    assert not group["changes"]
    for patch in (
        {"unit": "ммоль/л"},
        {"comparator": "<"},
        {"unit_inferred": True},
        {"derived": True},
        {"negated": True},
        {"missing": True},
    ):
        assert not _group(a, {**c, **patch})["changes"]
    assert _group(a, c)["changes"] == [{"kind": "amount", "fact_ids": ["a", "c"]}]


def test_local_grouping_preserves_the_records_and_does_not_need_a_model(client, engine):
    for day, text in enumerate(("Тремора нет.", "Отмечает тремор."), 1):
        upload(client, text, f"консультация 2025-03-0{day}.txt")
    work(engine)
    view = client.get(BASE + "/facts").raise_for_status().json()
    assert not view["model_available"]
    (group,) = view["related_groups"]
    assert group["changes"] == [{"kind": "polarity", "fact_ids": [f["id"] for f in view["facts"]]}]
    assert all(f["status"] == "unconfirmed" for f in view["facts"])
    assert not client.get(BASE + "/facts?verified_only=true").json()["related_groups"]


def test_preview_with_no_differences_needs_no_token(client, engine):
    upload(client, "Бессонница.")
    work(engine)
    (fact,) = client.get(BASE + "/facts").json()["facts"]
    path = "/api/facts/" + fact["id"] + "/review"
    approved = client.post(path, json={"status": "confirmed"}).raise_for_status().json()
    payload = {"task": "clarify", "fact_ids": [approved["id"]]}
    preview = client.post(BASE + "/assistant/review", json=payload).raise_for_status().json()
    assert preview["option_count"] == 0 and not preview["token"] and not preview["route"]


def test_automatic_selection_preserves_disputed_pair_and_excludes_ineligible_records():
    first = _entry("old1", "2026-01-01")
    second = _entry("old2", "2026-01-01", dose="100 мг")
    rest = [_entry(str(i), f"2026-01-{i:02}", dose=f"{i} мг") for i in range(2, 20)]
    group = _group(first, second, *rest)
    choice = group["selection"]
    assert choice["task"] == "discrepancies"
    assert choice["ids"][:2] == ["old1", "old2"]
    assert len(choice["ids"]) <= 12 < len(group["fact_ids"])
    second["status"] = "unconfirmed"
    rest[-1]["model_limit_reason"] = "Проверьте код"
    choice = _group(first, second, *rest)["selection"]
    assert choice["task"] == "changes"
    assert not set(choice["ids"]).intersection({"old1", "old2", rest[-1]["id"]})
    rest[0]["date"] = None
    rest[0]["precision"] = "unknown"
    choice = _group(first, second, rest[1], rest[2] | {"dose": rest[1]["dose"]})["selection"]
    assert not choice


def test_fully_valid_and_incomplete_measurements_are_separate_for_review():
    items = [
        _entry(str(i), f"2026-01-0{i}", fact_type="measurement", amount=i, unit="мг/л") for i in range(1, 4)
    ]
    items[1].update(amount=None, missing=True, model_limit_reason="Нет значения")
    group = _group(*items)
    assert group["selection"] == {"task": "changes", "ids": ["1", "3"]}
    assert group["gaps"][0]["fact_ids"] == ["2"]
    assert len(group["fact_ids"]) == 3


def test_automatic_selection_is_not_unrelated_to_the_conflict():
    unverified = _entry("a", "2026-01-01", status="unconfirmed", dose="10 мг")
    checked = _entry("b", "2026-01-01")
    other = _entry("c", "2026-02-01")
    assert _group(unverified, checked, other)["selection"] is None
    assert _group(_entry("a", None, precision="unknown"))["selection"] == {"ids": ["a"], "task": "clarify"}


@pytest.mark.parametrize(
    "phrase",
    [
        "1–2 раза в сутки",
        "до 2 раз в день",
        "2 раза в день по необходимости",
        "не более 2 раз в день",
        "от 1 до 2 раз в сутки",
        "2 раза в день, по требованию",
    ],
)
def test_frequency_with_qualifiers_is_not_an_exact_number(phrase):
    text = "Принимаю сертралин 50 мг " + phrase + "."
    (entry,) = extract(text, date(2026, 1, 1), "interview_transcript")
    assert entry["frequency"] == phrase
    assert daily_count(entry["frequency"]) is None
    old = Fact(
        fact_type="medication", code="N06AB06", value={**entry, "frequency": "2 раза в день"}, negated=False
    )
    old.sources.append(FactSource(quote=text))
    assert "times_per_day" not in fact_records({"F1": old})["F1"]


def test_same_day_discontinuation_does_not_imply_active_treatment():
    start = _entry("plan", "2026-03-01", intent="prescription", action="prescribed")
    stop = _entry("stop", "2026-03-01", intent="prescription", action="stop", dose=None)
    report = _entry("report", "2026-03-03", intent="actual", action="not_taking", negated=True, dose=None)
    assert not _group(start, stop, report)["conflicts"]
    assert _group(start, report)["conflicts"]


def test_intervening_observation_does_not_break_covering_period():
    period = _entry("a", "2026-03-01", end_date="2026-03-10", frequency="2 раза в день")
    middle = _entry("b", "2026-03-03", dose="10 мг", frequency="1 раз в день")
    later = _entry("c", "2026-03-04", frequency="2 раза в день")
    group = _group(period, middle, later)
    assert not group["changes"]
    found = {finding["kind"]: finding["fact_ids"] for finding in group["conflicts"]}
    assert found["frequency"] == ["a", "b", "c"] and found["dose"] == ["a", "b"]


@pytest.mark.parametrize(
    ("texts", "kind"),
    [
        (["Пульс 72 уд/мин.", "Пульс 82 уд/мин."], "amount"),
        (["Принимаю сертралин 50 мг 1 раз в день.", "Принимаю сертралин 50 мг 2 раза в день."], "frequency"),
    ],
)
def test_conflicting_entries_require_review_in_every_view(client, engine, texts, kind):
    for i, phrase in enumerate(texts, 1):
        upload(client, phrase, f"консультация {i} 2026-03-01.txt")
    work(engine)
    view = client.get(BASE + "/facts").json()
    assert len(view["facts"]) == 2
    (group,) = view["related_groups"]
    assert group["conflicts"] == view["conflicts"] and group["conflicts"][0]["kind"] == kind
    assert not any(item["batch_eligible"] for item in view["facts"])
    batch = {"facts": [{"id": item["id"], "version": item["version"]} for item in view["facts"]]}
    assert client.post(BASE + "/facts/accept", json=batch).status_code == 409
