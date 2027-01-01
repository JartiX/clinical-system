"""Согласование предложений модели с тем же высказыванием в документе."""

from ..assistant.hints import collect as collect_hints
from ..assistant.hints import related
from .review_changes import propose_changes
from .review_support import author_supported, prevent_duplicate_edits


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
        for field in ("dose", "date", "amount", "negated", "action", "intent", "intake_period")
    )


def add_span(item: dict, span: dict):
    """Более полная цитата замещает вложенную, самостоятельные основания сохраняются."""
    quotes = item.setdefault("evidence", [{"start": item["start"], "end": item["end"]}])
    if any(q["start"] <= span["start"] and span["end"] <= q["end"] for q in quotes):
        return
    quotes[:] = [q for q in quotes if not (span["start"] <= q["start"] and q["end"] <= span["end"])]
    quotes.append(span)


def _suggest_solution(target, proposal):
    """У подтверждаемой правки и рекомендации об отклонении разные действия врача."""
    if advice := proposal.get("review_advice"):
        target.update(review_advice=advice)
        target.pop("model_suggestion", None)
        target.setdefault("review_reason", "meaning")
    elif changes := proposal.get("model_suggestion"):
        propose_changes(target, changes)
    if issue := proposal.get("quality_issue"):
        target.setdefault("quality_issue", issue)
        target.setdefault("review_reason", "meaning")


def _alternative(candidates, proposal, position, interpretation):
    targets = [
        item for item in candidates
        if item["start"] == position and item.get("code") == proposal.get("code")
        and item["fact_type"] == proposal["fact_type"] and item["author"] == proposal["author"]
    ]
    if len(targets) != 1 or proposal.get("subject", "patient") != "patient":
        return
    target = targets[0]
    target.setdefault("review_reason", "meaning")
    _suggest_solution(target, proposal)
    change = {"negated": proposal["negated"]}
    if proposal["fact_type"] == "medication":
        change["action"] = proposal["action"]
    if interpretation is not None:
        change.update(intent=proposal["intent"])
        for name in ("frequency", "dose", "reason"):
            if proposal.get(name) and not target.get(name):
                change[name] = proposal[name]
    propose_changes(target, change)
    target["negation_scope"] = proposal.get("negation_scope")
    add_span(target, {"start": proposal["start"], "end": proposal["end"]})


def _merge_origin(matches, proposal, context):
    """Уточнение субъекта не переносится на другие основания с тем же термином."""
    if context:
        if len(matches) != 1:
            return False
        add_span(matches[0], context)
    if proposal.get("review_reason") == "subject" or proposal.get("subject") in {"other", "unclear"}:
        for item in matches:
            item.update(
                review_reason="subject",
                subject="other" if proposal.get("subject") == "other" else "unclear",
                model_subject=proposal.get("model_subject") or proposal.get("subject", "unclear"),
            )
            item.pop("alias_candidate", None)
            _suggest_solution(item, proposal)
        return False
    if len(matches) == 1 and proposal.get("model_subject") == "patient" and not context:
        item = matches[0]
        if (
            item.get("subject") != "other" and item.get("model_subject") != "other"
            and not item.get("evidence") and item.get("subject_position") is None
            and item.get("quality_issue") != "author"
        ):
            item.update(subject="patient", model_subject="patient", review_reason="meaning")
            if item.get("quality_issue") == "subject":
                item.pop("quality_issue")
    return True


def _author_conflict(matches, proposal, context, doc):
    if len(matches) != 1:
        for item in matches:
            item.setdefault("review_reason", "meaning")
            item.setdefault("quality_issue", "author")
        return
    item = matches[0]
    item.setdefault("review_reason", "meaning")
    item.setdefault("quality_issue", "author")
    if _merge_origin(matches, proposal, context):
        _suggest_solution(item, proposal)
        author = proposal.get("model_suggestion", {}).get("author") or proposal.get("author")
        quote = doc.text[proposal["start"]:proposal["end"]] if doc is not None else ""
        if (
            author and author != "unknown" and item.get("subject", "patient") == "patient"
            and author_supported(doc, item, quote, author)
        ):
            propose_changes(item, {"author": author})


def _refine(item, proposal, enrich, *, unique):
    if unique and item["start"] == enrich:
        addition = {
            key: proposal[key] for key in ("frequency", "dose", "date", "reason")
            if proposal.get(key) and not item.get(key)
        }
        if addition:
            if "date" in addition:
                addition["precision"] = proposal["precision"]
            propose_changes(item, addition)
            add_span(item, {"start": proposal["start"], "end": proposal["end"]})
    if unique:
        _suggest_solution(item, proposal)
    if (
        item["fact_type"] == "event" and proposal.get("intent") in {"prescription", "mention"}
        and proposal["intent"] != item.get("intent")
    ):
        item.setdefault("review_reason", "meaning")
        item.setdefault("quality_issue", "action")
        if unique:
            propose_changes(item, {"intent": proposal["intent"]})
    if proposal.get("negation_scope") == "frequency" and item.get("model_suggestion"):
        item["negation_scope"] = "frequency"
    if proposal.get("uncertain") and not item.get("uncertain"):
        item.setdefault("review_reason", "meaning")


def merge_proposals(candidates, proposals, *, doc=None):
    """Модель уточняет спорное место. Отсутствие ответа не отменяет найденное локально."""
    for raw in proposals:
        proposal = raw.copy()
        assertion = proposal.pop("_assertion_start", None)
        enrich = proposal.pop("_enrich_start", None)
        context = proposal.pop("_subject_evidence", None)
        polarity = proposal.pop("_polarity_start", None)
        interpretation = proposal.pop("_interpret_start", None)
        if polarity is not None or interpretation is not None:
            if not context:
                position = polarity if polarity is not None else interpretation
                _alternative(candidates, proposal, position, interpretation)
            continue
        mentions = [
            item for item in candidates
            if _same_mention(item, proposal) and (assertion is None or item["end"] > assertion)
        ]
        matches = [item for item in mentions if item.get("author") == proposal.get("author")]
        if mentions and not matches:
            _author_conflict(mentions, proposal, context, doc)
            continue
        if not _merge_origin(matches, proposal, context):
            if (
                not matches and proposal.get("subject") == "unclear" and proposal.get("author") == "informant"
                and proposal.get("term_candidate") and proposal["fact_type"] in {"symptom", "event"}
                and not context
            ):
                candidates.append(proposal)
            continue
        if not matches and proposal["fact_type"] != "diagnosis":
            candidates.append(proposal)
        for item in matches:
            _refine(item, proposal, enrich, unique=len(matches) == 1)
    prevent_duplicate_edits(candidates)


def merge_checked(session, doc, previous, candidates, items, report, discovery, *, complete=False):
    mergeable = []
    suggestions = discovery.remaining([*candidates, *items])
    ids = collect_hints(
        session, doc, [*items, *suggestions], previous, focused=False, mergeable=mergeable, complete=complete,
    )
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
    merge_proposals(candidates, proposals, doc=doc)
