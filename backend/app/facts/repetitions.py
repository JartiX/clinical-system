"""Сопоставление формулировок без изменения записей, дат и клинических решений."""

import hashlib
import json
import re
from collections import defaultdict

from sqlalchemy import select

from ..extraction.rules import _actions, _fold, _matches
from ..models import IngestionRun

# Различия этих свойств важнее похожести фраз. Даты документов показываем рядом,
# а различающиеся даты события из текста не считаем повтором.
_FIELDS = (
    "fact_type",
    "code",
    "label",
    "author",
    "subject",
    "intent",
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
    "end_date",
    "since",
    "end_precision",
    "comparator",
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


def _identifier(records):
    # Решение врача относится к конкретным версиям и фрагментам. Новый источник
    # должен открыть сравнение заново, сохранённый ответ не содержит текстов.
    body = sorted((r["fact_id"], r["fragment_id"], r["start"], r["end"]) for r in records)
    return hashlib.sha256(json.dumps(body).encode()).hexdigest()


def _occurrences(items):
    for item in items:
        if item.get("derived") or item.get("missing") or item.get("review_reason") or item["status"] == "rejected":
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


def groups_for(items):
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
            if distinct and record["doc_id"] == distinct[-1]["doc_id"] and record["start"] < distinct[-1]["end"]:
                continue
            distinct.append(record)
        if len(distinct) < 2:
            continue
        same = len({_quote_key(r["quote"]) for r in distinct}) == 1
        result.append(
            {
                "id": _identifier(distinct),
                "kind": "wording" if same else "similar",
                "entries": [{"fact_id": r["fact_id"], "source": r["source"]} for r in distinct],
            }
        )
    return result


def compare_records(session, patient_id, items):
    groups = groups_for(items)
    if not groups:
        return []
    by_id = {item["id"]: item for item in items}
    remaining = {group["id"]: group for group in groups}
    history = session.scalars(
        select(IngestionRun)
        .where(
            IngestionRun.patient_id == patient_id,
            IngestionRun.kind == "comparison_review",
        )
        .order_by(IngestionRun.finished_at.desc(), IngestionRun.id.desc())
    )
    for run in history:
        group = remaining.pop(run.report["group_id"], None)
        if group is not None:
            group["decision"] = run.report["decision"]
            group["reviewer"] = run.agent
            group["reviewed_at"] = run.finished_at.isoformat()
            group["revision"] = str(run.id)
        if not remaining:
            break
    for group in groups:
        for fact_id in {r["fact_id"] for r in group["entries"]}:
            by_id[fact_id].setdefault("comparisons", []).append(
                {
                    "id": group["id"],
                    "kind": group["kind"],
                    "decision": group.get("decision"),
                }
            )
    return groups
