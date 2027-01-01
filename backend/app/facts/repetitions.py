"""Сопоставление формулировок без изменения записей, дат и клинических решений."""

import hashlib
import json
import re
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import aliased

from ..extraction.medication_actions import _actions
from ..extraction.term_matching import _fold, _matches
from ..models import Fact, IngestionRun

# Различия этих свойств важнее похожести фраз. Даты документов показываем рядом,
# а различающиеся даты события из текста не считаем повтором.
_FIELDS = (
    "fact_type",
    "code",
    "label",
    "author",
    "subject",
    "intent",
    "intake_period",
    "action",
    "amount",
    "unit",
    "dose",
    "frequency",
    "prior_dose",
    "strength",
    "dose_fraction",
    "reason",
    "duration_days",
    "duration_text",
    "end_date",
    "since",
    "end_precision",
    "comparator",
    "measurement_context",
    "specimen",
    "result_status",
    "negated",
    "uncertain",
    "qualitative",
    "reference_text",
    "reference_unit",
    "unit_inferred",
    "date_approximate",
    "precision",
)
_PARTS = re.compile(r"[^\W\d_]+|\d+(?:[.,]\d+)?|[^\w\s]", re.UNICODE)


def _signature(item):
    key = tuple(item.get(k) if k != "subject" else item.get(k) or "patient" for k in _FIELDS)
    return (*key, item.get("date") if item.get("date_origin") != "document" else None)


def _quote_key(quote):
    return " ".join(quote.casefold().split()).strip(" .")


def _fingerprint(quote, item):
    # Перестановка слов допустима только как подсказка. Сохраняем знаки сравнения,
    # единицы, числа и глаголы, в том числе отрицания.
    if len(quote) > 800:
        return None
    tokens = _PARTS.findall(quote)
    if len(tokens) < 3 or len(tokens) > 160:
        return None
    # Сопоставляем известные синонимы и глаголы только для одного препарата.
    # Дополнительные числа, отрицания и уточнения обстоятельств сохраняем.
    if item["fact_type"] == "medication" and item.get("dose"):
        folded = _fold(quote)
        concepts = _matches(folded)
        actions = _actions(folded)
        if (
            len(concepts) == len(actions) == 1
            and concepts[0].term.code == item.get("code")
            and (actions[0].action == item.get("action") and actions[0].intent == item.get("intent"))
        ):
            for hit in sorted([actions[0], concepts[0]], key=lambda span: span.start, reverse=True):
                folded = folded[: hit.start] + " " + folded[hit.end :]
            tokens = [t for t in _PARTS.findall(folded) if t not in {"я", "по", ","}]
    # Не переставляем числа. В частности, две пары давления могут отличаться
    # только порядком значений, не все из которых разобраны в структуру.
    numeric = tuple(t for t in tokens if t[0].isdigit() or t in {"<", ">", "≤", "≥", "/", "−"})
    return numeric, tuple(sorted(tokens))


def _identifier(records, origins):
    # У смены только статуса проверки остаются прежние факт и фрагменты.
    # Любая новая цитата, правка или другая версия источника меняет состав группы.
    body = sorted(
        (origins.get(r["fact_id"], r["fact_id"]), r["fragment_id"], r["start"], r["end"]) for r in records
    )
    return hashlib.sha256(json.dumps(body).encode()).hexdigest()


def _occurrences(items):
    for item in items:
        if (
            item.get("derived")
            or item.get("missing")
            or item.get("review_reason")
            or item["status"] == "rejected"
        ):
            continue
        for index, src in enumerate(item["sources"]):
            if not src["quote"].strip():
                continue
            # Заголовок с датой исследования и вопрос без ответа — часть доказательства,
            # но сами по себе не являются повтором результата.
            if (
                item["fact_type"] == "measurement"
                and not item.get("qualitative")
                and not re.search(r"\d", src["quote"])
            ):
                continue
            if (
                len(item["sources"]) > 1
                and item["fact_type"] == "measurement"
                and not any(hit.term.code == item.get("code") for hit in _matches(_fold(src["quote"])))
            ):
                continue
            if (
                len(item["sources"]) > 1
                and item.get("source_method") == "model"
                and src["quote"].rstrip().endswith("?")
            ):
                continue
            yield (
                item,
                {
                    "fact_id": item["id"],
                    "source": index,
                    "doc_id": src["doc_id"],
                    "fragment_id": src["fragment_id"],
                    "start": src["start"],
                    "end": src["end"],
                    "doc_date": src["doc_date"],
                    "quote": src["quote"],
                },
            )


def groups_for(items, origins=None):
    grouped = defaultdict(list)
    for item, entry in _occurrences(items):
        quote = _quote_key(entry["quote"])
        if len(quote) < 6:
            continue
        grouped[_signature(item), _fingerprint(quote, item) or quote].append(entry)
    result = []
    for records in grouped.values():
        if len(records) < 2:
            continue
        # Вложенные цитаты одного и того же фрагмента не создают новую встречу.
        records.sort(key=lambda r: (r["doc_date"] or "9999", r["doc_id"], r["start"], -r["end"]))
        distinct = []
        for record in records:
            if (
                distinct
                and record["doc_id"] == distinct[-1]["doc_id"]
                and record["start"] < distinct[-1]["end"]
            ):
                continue
            distinct.append(record)
        if len(distinct) < 2:
            continue
        same = len({_quote_key(r["quote"]) for r in distinct}) == 1
        result.append(
            {
                "id": _identifier(distinct, origins or {}),
                "kind": "wording" if same else "similar",
                "entries": [{"fact_id": r["fact_id"], "source": r["source"]} for r in distinct],
            }
        )
    return result


def _legacy_confirmations(session, patient_id):
    """Раньше повторное принятие создавало версии без ссылки на исходную сверку."""
    previous = aliased(Fact)
    rows = session.execute(
        select(Fact.id, Fact.supersedes_id, Fact.value, previous.value, IngestionRun.finished_at)
        .join(IngestionRun, IngestionRun.id == Fact.ingestion_run_id)
        .join(previous, previous.id == Fact.supersedes_id)
        .where(
            Fact.patient_id == patient_id,
            previous.patient_id == patient_id,
            IngestionRun.patient_id == patient_id,
            Fact.logical_key == previous.logical_key,
            Fact.data_class == previous.data_class,
            Fact.version == previous.version + 1,
            Fact.confirmation_status == "confirmed",
            previous.confirmation_status.in_(("unconfirmed", "confirmed")),
            IngestionRun.kind == "fact_review",
            IngestionRun.status == "done",
            IngestionRun.finished_at.is_not(None),
            ~IngestionRun.report.has_key("comparison_origin"),
        )
    )
    ignored = {
        "reviewer",
        "review_note",
        "model_suggestion",
        "review_advice",
        "model_subject",
        "negation_scope",
        "alias_candidate",
    }
    return {
        str(key): (str(parent), at)
        for key, parent, current, prior, at in rows
        if not prior.get("review_reason")
        and all(current.get(k) == prior.get(k) for k in (current.keys() | prior.keys()) - ignored)
    }


def _previous_identifiers(group, by_id, origins, transitions):
    # Воспроизводим только существовавшие сочетания версий в обратном порядке.
    # Хеш проверяет совпадение всех неизменяемых фрагментов и границ цитат.
    records = []
    changes = []
    for entry in group["entries"]:
        key = entry["fact_id"]
        source = by_id[key]["sources"][entry["source"]]
        records.append({"fact_id": key, **source})
    for key in {entry["fact_id"] for entry in group["entries"]}:
        cursor = origins.get(key, key)
        while cursor in transitions:
            cursor, at = transitions[cursor]
            changes.append((at, key, cursor))
    versions = {r["fact_id"]: origins.get(r["fact_id"], r["fact_id"]) for r in records}
    for _, key, parent in sorted(changes, reverse=True):
        versions[key] = parent
        yield _identifier(records, versions)


def compare_records(session, patient_id, items):
    origins = {
        str(key): origin
        for key, origin in session.execute(
            select(Fact.id, IngestionRun.report["comparison_origin"].astext)
            .join(IngestionRun, IngestionRun.id == Fact.ingestion_run_id)
            .where(
                Fact.patient_id == patient_id,
                Fact.is_current,
                Fact.confirmation_status == "confirmed",
                IngestionRun.kind == "fact_review",
                IngestionRun.report.has_key("comparison_origin"),
            )
        )
    }
    groups = groups_for(items, origins)
    if not groups:
        return []
    by_id = {item["id"]: item for item in items}
    history = session.scalars(
        select(IngestionRun)
        .where(
            IngestionRun.patient_id == patient_id,
            IngestionRun.kind == "comparison_review",
            IngestionRun.status == "done",
        )
        .order_by(IngestionRun.finished_at.desc(), IngestionRun.id.desc())
    )
    decisions = {}
    for run in history:
        decisions.setdefault(run.report["group_id"], run)
    transitions = None
    for group in groups:
        run = decisions.get(group["id"])
        ids = {e["fact_id"] for e in group["entries"]}
        if (
            not run
            and decisions
            and any(by_id[key]["status"] == "confirmed" and key not in origins for key in ids)
        ):
            if transitions is None:
                transitions = _legacy_confirmations(session, patient_id)
            older = _previous_identifiers(group, by_id, origins, transitions)
            run = next((decisions[key] for key in older if key in decisions), None)
        if run:
            group["decision"] = run.report["decision"]
            group["reviewer"] = run.agent
            group["reviewed_at"] = run.finished_at.isoformat()
            group["revision"] = str(run.id)
        for fact_id in ids:
            by_id[fact_id].setdefault("comparisons", []).append(
                {
                    "id": group["id"],
                    "kind": group["kind"],
                    "decision": group.get("decision"),
                }
            )
    return groups
