"""История назначений, сообщённого приёма и расхождения между источниками."""

from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta
from itertools import combinations

from .medication import (
    ACTIVE_ACTIONS,
    dose_key,
    frequency_key,
    historical_interval,
    medication_state,
)


def _when(fact: dict, end: bool = False) -> date | None:
    value = fact.get("end_date" if end else "date")
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _last_day(value: date, precision: str | None) -> date:
    if precision == "year":
        return value.replace(month=12, day=31)
    if precision == "month":
        return value.replace(day=monthrange(value.year, value.month)[1])
    return value


def _basis(fact: dict) -> str:
    if fact.get("intent") in {"prescription", "prescribed"} or fact.get("action") == "prescribed":
        return "prescribed"
    return "actual"


def _fact_ids(facts: list[dict]) -> list[str]:
    return list(dict.fromkeys(fact["id"] for fact in facts if fact.get("id")))


def _sort_key(fact: dict) -> tuple:
    return (
        _when(fact) or date.max,
        fact.get("action") == "stop",
        min((str(source.get("doc_date") or "") for source in fact.get("sources", [])), default=""),
        fact.get("start") or 0,
        fact.get("id") or "",
    )


def _estimated_end(fact: dict) -> date | None:
    """Срок относится к дате конкретного назначения, включая изменение дозы."""
    duration = fact.get("duration_days")
    start = _when(fact)
    if not start or fact.get("precision") != "day" or fact.get("date_approximate") or not duration or duration < 1:
        return None
    if fact["action"] not in {"start", "prescribed", "change"} and not fact.get("since"):
        return None
    if int(duration) != duration or duration - 1 > (date.max - start).days:
        return None
    return start + timedelta(days=duration - 1)


def _course(fact: dict, basis: str) -> dict:
    dated_start = fact["action"] in {"start", "prescribed"} or fact.get("since") or fact.get("end_date")
    return {
        "label": fact["label"],
        "code": fact.get("code"),
        "basis": basis,
        "start": fact.get("date") if dated_start else None,
        "end": None,
        "start_precision": fact.get("precision") if dated_start else "unknown",
        "end_precision": "unknown",
        "first_evidence_date": fact.get("date"),
        "last_evidence_date": fact.get("date"),
        "doses": [],
        "reason": None,
        "fact_ids": [],
        "periods": [],
        "dates_estimated": False,
    }


def _add_fact(course: dict, fact: dict) -> None:
    course["fact_ids"] = list(dict.fromkeys(course["fact_ids"] + _fact_ids([fact])))
    if fact.get("date"):
        course["first_evidence_date"] = course["first_evidence_date"] or fact["date"]
        course["last_evidence_date"] = fact["date"]
    if fact["action"] == "start" and not course["start"] and fact.get("date"):
        course["start"] = fact["date"]
        course["start_precision"] = fact.get("precision", "unknown")
    dose = fact.get("dose")
    periods = course["periods"]
    if dose and fact["action"] in ACTIVE_ACTIONS:
        same_dose = (
            periods
            and not periods[-1].get("interrupted")
            and dose_key(periods[-1]["dose"]) == dose_key(dose)
            and (
                not fact.get("frequency")
                or not periods[-1].get("frequency")
                or frequency_key(fact["frequency"]) == frequency_key(periods[-1]["frequency"])
            )
        )
        if same_dose:
            if fact.get("frequency"):
                periods[-1]["frequency"] = fact["frequency"]
            periods[-1]["fact_ids"] = list(dict.fromkeys(periods[-1]["fact_ids"] + _fact_ids([fact])))
            periods[-1]["last_evidence_date"] = fact.get("date") or periods[-1]["last_evidence_date"]
        else:
            if all(dose_key(dose) != dose_key(old_dose) for old_dose in course["doses"]):
                course["doses"].append(dose)
            if periods and fact.get("date") and fact["action"] == "change":
                periods[-1]["end"] = fact["date"]
                periods[-1]["end_precision"] = fact.get("precision", "unknown")
            periods.append(
                {
                    "dose": dose,
                    "start": fact.get("date"),
                    "start_precision": fact.get("precision", "unknown"),
                    "end": None,
                    "end_precision": "unknown",
                    "last_evidence_date": fact.get("date"),
                    "frequency": fact.get("frequency"),
                    "fact_ids": _fact_ids([fact]),
                }
            )
    if fact.get("duration_days"):
        course["duration_days"] = fact["duration_days"]
    explicit_end = fact.get("end_date") or (fact.get("date") if fact["action"] == "stop" else None)
    estimated_end = _estimated_end(fact)
    if explicit_end or estimated_end:
        course["end"] = explicit_end or estimated_end.isoformat()
        course["dates_estimated"] = not explicit_end
        course["end_precision"] = fact.get("end_precision") or fact.get("precision", "unknown")
        course["reason"] = fact.get("reason")
    if periods and course["end"]:
        periods[-1]["end"] = course["end"]
        periods[-1]["end_precision"] = course["end_precision"]


def _courses(group: list[dict], basis: str, gap_days: int) -> list[dict]:
    result = []
    current = None
    current_closed = False
    historical = False
    for fact in sorted(group, key=_sort_key):
        handling_start = fact["action"] in ACTIVE_ACTIONS
        was_past = historical
        historical = fact.get("intake_period") == "past"
        # Указанное начало нового этапа допускает склейку через короткий перерыв.
        # Обычное сообщение о приёме сейчас не устанавливает дату возобновления.
        if current and was_past != historical and (
            historical or not (fact["action"] == "start" or fact.get("since") or fact.get("end_date"))
        ):
            result.append(current)
            current = None
            current_closed = False
        if not current and not handling_start:
            if fact["action"] == "stop":
                current = _course(fact, basis)
            else:
                continue
        if current and current_closed and handling_start:
            new_start = _when(fact)
            ended_on = _when({"date": current["end"]})
            overlapping = bool(new_start and ended_on and new_start <= ended_on)
            documented_short_gap = bool(
                gap_days > 0
                and new_start
                and ended_on
                and current["end_precision"] == "day"
                and fact.get("precision") == "day"
                and 0 < (new_start - ended_on).days <= gap_days
            )
            if documented_short_gap:
                if current["periods"]:
                    current["periods"][-1]["interrupted"] = True
                current.update(end=None, end_precision="unknown", reason=None, dates_estimated=False)
                current.pop("duration_days", None)
                current_closed = False
            elif not overlapping:
                result.append(current)
                current = None
                current_closed = False
        if current is None:
            current = _course(fact, basis)
        _add_fact(current, fact)
        if fact["action"] == "stop" or current["end"]:
            current_closed = True
    if current is not None:
        result.append(current)
    return result


def _same_source(left: dict, right: dict) -> bool:
    left_docs = {source.get("doc_id") for source in left.get("sources", []) if source.get("doc_id")}
    right_docs = {source.get("doc_id") for source in right.get("sources", []) if source.get("doc_id")}
    return bool(left_docs.intersection(right_docs))


def _span(fact: dict) -> tuple[date, date] | None:
    start = _when(fact)
    if start is None or fact.get("date_approximate") or fact.get("precision") in {"approximate", "unknown"}:
        return None
    end = _when(fact, end=True)
    if end:
        return start, _last_day(end, fact.get("end_precision"))
    return start, _last_day(start, fact.get("precision"))


def _overlap(left: dict, right: dict) -> bool:
    left_span = _span(left)
    right_span = _span(right)
    return bool(left_span and right_span and max(left_span[0], right_span[0]) <= min(left_span[1], right_span[1]))


def _with_plan_ends(group: list[dict]) -> list[dict]:
    """Передать срок назначения последующим изменениям без собственного срока."""
    result = []
    end = None
    for fact in group:
        if _basis(fact) == "prescribed":
            start = _when(fact)
            if fact["action"] != "change" or not start or (end and start > end):
                end = None
            if explicit := _when(fact, end=True):
                end = _last_day(explicit, fact.get("end_precision"))
            elif fact["action"] in ACTIVE_ACTIONS:
                end = _estimated_end(fact) or end
                if end:
                    fact = dict(fact, end_date=end.isoformat(), end_precision="day")
        result.append(fact)
    return result


def _periods_cover(group: list[dict], planned: dict, observation: dict) -> bool:
    """Назначение действует как последнее датированное указание до наблюдения."""
    plan_date = _when(planned)
    observation_date = _when(observation)
    plan_end = _when(planned, end=True)
    if not _span(planned) or not _span(observation) or plan_date is None or observation_date is None:
        return False
    if observation_date < plan_date:
        return _overlap(planned, observation)
    if plan_end and observation_date > _last_day(plan_end, planned.get("end_precision")):
        return False
    if planned.get("precision") != "day" or observation.get("precision") != "day":
        return _overlap(planned, observation)
    return not any(
        later is not planned
        and _basis(later) == "prescribed"
        and later.get("action") != "not_taking"
        and (later.get("dose") or later.get("action") in {"stop", "start"})
        and (later_date := _when(later)) is not None
        and (plan_date < later_date <= observation_date or (
            later["action"] == "stop" and plan_date == later_date
        ))
        for later in group
    )


def _medication_conflicts(group: list[dict]) -> list[dict]:
    # При неизменной дозе и отсутствии отрицаний не нужно попарно сравнивать все визиты.
    if not any(item["action"] == "not_taking" for item in group):
        doses = {dose_key(item["dose"]) for item in group if item.get("dose")}
        if len(doses) < 2:
            return []
    conflicts = {}
    plans = _with_plan_ends(group)
    for (left, left_plan), (right, right_plan) in combinations(zip(group, plans, strict=True), 2):
        same_basis = _basis(left) == _basis(right)
        if (
            same_basis
            and right["action"] == "change"
            and left["action"] in ACTIVE_ACTIONS
            and left.get("precision") == right.get("precision") == "day"
            and left.get("date") != right.get("date")
        ):
            # Изменение в течение курса заменяет ранее указанную дозу.
            continue
        if (
            same_basis
            and _same_source(left, right)
            and left.get("author") == right.get("author")
            and {left["action"], right["action"]}.intersection({"start", "change", "stop"})
        ):
            continue
        if all(fact["action"] in ACTIVE_ACTIONS and fact.get("dose") for fact in (left, right)):
            a, b = dose_key(left["dose"]), dose_key(right["dose"])
            # Например, количество таблеток и массу нельзя сравнить без пересчёта.
            if not isinstance(a, tuple) or not isinstance(b, tuple) or a[:2] != b[:2] or a == b:
                continue
            same_time = _overlap(left, right)
            if not same_basis:
                planned, observation = (left_plan, right) if _basis(left) == "prescribed" else (right_plan, left)
                same_time = _periods_cover(plans, planned, observation)
            if same_time:
                key = (
                    "dose",
                    left.get("date"),
                    a,
                    right.get("date"),
                    b,
                )
                conflict = conflicts.setdefault(
                    key,
                    {
                        "message": f"{left['label']} — дозы в источниках различаются ({left['dose']} и {right['dose']})",
                        "kind": "dose",
                        "fact_ids": [],
                    },
                )
                conflict["fact_ids"] = list(dict.fromkeys(conflict["fact_ids"] + _fact_ids([left, right])))
        elif {left["action"], right["action"]}.intersection({"not_taking"}):
            absent, active = (left, right) if left["action"] == "not_taking" else (right, left)
            if active["action"] not in ACTIVE_ACTIONS:
                continue
            same_time = _overlap(absent, active)
            if _basis(active) == "prescribed" and _basis(absent) == "actual":
                same_time = _periods_cover(plans, left_plan if active is left else right_plan, absent)
            if same_time:
                message = (
                    "сообщено об отсутствии приёма при действующем назначении"
                    if not same_basis
                    else "источники расходятся о фактическом приёме"
                )
                key = ("intake", active.get("date"), absent.get("date"), same_basis)
                conflict = conflicts.setdefault(
                    key,
                    {
                        "message": f"{left['label']} — {message}",
                        "kind": "intake",
                        "fact_ids": [],
                    },
                )
                conflict["fact_ids"] = list(dict.fromkeys(conflict["fact_ids"] + _fact_ids([left, right])))
    return list(conflicts.values())


def _finding_conflicts(group: list[dict]) -> list[dict]:
    if len({bool(item.get("negated")) for item in group}) < 2:
        return []
    return [
        {
            "message": f"{left['label']} — наличие признака в источниках указано по-разному",
            "kind": "negation",
            "fact_ids": _fact_ids([left, right]),
        }
        for left, right in combinations(group, 2)
        if bool(left.get("negated")) != bool(right.get("negated"))
        and _overlap(left, right)
        and not (_same_source(left, right) and left.get("author") == right.get("author"))
    ]


def _medication_courses(medications: dict, gap_days: int) -> list[dict]:
    courses = []
    for group in medications.values():
        for basis in ("prescribed", "actual"):
            usable = [fact for fact in group if _basis(fact) == basis and fact["action"] != "not_taking"]
            courses.extend(_courses(usable, basis, gap_days))
    return sorted(
        courses,
        key=lambda course: (
            course["start"] or course["first_evidence_date"] or "9999",
            course["label"],
            course["basis"],
        ),
    )


def _exclusion_reason(fact: dict) -> str | None:
    if fact.get("status") == "rejected":
        return "rejected"
    if (
        fact.get("subject", "patient") != "patient" or fact.get("review_reason") == "subject"
        or fact.get("model_subject") in {"other", "unclear"}
    ):
        return "subject"
    if issue := fact.get("quality_issue"):
        return issue
    if fact.get("model_suggestion") or fact.get("review_advice"):
        return "proposal"
    if fact.get("uncertain"):
        return "uncertain"
    if not fact.get("sources"):
        return "no_source"
    if fact.get("action") == "not_taking" and fact.get("intent") == "actual":
        return "not_taking"
    if fact.get("negated"):
        return "negated"
    if (
        medication_state(fact) is None
        or fact.get("action") == "taking" and fact.get("intent") != "actual"
        or fact.get("action") == "prescribed" and fact.get("intent") != "prescription"
    ):
        return "action"
    if fact.get("intake_period") == "past" and not historical_interval(fact):
        return "historical_interval"
    # Общая отметка о сверке допускает предварительный показ однозначной записи.
    if fact.get("review_reason") not in {None, "meaning"}:
        return "meaning"
    return None


def course_views(facts: list[dict], *, gap_days: int = 0) -> dict:
    """Курсы для проверки карты. Использование этой сводки ограничено вкладкой курсов."""
    preliminary = defaultdict(list)
    verified = defaultdict(list)
    excluded = []
    for fact in facts:
        if fact["fact_type"] != "medication":
            continue
        if reason := _exclusion_reason(fact):
            excluded.append({"fact_id": fact["id"], "reason": reason})
            continue
        key = fact.get("code") or fact["label"].casefold()
        preliminary[key].append(fact)
        if fact.get("status") in {"confirmed", "corrected"} and not fact.get("review_reason"):
            verified[key].append(fact)
    return {
        "preliminary": _medication_courses(preliminary, gap_days),
        "verified": _medication_courses(verified, gap_days),
        "excluded": excluded,
    }


def summarize(facts: list[dict], *, gap_days: int = 0) -> dict:
    """Сгруппировать действующие кандидаты и отметить несовпадающие утверждения."""
    medications = defaultdict(list)
    findings = defaultdict(list)
    for fact in facts:
        if (
            fact.get("status") == "rejected" or fact.get("uncertain") or fact.get("review_reason")
            or fact.get("subject", "patient") != "patient"
        ):
            continue
        key = fact.get("code") or fact["label"].casefold()
        if fact["fact_type"] == "medication":
            # Неизвестные границы прошлого приёма остаются в истории фактов.
            if fact.get("intake_period") == "past" and not historical_interval(fact):
                continue
            if medication_state(fact) is not None:
                medications[key].append(fact)
        elif fact["fact_type"] in {"diagnosis", "symptom", "event"}:
            findings[(fact["fact_type"], key)].append(fact)
    conflicts = []
    for group in medications.values():
        group.sort(key=_sort_key)
        conflicts.extend(_medication_conflicts(group))
    for group in findings.values():
        conflicts.extend(_finding_conflicts(sorted(group, key=_sort_key)))
    return {"courses": _medication_courses(medications, gap_days), "conflicts": conflicts}
