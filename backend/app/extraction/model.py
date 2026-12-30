"""Разбор документа по перекрывающимся частям, точная привязка цитат и проверка контекста."""

import re

from ..config import settings
from ..facts.schema import Fields
from ..model_gateway import Gateway, GatewayError
from ..model_privacy import require_safe_text, screened_synthetic_text
from .language import (
    boundaries,
    conditional_event,
    needs_antecedent,
    reported_author,
    speaker,
    subject_of,
    third_party_reference,
)
from .language import language as _language
from .meaning import review_window
from .measurements import invalid_observation, study_lines, study_scopes
from .model_attributes import validate_attributes
from .model_context import check_scope, has_negation, resolve_assertion
from .model_request import request_extractions
from .rules import extract
from .subject_context import adjacent_subject, subject_evidence
from .term_matching import _fold
from .windows import SIZE, Window, subdivide, windows


def _conditional_advice(text: str) -> bool:
    """Для рекомендации проверить всю фразу, даже если модель выделила только следствие."""
    return any(conditional_event(match[0], text[match.end() :]) for match in re.finditer(r"\bпри\s+", text))


def _turn_author(text: str, start: int, window: Window, blocked_spans: list) -> str | None:
    """Проверить автора продолжения той же реплики без перехода на другую строку."""
    left = text.rfind("\n", 0, start) + 1
    if left < window.start or any(a < start and b > left for a, b in blocked_spans):
        return None
    role, body = speaker(_fold(text[left:start]))
    if ":" in body or reported_author(body):
        return None
    return role


def _check_context(text: str, start: int, end: int, fields: Fields):
    """Учесть явно указанного говорящего и другого субъекта слева от обрезанной цитаты."""
    rules = _language()
    left = max(text.rfind(delimiter, 0, start) for delimiter in "\n.!?;") + 1
    phrase = _fold(text[left:end])
    target = phrase
    for boundary in boundaries(phrase):
        if boundary.end() <= start - left and rules["new_subject"].match(phrase[boundary.end() :]):
            target = phrase[boundary.end() :]
    subject = subject_of(target, fields.author)
    if subject == "patient" and needs_antecedent(speaker(target)[1].strip(), fields.author):
        subject = "unclear"
    boundary = re.compile(r"[\n.!?;]").search(text, end - 1)
    if boundary and boundary[0] == "?":
        raise ValueError()
    tail = _fold(text[end : boundary.start() if boundary else None])
    if fields.fact_type in {"symptom", "event"} and _conditional_advice(phrase + tail):
        raise ValueError()
    if not fields.uncertain and rules["uncertainty"].search(target + tail):
        raise ValueError()
    role, _ = speaker(phrase)
    author = reported_author(phrase, role)
    if author and fields.author != author:
        raise ValueError()
    return subject


class InterruptedExtraction(GatewayError):
    """Успешные части можно сохранить, даже когда следующий запрос недоступен."""

    def __init__(self, reason: str, cursor: int, items: list[dict], discarded: int):
        super().__init__(reason)
        self.cursor = cursor
        self.items = items
        self.discarded = discarded


def model_candidates(
    doc, gateway: Gateway, local_candidates: list[dict] | None = None, *, focus: Window | None = None
) -> tuple[list[dict], int]:
    if doc.data_class != gateway.data_class:
        raise GatewayError("blocked")
    patient = getattr(doc, "patient", None)
    code = getattr(patient, "code", None)
    aliases = getattr(patient, "aliases", None) or ()
    outbound, hidden = doc.text, []
    if doc.data_class == "synthetic" and code and not focus:
        outbound, hidden = screened_synthetic_text(doc.text, code, aliases)
    else:
        require_safe_text(
            doc.text[focus.start : focus.end] if focus else doc.text, patient_code=code, aliases=aliases
        )
    items, discarded = [], 0
    lines = study_lines(_fold(doc.text))
    scopes = study_scopes(lines)
    ambiguous_spans = []
    blocked_spans = list(hidden)
    offset = 0
    for index, line in enumerate(lines):
        if scope := scopes.get(index):
            if scope.skip:
                blocked_spans.append((offset, offset + scope.skip))
            if scope.review:
                ambiguous_spans.append((offset, offset + len(line)))
        offset += len(line)
    if local_candidates is None:
        local_candidates = extract(doc.text, doc.doc_date, doc.doc_type)
    cursor = getattr(doc, "model_cursor", 0) or 0
    queue = [focus] if focus else list(reversed(list(windows(doc.text, cursor))))
    while queue:
        window = queue.pop()
        text = outbound[window.start : window.end]
        if not text.replace("■", "").strip():
            continue
        try:
            reserve = 2 if settings.model_review and not focus and settings.model_max_calls > 1 else 1
            if len(getattr(gateway, "calls", ())) + reserve > settings.model_max_calls:
                raise GatewayError("limit")
            if hidden:
                require_safe_text(text, patient_code=code, aliases=aliases)
            hits = request_extractions(doc, text, gateway, selection=window.selection)
            if hidden and getattr(gateway, "calls", None):
                gateway.calls[-1]["masked"] = True
        except GatewayError as exc:
            # Не зацикливаемся на границе партии, если ещё нет успешного ответа.
            if not focus and str(exc) == "invalid_response" and (parts := subdivide(outbound, window)):
                if getattr(gateway, "calls", None):
                    gateway.calls[-1]["subdivided"] = True
                if len(getattr(gateway, "calls", ())) >= settings.model_max_calls:
                    # При исчерпании партии после сохранённых фрагментов продолжаем
                    # автоматически. Повтор без продвижения привёл бы к вечному циклу.
                    if window.cursor > cursor:
                        raise InterruptedExtraction("limit", window.cursor, items, discarded) from None
                    raise InterruptedExtraction(str(exc), window.cursor, items, discarded) from None
                queue.extend(reversed(parts))
                continue
            raise InterruptedExtraction(str(exc), window.cursor, items, discarded) from None
        found, rejected = _validate_window(
            doc, window, hits, local_candidates, blocked_spans, ambiguous_spans
        )
        if settings.model_review and not focus:
            review_window(gateway, doc, window, text, found, local_candidates)
        items.extend(found)
        discarded += rejected
    return items, discarded


def _hit_span(text, window, hit, anchor):
    """Проверить дословную цитату или контекст повтора независимо от порядка ответа."""
    quote = hit.extraction_text
    if not quote or not quote.strip():
        raise ValueError()
    if anchor is not None:
        if not isinstance(anchor, str) or not len(quote) < len(anchor) <= SIZE:
            raise ValueError()
        first = text.find(anchor, window.start, window.end)
        offset = anchor.find(quote)
        if (
            first < 0
            or first != text.find(anchor)
            or first != text.rfind(anchor)
            or offset < 0
            or offset != anchor.rfind(quote)
        ):
            raise ValueError()
        if (first and text[first - 1].isalnum() and anchor[0].isalnum()) or (
            text[first + len(anchor) : first + len(anchor) + 1].isalnum() and anchor[-1].isalnum()
        ):
            raise ValueError()
        return first + offset, first + offset + len(quote)
    # При перестановке пунктов библиотека может не выровнять даже дословную
    # фразу. Позицию проверяем по оригиналу, включая повторы вне текущего окна.
    start = text.find(quote)
    if start < window.start or start + len(quote) > window.end or start != text.rfind(quote):
        raise ValueError()
    return start, start + len(quote)


def _validate_window(doc, window: Window, hits, local_candidates, blocked_spans, ambiguous_spans):
    items, discarded = [], 0
    for hit in hits:
        try:
            attrs = dict(hit.attributes or {})
            anchor = attrs.pop("quote_anchor", None)
            start, end = _hit_span(doc.text, window, hit, anchor)
        except (ValueError, TypeError):
            discarded += 1
            continue
        if end <= window.cursor:
            continue
        if (
            not window.contains(start, end)
            or doc.text[start:end] != hit.extraction_text
            or any(a < end and b > start for a, b in blocked_spans)
            or (start and doc.text[start - 1].isalnum() and hit.extraction_text[0].isalnum())
            or (doc.text[end : end + 1].isalnum() and hit.extraction_text[-1].isalnum())
        ):
            discarded += 1
            continue
        try:
            subject = attrs.pop("subject", None)
            preceding = attrs.pop("subject_context", None)
            assertion = attrs.pop("assertion", None)
            frequency = attrs.pop("frequency", None)
            novel = attrs.pop("new_term", None)
            alias = attrs.pop("alias_candidate", None)
            literal = novel if novel is not None else alias
            action_evidence = attrs.pop("action_evidence", None)
            scope = attrs.pop("negation_scope", None)
            issue = attrs.pop("quality_issue", None)
            if subject not in ("patient", "other", "unclear") or (
                literal is not None and (not isinstance(literal, str) or not literal.strip())
            ):
                raise ValueError()
            precision = attrs.pop("precision", "day" if attrs.get("date") else "unknown")
            if isinstance(attrs.get("amount"), bool) or "fact_type" in attrs:
                raise ValueError()
            fields = Fields.model_validate({**attrs, "fact_type": hit.extraction_class})
            if fields.fact_type == "measurement":
                left = doc.text.rfind("\n", 0, start) + 1
                right = doc.text.find("\n", end)
                if invalid_observation(_fold(doc.text[left : right if right >= 0 else None])):
                    raise ValueError()
            if doc.doc_type in {"informant_interview", "informant_record"} and fields.author == "patient":
                raise ValueError()
            check_scope(scope, fields, frequency)
            link = resolve_assertion(doc, start, end, assertion, fields, scope, literal)
            local_subject = "patient" if link else _check_context(doc.text, start, end, fields)
            if local_subject == "other" and (literal is None or subject != "other"):
                raise ValueError()
            if any(a < end and b > start for a, b in ambiguous_spans):
                local_subject = "unclear"
            context = [
                item
                for item in local_candidates
                if item["start"] < end and start < item["end"] and not item.get("derived")
            ]
            value = validate_attributes(
                fields,
                hit.extraction_text,
                precision,
                doc.doc_date,
                context,
                link,
                frequency,
                novel,
                alias,
                scope,
                action_evidence,
            )
            if fields.fact_type == "event" and fields.intent in {"prescription", "mention"}:
                value["quality_issue"] = "action"
            same_local = any(
                item["fact_type"] == fields.fact_type and item.get("code") == value.get("code")
                for item in context
            )
            if (
                literal is not None
                or scope is not None
                or action_evidence is not None
                or anchor is not None
                or not same_local
            ) and not link:
                # Полная фраза нужна, чтобы модель не отрезала отрицание, владельца или вопрос.
                left = max(doc.text.rfind(c, 0, start) for c in "\n.!?;") + 1
                right = re.search(r"[.!?;](?!\d)|\n", doc.text[end:])
                tail = (
                    ""
                    if doc.text[end - 1] in ".!;"
                    else doc.text[end : end + right.start()]
                    if right
                    else doc.text[end:]
                )
                _, prefix = speaker(_fold(doc.text[left:start]))
                if prefix.strip(" —–-\t") or tail.strip(" .\t"):
                    # Прежний формат возвращал короткую цитату для условных фраз.
                    # Сохраняем вместе с ней само условие, если проверили весь контекст.
                    full_end = end + len(tail)
                    surrounding = doc.text[left:full_end]
                    if not (
                        scope is None
                        and literal is None
                        and fields.uncertain
                        and fields.fact_type in ("symptom", "event")
                        and _language()["uncertainty"].search(_fold(surrounding))
                        and not has_negation(surrounding)
                        and not third_party_reference(_fold(surrounding))
                        and window.contains(left, full_end)
                    ):
                        raise ValueError()
                    start, end = left, full_end
                if scope is None and not fields.negated and has_negation(hit.extraction_text):
                    raise ValueError()
                if (
                    not same_local
                    and literal is None
                    and scope == "affirmed"
                    and has_negation(hit.extraction_text)
                ):
                    # При пересказе без словарного совпадения запрашиваем явное
                    # объяснение области отрицания, не решаем смысл отдельным словом.
                    raise ValueError()
                full = _fold(doc.text[left:end])
                if literal is not None and doc.doc_type == "interview_transcript":
                    role = reported_author(full, speaker(full)[0])
                    if not role:
                        role = _turn_author(doc.text, start, window, blocked_spans)
                        if role and role != fields.author:
                            raise ValueError()
                        if fields.author != "patient" and not (
                            role == "informant" and subject == "unclear" and fields.fact_type in {"symptom", "event"}
                        ):
                            raise ValueError()
                if needs_antecedent(_fold(hit.extraction_text), fields.author):
                    local_subject = "unclear"
            automatic = (
                adjacent_subject(doc.text, start, hit.extraction_text, fields.author)
                if not link and preceding is None and local_subject != "other"
                else None
            )
            if automatic:
                if automatic["start"] < window.start or any(
                    a < automatic["end"] and b > automatic["start"] for a, b in blocked_spans
                ):
                    raise ValueError()
                local_subject = "unclear"
                value["_subject_evidence"] = automatic
            if preceding is not None:
                quote = _fold(hit.extraction_text)
                if _language()["first_person"].search(quote) or _language()["new_subject"].match(quote):
                    raise ValueError()
                span = subject_evidence(doc.text, start, preceding)
                if (
                    span["start"] < window.start
                    or link
                    or any(a < span["end"] and b > span["start"] for a, b in blocked_spans)
                ):
                    raise ValueError()
                if not (third_party_reference(_fold(preceding)) or needs_antecedent(quote, fields.author)):
                    raise ValueError()
                value["_subject_evidence"] = span
                local_subject = "unclear"
            if (
                literal is not None
                and subject == "other"
                and local_subject != "other"
                and not value.get("_subject_evidence")
            ):
                raise ValueError()
            if local_subject == "unclear" or subject != "patient":
                if (
                    local_subject == "unclear"
                    and subject == "patient"
                    and (literal is not None or not same_local)
                ):
                    subject = "unclear"
                value.update(subject=subject, review_reason="subject")
                if literal is not None:
                    value.pop("alias_candidate", None)
        except (ValueError, TypeError):
            discarded += 1
            continue
        value.setdefault("review_reason", "meaning")
        if issue in ("incomplete", "denial", "action", "meaning", "date", "dose", "author", "condition"):
            value["quality_issue"] = issue
        if scope:
            value["negation_scope"] = scope
        if literal is not None:
            literal_text = value.get("term_candidate") or value["term_literal"]
            value["term_position"] = start + hit.extraction_text.index(literal_text)
        value.update(start=start, end=end, source_method="model")
        if value not in items:
            items.append(value)
    return items, discarded
