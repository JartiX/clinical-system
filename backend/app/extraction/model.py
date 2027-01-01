"""Обработка перекрывающихся частей документа в пределах разрешённого запроса."""

from ..config import settings
from ..model_gateway import Gateway, GatewayError
from ..model_privacy import require_safe_text, screened_synthetic_text
from .meaning import review_omissions, review_window
from .model_evidence import validate_hit
from .model_request import request_extractions
from .prescription_context import link_prescriptions
from .quote_alignment import EvidenceWindow
from .rules import extract
from .study_context import study_lines, study_scopes
from .term_discovery import TermDiscovery
from .term_matching import _fold
from .windows import Window, subdivide, windows


class InterruptedExtraction(GatewayError):
    """Успешные части можно сохранить, даже когда следующий запрос недоступен."""

    def __init__(self, reason: str, cursor: int, items: list[dict], discarded: int):
        super().__init__(reason)
        self.cursor = cursor
        self.items = items
        self.discarded = discarded


def model_candidates(
    doc, gateway: Gateway, local_candidates: list[dict] | None = None, *, focus: Window | None = None,
    discovery: TermDiscovery | None = None, omissions: bool = False,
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
    if omissions:
        if not focus or not focus.selection:
            raise ValueError("Для поиска пропусков выделите фрагмент")
        return review_omissions(gateway, doc, focus, local_candidates, blocked_spans, ambiguous_spans, discovery)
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
            doc, window, hits, local_candidates, blocked_spans, ambiguous_spans, discovery=discovery,
        )
        if not focus and found:
            link_prescriptions(outbound, getattr(doc, "doc_type", ""), found)
        if settings.model_review and not focus and len(gateway.calls) < settings.model_max_calls:
            review_window(
                gateway, doc, window, text, found, local_candidates,
                blocked=blocked_spans, ambiguous=ambiguous_spans, discovery=discovery,
            )
        items.extend(found)
        discarded += rejected
    return items, discarded


def _validate_window(doc, window: Window, hits, local_candidates, blocked_spans, ambiguous_spans, *, discovery=None):
    source = EvidenceWindow(doc.text, window, blocked_spans, ambiguous_spans)
    items, discarded = [], 0
    for hit in hits:
        try:
            value = validate_hit(
                doc, source, hit.extraction_class, hit.extraction_text, hit.attributes, local_candidates,
            )
        except (ValueError, TypeError):
            if discovery:
                discovery.consider(source, hit.extraction_class, hit.extraction_text, hit.attributes)
            discarded += 1
            continue
        if value and value not in items:
            items.append(value)
    return items, discarded
