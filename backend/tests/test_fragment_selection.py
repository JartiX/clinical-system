"""Подбор фрагментов карты на синтетических данных."""

from datetime import date
from itertools import combinations

from app.assistant.fragment_selection import batches


def _row(key, text, *, doc=None, ordinal=0, day=None, topics=(), intents=(), kind="note"):
    return {
        "fragment_id": key,
        "doc_id": doc or key,
        "text": text,
        "type": kind,
        "date": date(2026, 3, day) if day else None,
        "ordinal": ordinal,
        "start": ordinal * 100,
        "topics": set(topics),
        "intents": set(intents),
    }


def _ids(groups):
    return [{row["fragment_id"] for row in group} for group in groups]


def test_prioritizes_distant_prescription_and_actual_use_with_adjacent_context():
    rows = [
        _row("plan", "Назначено 50 мг.", doc="d1", day=1, kind="prescription",
             topics=["medication:drug"], intents=["prescription"]),
        _row("context", "После еды, вечером.", doc="d1", ordinal=1, day=1),
        *[_row(f"middle{i}", "Самочувствие обычное.", day=2) for i in range(25)],
        _row("actual", "Принимала только 25 мг.", day=18,
             topics=["medication:drug"], intents=["actual"]),
    ]

    assert {"plan", "context", "actual"} <= _ids(batches(rows))[0]


def test_uses_text_for_related_fragments_with_no_facts():
    rows = [
        _row("earlier", "Отмечает необычное сердцебиение.", day=2),
        *[_row(f"middle{i}", "Самочувствие обычное.") for i in range(15)],
        _row("later", "Сердцебиение вечером больше не беспокоит.", day=19),
    ]

    assert {"earlier", "later"} <= _ids(batches(rows))[0]


def test_prefers_changed_values_and_opposite_statements_within_topic():
    rows = [
        _row("normal", "Принимает 10 мг", day=2,
             topics=["medication:drug"], intents=["actual"]),
        _row("repeated", "Принимает 10 мг", day=2,
             topics=["medication:drug"], intents=["actual"]),
        _row("changed", "Больше не принимает 20 мг", day=2,
             topics=["medication:drug"], intents=["actual"]),
    ]
    # При таком объёме каждая совместимая группа содержит ровно два отрывка.
    for row in rows:
        row["text"] += " " * 4800

    assert _ids(batches(rows))[0] == {"normal", "changed"}


def test_uses_neighboring_phrases_when_there_are_no_shared_topics_or_words():
    rows = [
        _row("other", "Расписание выдано."),
        _row("question", "Когда впервые заметили?", doc="conversation"),
        _row("answer", "Вчера около полудня.", doc="conversation", ordinal=1),
    ]

    assert {"question", "answer"} <= _ids(batches(rows))[0]


def test_bounds_each_group_preserves_sources_and_avoids_repeated_pairs():
    rows = [
        _row(str(i), "Пример" * 250, topics=["measurement:synthetic"], day=i + 1)
        for i in range(27)
    ]
    original_by_id = {row["fragment_id"]: row for row in rows}

    groups = batches(rows)

    assert len(groups) == 3
    assert groups == batches(rows)
    assert len(set.union(*_ids(groups))) > len(groups[0])
    pairs = set()
    for group in groups:
        assert 2 <= len(group) <= 12
        assert sum(len(row["text"]) for row in group) <= 14000
        assert all(row is original_by_id[row["fragment_id"]] for row in group)
        indices = [int(row["fragment_id"]) for row in group]
        assert indices == sorted(set(indices))
        group_pairs = set(combinations(indices, 2))
        assert pairs.isdisjoint(group_pairs)
        pairs.update(group_pairs)


def test_handles_empty_and_impossible_groups_and_finds_the_only_feasible_pair():
    too_long = _row("one", "А" * 14000)
    small = _row("two", "Б" * 7000)
    another = _row("three", "В" * 7000)
    assert batches([]) == []
    assert batches([too_long]) == []
    assert batches([too_long, small, small]) == []
    assert batches([small, too_long, another]) == [[small, another]]
