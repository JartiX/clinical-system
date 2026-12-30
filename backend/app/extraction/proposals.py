"""Согласование предложений модели с тем же высказыванием в документе."""

from ..assistant.hints import collect as collect_hints
from ..assistant.hints import related


def _same_mention(item, candidate):
    """Повтор того же упоминания не должен заново открывать отклонённый факт."""
    if not item.get("code") and item["label"].casefold() != candidate["label"].casefold():
        return False
    if item["fact_type"] != candidate["fact_type"] or item.get("code") != candidate.get("code"):
        return False
    if not (item["start"] < candidate["end"] and candidate["start"] < item["end"]):
        return False
    return all(
        item.get(field) is None or candidate.get(field) is None or item[field] == candidate[field]
        for field in ("dose", "date", "amount", "negated", "action", "intent")
    )


def add_span(item: dict, span: dict):
    """Более полная цитата замещает вложенную, самостоятельные основания сохраняются."""
    quotes = item.setdefault("evidence", [{"start": item["start"], "end": item["end"]}])
    if any(q["start"] <= span["start"] and span["end"] <= q["end"] for q in quotes):
        return
    quotes[:] = [q for q in quotes if not (span["start"] <= q["start"] and q["end"] <= span["end"])]
    quotes.append(span)


def merge_proposals(candidates, proposals):
    """Модель уточняет спорное место. Отсутствие ответа не отменяет найденное локально."""
    for raw in proposals:
        proposal = raw.copy()
        assertion = proposal.pop("_assertion_start", None)
        enrich = proposal.pop("_enrich_start", None)
        context = proposal.pop("_subject_evidence", None)
        polarity = proposal.pop("_polarity_start", None)
        interpretation = proposal.pop("_interpret_start", None)
        if polarity is not None or interpretation is not None:
            targets = [
                item
                for item in candidates
                if item["start"] == (polarity if polarity is not None else interpretation)
                and item.get("code") == proposal.get("code")
                and item["fact_type"] == proposal["fact_type"]
                and item["author"] == proposal["author"]
            ]
            if len(targets) == 1 and not context and proposal.get("subject", "patient") == "patient":
                target = targets[0]
                target.setdefault("review_reason", "meaning")
                change = {"negated": proposal["negated"]}
                if proposal["fact_type"] == "medication":
                    change["action"] = proposal["action"]
                if interpretation is not None:
                    change.update(intent=proposal["intent"])
                    for name in ("frequency", "dose", "reason"):
                        if proposal.get(name) and not target.get(name):
                            change[name] = proposal[name]
                target["model_suggestion"] = change
                target["negation_scope"] = proposal.get("negation_scope")
                add_span(target, {"start": proposal["start"], "end": proposal["end"]})
            continue
        matches = [
            item
            for item in candidates
            if _same_mention(item, proposal) and (assertion is None or item["end"] > assertion)
        ]
        # Другая роль, предложенная для того же места, не должна создавать второй факт.
        if matches:
            matches = [item for item in matches if item.get("author") == proposal.get("author")]
            if not matches:
                continue
        if context:
            # Соседняя реплика уточняет ровно один существующий факт. Новые факты по ней не создаём.
            if len(matches) != 1:
                continue
            add_span(matches[0], context)
        if proposal.get("review_reason") == "subject" or proposal.get("subject") in {"other", "unclear"}:
            for item in matches:
                item.update(
                    review_reason="subject",
                    subject="unclear" if proposal["subject"] == "patient" else proposal["subject"],
                )
                item["model_subject"] = proposal["subject"]
            if not matches and (
                proposal.get("subject") == "unclear" and proposal.get("author") == "informant"
                and proposal.get("review_reason") == "subject" and proposal.get("term_candidate")
                and proposal.get("fact_type") in {"symptom", "event"} and not context
            ):
                # Сохраняем рассказ информанта для проверки принадлежности без автоматической привязки к пациенту.
                candidates.append(proposal)
            if proposal["subject"] == "other" or not matches:
                continue
        if not matches:
            # Диагноз допускается только как уже найденная запись в источнике.
            if proposal["fact_type"] == "diagnosis":
                continue
            candidates.append(proposal)
        elif (
            len(matches) == 1
            and matches[0]["start"] == enrich
            and proposal.get("subject") not in {"other", "unclear"}
        ):
            # Уточнение не подменяет исходное извлечение и не меняет его логический ключ.
            item = matches[0]
            addition = {
                key: proposal[key]
                for key in ("frequency", "dose", "date", "reason")
                if proposal.get(key) and not item.get(key)
            }
            if addition:
                if "date" in addition:
                    addition["precision"] = proposal["precision"]
                item["model_suggestion"] = {**item.get("model_suggestion", {}), **addition}
                item["review_reason"] = item.get("review_reason") or "meaning"
                item["evidence"] = [
                    *(item.get("evidence") or [{"start": item["start"], "end": item["end"]}]),
                    {"start": proposal["start"], "end": proposal["end"]},
                ]
        for item in matches:
            if (
                item["fact_type"] == "event" and proposal.get("intent") in {"prescription", "mention"}
                and proposal["intent"] != item.get("intent")
            ):
                item.setdefault("review_reason", "meaning")
                item.setdefault("quality_issue", "action")
                item.setdefault("model_suggestion", {})["intent"] = proposal["intent"]
            if issue := proposal.get("quality_issue"):
                item.setdefault("quality_issue", issue)
                item.setdefault("review_reason", "meaning")
            if proposal.get("negation_scope") == "frequency" and item.get("model_suggestion"):
                item["negation_scope"] = "frequency"
            if proposal.get("uncertain") and not item.get("uncertain"):
                item.setdefault("review_reason", "meaning")


def merge_checked(session, doc, previous, candidates, items, report):
    mergeable = []
    ids = collect_hints(session, doc, items, previous, focused=False, mergeable=mergeable)
    if ids:
        report["hints"] = report.get("hints", 0) + len(ids)
    proposals = []
    for item, patient_selected in mergeable:
        prior = related(doc, item, previous)
        if prior and prior.confirmation_status != "unconfirmed":
            continue
        if not patient_selected:
            proposals.append(item)
        elif prior and prior.value.get("requested_review") and prior.value.get("subject_position") == item["start"]:
            # Врач уже отнёс эту фразу к пациенту. В том числе повтор контекста
            # без локального совпадения подтверждает наличие исходной цитаты.
            value = {**prior.value, "start": item["start"], "end": item["end"]}
            if value.get("quality_issue") == "not_repeated":
                value.pop("quality_issue")
                if issue := value.pop("previous_quality_issue", None):
                    value["quality_issue"] = issue
            if context := item.get("_subject_evidence"):
                add_span(value, context)
            candidates.append(value)
    merge_proposals(candidates, proposals)
