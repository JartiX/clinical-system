"""Сверка страницы КР с учётом соседних фрагментов."""

import re
from difflib import SequenceMatcher

from ..deidentification.masking import scan
from ..model_gateway import GatewayError
from .grade_review import grade_findings
from .missing_points import (
    _field,
    _page_bodies,
    section_context,
    validate_additions,
)
from .passage_sources import continuations, long_comments
from .point_splitting import _key, embedded_points
from .printed_pages import read_layers, render_page
from .proofreading import Passage, build_prompt, validate_reply
from .recognition import independent_edits
from .section_context import passage_boundaries, point_comment
from .structure import _key as _source_key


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


def _page_risk(snapshot, page):
    return any(
        _risk(item.get(field) or "")
        for item in snapshot["items"]
        if item["page"] == page
        for field in ("text", "comment", "section", "section_no", "uur")
    )


def _visual_candidate(raw, snapshot, hint, next_image):
    """Дословность не доказана. Оставляем предложение только для сверки с изображением."""
    if not isinstance(raw, dict):
        return None
    text = _field(raw.get("text"))
    if len(text) < 16 or len(text) > 12000 or not any(c.isalpha() for c in text) or _risk(text):
        return None
    key = _key(text)
    if not key:
        return None
    for existing in snapshot["items"]:
        known = _key(existing["text"])
        if known and (
            key in known
            or known in key
            or (
                min(len(known), len(key)) > 0.8 * max(len(known), len(key))
                and SequenceMatcher(None, key, known).ratio() >= 0.94
            )
        ):
            return None
    number = _field(raw.get("section_no"))
    section = _field(raw.get("section"))
    if not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,3}){0,6}", number):
        number = ""
    if len(section) > 1024 or _risk(section):
        section = ""
    comment = _field(raw.get("comment"))
    if len(comment) > 12000 or _risk(comment):
        comment = ""
    letter = _field(raw.get("uur")).upper().translate(str.maketrans("АВС", "ABC"))
    grade = str(raw.get("udd"))
    point = {
        "text": text,
        "comment": comment,
        "section_no": number or None,
        "section": section or None,
        "uur": letter if letter in {"A", "B", "C"} else None,
        "udd": int(grade) if grade in {"1", "2", "3", "4", "5"} else None,
    }
    if hint and number == hint["section_no"] and (not section or section == hint["section"]):
        point.update(section=hint["section"], section_page=hint["page"])
    if raw.get("comment") and not comment:
        point["incomplete_comment"] = True
    if raw.get("spans_pages") is True:
        if not next_image:
            return None
        point["spans_pages"] = True
    return point


def _reason(result, layer, next_layer):
    details = {}
    if reason := result.get("reason"):
        details["reason"] = reason
    quote = _field(result.get("quote"))
    if quote and not _risk(quote):
        details["quote"] = quote
        if "".join(quote.split()) not in "".join((layer + next_layer).split()):
            details["visual"] = True
    if result.get("review_suggestions"):
        details["review_suggestions"] = [
            item for item in result["review_suggestions"] if not _risk(item["before"] + " " + item["after"])
        ]
    return details


def _next_page(pdf, page, snapshot, images_allowed, verified_public):
    if page >= snapshot["pages"]:
        return None, ""
    try:
        image, layer = render_page(pdf, page + 1)
    except Exception:  # noqa: BLE001 — ошибка отразится на собственной странице, текущую проверяем отдельно
        return None, ""
    if (
        (not layer.strip() and not images_allowed)
        or (not verified_public and _risk(layer))
        or _page_risk(snapshot, page + 1)
    ):
        return None, ""
    return image, layer


def compare_page(pdf, page, snapshot, gateway, *, scans=False, verified_public=False, evidence=None, permitted=None):
    image, layer = render_page(pdf, page)
    images_allowed = gateway.route.local or scans
    if (not verified_public and _risk(layer)) or _page_risk(snapshot, page):
        raise GatewayError("privacy")
    if not layer.strip() and not images_allowed:
        raise GatewayError("no_layer")
    # Снимок нужен целиком для поиска дублей, но в подсказки для вычитки
    # не подставляем абзацы соседнего раздела как слова автора комментария.
    boundaries = passage_boundaries(snapshot["items"], pdf)
    nearby = [
        {**item, "comment": point_comment(item, boundaries)}
        for item in snapshot["items"] if abs(item["page"] - page) <= 1
    ]
    next_image, next_layer = _next_page(pdf, page, snapshot, images_allowed, verified_public)
    context = _context({"items": nearby}, page, bool(next_image))
    hint = {}
    if page > 1 and pdf.startswith(b"%PDF-"):
        hint = section_context(read_layers(pdf, page - 8, page - 1), snapshot, page)
        if hint and not _risk(hint["section"]):
            context.append({"preceding_heading": hint})
        else:
            hint = {}
    spans = continuations(snapshot["items"], page, layer, next_layer)
    if (
        next_layer and page + 1 < snapshot["pages"] and pdf.startswith(b"%PDF-")
        and any(i["page"] == page and i["comment"] and i["id"] not in spans for i in nearby)
    ):
        extra = read_layers(pdf, page + 2, min(snapshot["pages"], page + 3))
        distant = long_comments(nearby, page, [layer, next_layer, *extra])
        for item in nearby:
            if span := distant.get(item["id"]):
                item["comment"] = item["comment"][:span.visible_chars].rstrip()
                spans[item["id"]] = span.end_page
                context.append({"id": item["id"], "comment_continues_to": span.end_page})
    passages = [
        Passage.model_validate({k: item[k] for k in Passage.model_fields if k in item})
        for item in nearby
        if item["page"] == page
    ]
    if evidence is not None:
        evidence.update(visual=not layer.strip(), continuations=spans)
        if next_layer:
            evidence["split_pages"] = split_pages(snapshot["items"], page, layer, next_layer)
    prompt = build_prompt(passages, page=page, has_next=bool(next_image), context=context)
    if len(prompt) > 40000:
        raise GatewayError("too_large")
    reply = gateway.complete(prompt, page_image=image, next_image=next_image)
    return page_findings(
        reply, snapshot, page, layer, next_layer, hint, bool(next_image), passages=passages,
        grade_options={"pdf":pdf, "images":[image]+([next_image] if next_image else []),
                       "gateway":gateway, "permitted":permitted},
    )


def split_pages(items, page, layer, next_layer):
    """Страница каждого вложенного пункта по его тексту, даже если исходный комментарий перенесён."""
    first, following = _key(layer), _key(next_layer)
    pages = {}
    for item in items:
        if item["page"] != page:
            continue
        parts = embedded_points(item["comment"])
        if not parts:
            continue
        locations = []
        for part in parts:
            prefix = _key(part["body"])[:60]
            moved = len(prefix) >= 24 and prefix in following and prefix not in first
            locations.append(page + int(moved))
        if max(locations) > page and locations == sorted(locations):
            pages[item["id"]] = locations
    return pages


def addition_order(rows, snapshot, page, layer, next_layer=""):
    """Запоминаем соседей справа, не меняя индексы замечаний и не сохраняя слой PDF."""
    candidates = {i: row["candidate"] for i, row in enumerate(rows) if row["kind"] == "addition"}
    if not candidates:
        return rows
    first, following = _page_bodies(layer, next_layer, page)
    body = _source_key(first)
    combined = body + _source_key(following)
    positions = {}
    originals = {item["id"]: item for item in snapshot["items"] if item["page"] == page}
    for key, item in (originals | candidates).items():
        target = _source_key(item["text"])
        # При одиночной ошибке распознавания ищем по двум краям, затем
        # проверяем всю строку. Совпадения общей вводной фразы недостаточно.
        start = combined.find(target)
        if len(target) >= 12 and 0 <= start < len(body) and combined.rfind(target) == start:
            positions[key] = start
        elif start < 0 and len(target) >= 48:
            for offset in (0, len(target) - 24):
                part = target[offset:offset + 24]
                found = combined.find(part)
                pos = found - offset
                if 0 <= pos < len(body) and combined.rfind(part) == found:
                    fragment = combined[pos:pos + len(target)]
                    if len(fragment) == len(target) and sum(a != b for a, b in zip(fragment, target, strict=True)) == 1:
                        positions[key] = pos
                        break
    # Неуверенно распознанные дополнения оставляем в конце страницы в порядке отчёта.
    output = list(rows)
    for i in candidates:
        positions.setdefault(i, len(combined) + i)
    for i in candidates:
        later = [key for key, pos in positions.items() if pos > positions[i]]
        output[i] = {**rows[i], "following": later}
    return output


def page_findings(reply, snapshot, page, layer, next_layer, hint, has_next, *, passages=None, grade_options=None):
    """Проверяем как свежий ответ, так и повторную вычитку той же редакции."""
    passages = passages if passages is not None else [
        Passage.model_validate({k: item[k] for k in Passage.model_fields if k in item})
        for item in snapshot["items"]
        if item["page"] == page
    ]
    spans = continuations(snapshot["items"], page, layer, next_layer)
    result = validate_reply(reply, passages)
    issues = []
    grades = []
    originals = {item["id"]: item for item in snapshot["items"]}
    for item in result["suggestions"]:
        if item["field"] in ("uur","udd"):
            grades.append(item)
            continue
        # У второго изображения может быть своя опечатка в продолжении того же пункта.
        # В отчёте оставляем обе страницы и исходную привязку к началу пункта.
        following = has_next and (
            item["id"] in spans
            or not layer.strip()
            or not next_layer.strip()
            or any(quote in next_layer and quote not in layer for quote in (item["before"], item["after"]))
        )
        if _risk(item["after"]):
            result["discarded"] += 1
            continue
        if item["field"] in ("text", "comment"):
            source = originals[item["id"]][item["field"]]
            if source.rfind(item["before"]) != item["start"]:
                # После ограничения видимого контекста совпадение может
                # оказаться неоднозначным в полном поле.
                result["discarded"] += 1
                continue
            edits = independent_edits(item, source)
        else:
            edits = [item]
        if item["field"] in ("section_no", "section"):
            item["visual"] = True
        for edit in edits:
            issues.append({"kind": "edit", **edit, **({"end_page": page + 1} if following else {})})
    issues.extend(grade_findings(grades, passages, page, **(grade_options or {})))
    details = _reason(result, layer, next_layer)
    rejected = details.pop("review_suggestions", [])
    for edit in rejected:
        point = next((p for p in passages if p.id == edit["id"]), None)
        if point and edit["field"] == "udd" and point.udd == "not_stated":
            # Не предъявлять цифру соседнего пункта как исправление даже в подсказке.
            if len(rejected) == 1 and not details.get("quote"):
                details.update(id=point.id, reason="metadata", quote=point.text[:160])
            continue
        details.setdefault("review_suggestions", []).append(edit)
        if point and not details.get("reason") and len(rejected) == 1:
            details.update(id=point.id, reason="mismatch")
    issues.extend({"kind": "unmatched", "id": key, **details} for key in result["unmatched"])
    if result.get("additions"):
        known = list(snapshot["items"])
        for raw in result["additions"]:
            text = _field(raw.get("text"))
            # В разметке отдельная рекомендация иногда уже вошла в комментарий.
            # Не создаём дубль, указываем, где эксперт может разделить текст.
            embedded = next(
                (
                    p
                    for p in snapshot["items"]
                    if abs(p["page"] - page) <= 1
                    and len(text) >= 16
                    and _key(text)
                    and _key(text) in _key(p["comment"])
                ),
                None,
            )
            if embedded and not _risk(text):
                details.update(id=embedded["id"], reason="boundary", quote=text[:160])
                result["needs_review"] = True
                continue
            current = {**snapshot, "items": known}
            found, _ = validate_additions(
                [raw], layer, current, page=page, next_layer=next_layer, section_hint=hint
            )
            item = found[0] if found else _visual_candidate(raw, current, hint, has_next)
            if not item:
                if text and not _risk(text):
                    details.setdefault("quote", text[:160])
                    details.setdefault("reason", "missing")
                    details["visual"] = True
                result["discarded"] += 1
                continue
            visual = not found
            if found:
                # Частично повреждённый слой не должен стирать читаемые на снимке реквизиты.
                fallback = _visual_candidate(raw, current, hint, has_next)
                if fallback:
                    for field in ("section_no", "section", "uur", "udd", "comment"):
                        if not item.get(field) and fallback.get(field):
                            item[field] = fallback[field]
                            visual = True
                    if item.get("comment"):
                        item.pop("incomplete_comment", None)
                    if fallback.get("spans_pages"):
                        item["spans_pages"] = True
            known.append(item)
            extent = {"end_page": page + 1} if item.pop("spans_pages", False) else {}
            issues.append(
                {"kind": "addition", "candidate": item, **extent, **({"visual": True} if visual else {})}
            )
    if (result["needs_review"] or result["discarded"]) and not result["unmatched"]:
        issues.append({"kind": "page", "discarded": result["discarded"], **details})
    if not layer.strip():
        for issue in issues:
            issue["visual"] = True
    return addition_order(issues, snapshot, page, layer, next_layer)
