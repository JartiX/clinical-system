"""Сверка записей одной карты без заключений о диагнозе или причинах."""

from collections import defaultdict

from ..extraction.measurements import normalized_unit
from ..facts.medication import daily_count, dose_key, medication_state

MAX_REVIEW_FACTS = 12

GAPS = {
    "date": "Нет точной даты",
    "uncertain": "В источнике есть оговорка",
    "unit": "Единица измерения взята из справочника",
    "missing": "Нет значения измерения",
    "dose": "Доза не указана",
    "mention": "Препарат только упомянут",
}

_OVERLAPPING = {
    "amount": "За один период есть разные значения. Сверьте время и условия измерения.",
    "frequency": "За один период указана разная частота приёма. Сверьте режим по источникам.",
}


def _gaps(item):
    if (
        not item.get("date") or item.get("precision") != "day" or item.get("date_approximate")
        or item.get("intake_period") == "past" and item.get("date_origin") == "document"
    ):
        yield "date"
    if item.get("uncertain"):
        yield "uncertain"
    if item.get("unit_inferred"):
        yield "unit"
    if item.get("missing"):
        yield "missing"
    if item["fact_type"] == "medication":
        if item.get("action") in {None, "mention"}:
            yield "mention"
        elif medication_state(item) is True and not item.get("dose"):
            yield "dose"


def _observations(item):
    """Каждый ряд содержит только значения одного смысла и размерности."""
    kind = item["fact_type"]
    if kind == "medication":
        state = medication_state(item)
        if state is None:
            return
        basis = item["intent"], item.get("intake_period") == "past"
        yield ("intake", basis), state
        if not state:
            return
        if item.get("dose") and isinstance(key := dose_key(item["dose"]), tuple):
            yield ("dose", basis, *key[:2]), key[2]
        if count := daily_count(item.get("frequency"), (src["quote"] for src in item["sources"])):
            yield ("frequency", basis), count
    elif kind == "measurement":
        if (
            not item.get("unit_inferred")
            and item.get("unit")
            and not item.get("negated")
            and item.get("amount") is not None
            and not item.get("comparator")
            and not item.get("missing")
        ):
            yield ("amount", normalized_unit(item["unit"]), bool(item.get("derived"))), item["amount"]
    elif kind in {"symptom", "event", "diagnosis"}:
        yield ("polarity",), bool(item.get("negated"))


def _intervals(rows):
    """Пересекающиеся периоды не задают последовательность наблюдений."""
    current = []
    end = ""
    for value, item in rows:
        day = item["date"]
        if current and day > end:
            yield current
            current = []
        current.append((value, item))
        end = max(end, item.get("end_date") or day)
    if current:
        yield current


def _changes(series, issues):
    changes = []
    for key, rows in series.items():
        previous = None
        for period in _intervals(rows):
            if len({value for value, _ in period}) > 1:
                if message := _OVERLAPPING.get(key[0]):
                    issues.append(
                        {
                            "message": period[0][1]["label"] + " — " + message,
                            "kind": key[0],
                            "fact_ids": [f["id"] for _, f in period],
                        }
                    )
                previous = None
                continue
            value, item = period[0]
            if previous and previous[0] != value:
                changes.append({"kind": key[0], "fact_ids": [previous[1]["id"], item["id"]]})
            previous = period[-1]
    return changes


def _selection(items, issues, changes, gaps):
    """Сначала включаем целые пары для сверки. Отдельные записи нужны только для уточнений."""
    allowed = {
        f["id"]: f
        for f in items
        if f["status"] in {"confirmed", "corrected"}
        and not f.get("model_limit_reason")
        and not any(r.get("decision") != "separate" for r in f.get("comparisons", ()))
    }
    selected = set()
    task = None
    for kind, findings in (("discrepancies", issues), ("changes", reversed(changes))):
        for finding in findings:
            ids = set(finding["fact_ids"])
            if not ids.issubset(allowed) or len(ids | selected) > MAX_REVIEW_FACTS:
                continue
            selected.update(ids)
            task = task or kind
    if not task and not issues and not changes:
        # Назначение может совпасть с приёмом по дозе. Вопрос об исполнении
        # по-прежнему уместен, но это не расхождение.
        pair = {}
        for key, row in allowed.items():
            if (
                row["fact_type"] == "medication"
                and row.get("intake_period") != "past"
                and medication_state(row) is not None
                and key not in gaps.get("date", ())
            ):
                pair[row["intent"]] = key
        if len(pair) == 2:
            task = "discrepancies"
            selected.update(pair.values())
    if not task:
        candidates = {fid for ids in gaps.values() for fid in ids if fid in allowed}
        if not candidates:
            return None
        task = "clarify"
        selected.update([key for key in allowed if key in candidates][:MAX_REVIEW_FACTS])
    return {"ids": [key for key in allowed if key in selected], "task": task}


def _group(items, issues):
    items.sort(key=lambda i: (i.get("date") or "9999-12-31", i.get("start", 0), i["id"]))
    links = {
        ref["id"]: ref
        for row in items
        for ref in row.get("comparisons", [])
        if ref.get("decision") != "separate"
    }
    gaps = defaultdict(list)
    series = defaultdict(list)
    intentions = set()
    for item in items:
        missing = list(_gaps(item))
        for key in missing:
            gaps[key].append(item["id"])
        if any(ref["id"] in links for ref in item.get("comparisons", ())):
            continue
        if item.get("uncertain") or "date" in missing:
            continue
        if item.get("end_date") and item.get("end_precision", "day") != "day":
            gaps["date"].append(item["id"])
            continue
        for key, value in _observations(item):
            if key[0] == "intake" and item.get("intake_period") != "past":
                intentions.add(item["intent"])
            series[key].append((value, item))

    if len(items) == 1 and not gaps and not issues and not links:
        return None
    changes = _changes(series, issues)
    positions = {item["id"]: n for n, item in enumerate(items)}
    changes.sort(key=lambda row: positions[row["fact_ids"][-1]])
    return {
        "fact_ids": list(positions),
        "changes": changes,
        "conflicts": issues,
        "gaps": [{"message": GAPS[key], "fact_ids": keys} for key, keys in gaps.items()],
        "plan_and_actual": {"actual", "prescription"}.issubset(intentions),
        "repetitions": list(links.values()),
        "selection": _selection(items, issues, changes, gaps),
    }


def group_facts(facts: list[dict], conflicts: list[dict]) -> list[dict]:
    """Доступные записи только с одинаковым кодом и типом. Никакой склейки похожих слов."""
    buckets = defaultdict(list)
    keys = {}
    for row in facts:
        if (
            row["status"] == "rejected"
            or not row.get("sources")
            or not row.get("code")
            or row.get("subject", "patient") != "patient"
            or row.get("review_reason")
        ):
            continue
        key = row["fact_type"], row["code"]
        keys[row["id"]] = key
        buckets[key].append(row)
    by_key = defaultdict(list)
    for issue in conflicts:
        group_keys = {keys.get(fid) for fid in issue["fact_ids"]}
        if len(group_keys) == 1 and None not in group_keys:
            by_key[group_keys.pop()].append(issue)
    result = []
    for key, rows in buckets.items():
        if entry := _group(rows, by_key[key]):
            result.append((key, entry))
    result.sort(
        key=lambda x: (
            not x[1]["conflicts"],
            not x[1]["changes"],
            not x[1]["plan_and_actual"],
            not x[1]["gaps"],
            x[0],
        )
    )
    return [entry for _, entry in result]
