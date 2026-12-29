"""Сверка страницы КР с учётом соседних фрагментов."""

from ..deidentification.masking import scan
from ..model_gateway import GatewayError
from .missing_points import validate_additions
from .printed_pages import render_page
from .proofreading import Passage, build_prompt, validate_reply


def _risk(text):
    # В открытых публикациях встречаются фамилии авторов и эпонимы. Отдельно
    # блокируем признаки карты, реквизиты и контакты. Для данных пациентов
    # этот маршрут недоступен, действует более строгая проверка model_privacy.
    return bool(set(scan(text, [])) & {"birth", "record", "secret", "identifier", "phone", "contact"})


def _context(snapshot, page, has_next):
    """Соседние записи поясняют связь. Менять их можно только на их собственной странице."""
    items = snapshot["items"]
    previous = [item for item in items if item["page"] == page - 1][-2:]
    following = [item for item in items if item["page"] == page + 1][:2] if has_next else []
    context = []
    for item in previous + following:
        body = item["text"] + " " + item["comment"]
        if not _risk(body):
            context.append(
                {
                    "page": item["page"],
                    "id": item["id"],
                    "continues": item.get("continues"),
                    "fragment": body[-550:] if item["page"] < page else body[:550],
                }
            )
    for item in items:
        if item["page"] == page and item.get("continues"):
            context.append({"page": page, "id": item["id"], "continues": item["continues"]})
    return context


def _next_page(pdf, page, snapshot, local):
    if page >= snapshot["pages"]:
        return None, ""
    try:
        image, layer = render_page(pdf, page + 1)
    except Exception:  # noqa: BLE001 — ошибка отразится на собственной странице, текущую проверяем отдельно
        return None, ""
    if (not layer.strip() and not local) or _risk(layer):
        return None, ""
    return image, layer


def compare_page(pdf, page, snapshot, gateway):
    image, layer = render_page(pdf, page)
    if not layer.strip() and not gateway.route.local:
        raise GatewayError("no_layer")
    passages = [
        Passage.model_validate({k: item[k] for k in Passage.model_fields})
        for item in snapshot["items"]
        if item["page"] == page
    ]
    if _risk(layer) or any(
        _risk(value) for item in passages for value in (item.text, item.comment, item.section)
    ):
        raise GatewayError("privacy")
    next_image, next_layer = _next_page(pdf, page, snapshot, gateway.route.local)
    prompt = build_prompt(
        passages, page=page, has_next=bool(next_image), context=_context(snapshot, page, bool(next_image))
    )
    if len(prompt) > 40000:
        raise GatewayError("too_large")
    reply = gateway.complete(prompt, page_image=image, next_image=next_image)
    result = validate_reply(reply, passages)
    issues = []
    for item in result["suggestions"]:
        # У второго изображения может быть своя опечатка в продолжении того же пункта.
        # В отчёте оставляем обе страницы и исходную привязку к началу пункта.
        following = bool(next_image) and any(
            quote in next_layer and quote not in layer for quote in (item["before"], item["after"])
        )
        issues.append({"kind": "edit", **item, **({"end_page": page + 1} if following else {})})
    issues.extend({"kind": "unmatched", "id": key} for key in result["unmatched"])
    if result.get("additions"):
        additions, rejected = validate_additions(
            result["additions"], layer, snapshot, page=page, next_layer=next_layer
        )
        for item in additions:
            extent = {"end_page": page + 1} if item.pop("spans_pages", False) else {}
            issues.append({"kind": "addition", "candidate": item, **extent})
        result["discarded"] += rejected
    if result["needs_review"] or result["discarded"]:
        issues.append({"kind": "page", "discarded": result["discarded"]})
    return issues
