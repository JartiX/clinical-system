"""Устойчивые ключи утверждений и точные позиции цитат в исходных фрагментах."""

import hashlib
import json

from ..models import Document, FactSource


def fact_key(value: dict, document_key: str) -> str:
    """Объединяем только совпадающие утверждения об одном событии, сохраняем каждую цитату."""
    parts = {
        k: value.get(k)
        for k in (
            "fact_type",
            "code",
            "negated",
            "author",
            "date",
            "precision",
            "uncertain",
            "intent",
            "action",
            "amount",
            "unit",
            "dose",
            "frequency",
            "end_date",
            "duration_days",
            "reason",
            "derived",
            "comparator",
            "missing",
            "date_approximate",
        )
    }
    if not parts["code"]:
        parts["label"] = value["label"].casefold()
    for field in (
        "since",
        "dose_fraction",
        "strength",
        "end_precision",
        "prior_dose",
        "reference_text",
        "reference_unit",
        "qt_ms",
        "heart_rate",
        "unit_inferred",
        "qualitative",
        "measurement_context",
        "specimen",
        "result_status",
    ):
        if value.get(field) is not None:
            parts[field] = value[field]
    if not parts["date"] or parts["precision"] != "day":
        parts["document"] = document_key
    for field in ("measurement_position", "subject_position", "term_position", "event_position"):
        if field in value:
            parts["document"] = document_key
            parts[field] = value[field]
    if "term_position" in value:
        # Публикация термина не создаёт вторую запись рядом с уже проверенной цитатой.
        from ..extraction.catalog import term_key

        parts = {
            "document": document_key,
            "term_position": value["term_position"],
            "literal": term_key(value.get("term_candidate") or value["term_literal"]),
            "fact_type": value["fact_type"],
        }
    # Если срок уже учтён в днях, сохраняем прежний ключ явной длительности.
    if value.get("duration_text") and not value.get("duration_days"):
        parts["duration_text"] = value["duration_text"]
    if value.get("intake_period") is not None:
        parts["intake_period"] = value["intake_period"]
    body = json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()
    return "extracted:" + hashlib.sha256(body).hexdigest()


def source_key(src: FactSource):
    return src.fragment_id, src.quote_start, src.quote_end


def nested_quotes(a: FactSource, b: FactSource) -> bool:
    return a.fragment_id == b.fragment_id and (
        a.quote_start <= b.quote_start
        and b.quote_end <= a.quote_end
        or b.quote_start <= a.quote_start
        and a.quote_end <= b.quote_end
    )


def evidence(doc: Document, item: dict) -> list[FactSource]:
    result = {}
    for span in item.get("evidence") or [item]:
        start, end = span["start"], span["end"]
        if not (0 <= start < end <= len(doc.text)) or not doc.text[start:end].strip():
            return []
        # Привязка по точным смещениям, без поиска первого похожего фрагмента.
        matched = False
        for frag in doc.fragments:
            a, b = max(start, frag.start_offset), min(end, frag.end_offset)
            if a >= b:
                continue
            quote = doc.text[a:b]
            if frag.text[a - frag.start_offset : b - frag.start_offset] != quote:
                return []
            result[frag.id, a, b] = FactSource(fragment_id=frag.id, quote_start=a, quote_end=b, quote=quote)
            matched = True
        if not matched:
            return []
    return list(result.values())
