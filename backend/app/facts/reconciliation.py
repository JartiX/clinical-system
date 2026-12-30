"""Согласование нового разбора с прошлыми версиями, цитатами и решениями врача."""

from .evidence import fact_key, nested_quotes, source_key
from .versions import save_version

# Повторное извлечение может уточнить неподтверждённое утверждение без смены
# ключа или границ цитаты. Для решения врача сохраняем проверенную версию.
_REVIEW_FIELDS = (
    "review_reason",
    "quality_issue",
    "previous_quality_issue",
    "subject",
    "model_suggestion",
    "model_subject",
    "negation_scope",
    "dictionary_match",
    "term_candidate",
    "alias_candidate",
    "review_advice",
    "code",
    "label",
    "negated",
    "uncertain",
    "author",
    "date",
    "precision",
    "dose",
    "action",
    "intent",
    "strength",
    "frequency",
    "reason",
    "unit",
    "amount",
)


def matching_decision(prior, snapshot, restored_sources, new_keys):
    """Проверка расчётов и сохранение факта должны учитывать одно и то же решение."""
    if prior and any(source_key(s) in new_keys for s in prior.sources):
        return prior
    if snapshot and any(
        s.fragment_id in restored_sources and source_key(s) in new_keys for s in snapshot.sources
    ):
        return prior if prior and prior.is_current else snapshot
    return None


def reconcile(
    session,
    patient,
    run,
    docs,
    previous,
    values,
    evidence_map,
    keep_model,
    report,
    restored_sources,
    *,
    keep_failed,
    restored,
):
    active = {fr.id: doc.logical_key for doc in docs for fr in doc.fragments}
    separated = set()
    reclassified = {}
    for key, value in values.items():
        if value.get("source_method") == "rules" and value.get("code") and not value.get("derived"):
            for src in evidence_map[key].values():
                identity = value["fact_type"], value["code"], value["author"], source_key(src)
                reclassified.setdefault(identity, []).append(value)
        if "subject_position" in value or "event_position" in value:
            base = dict(value)
            base.pop("subject_position", None)
            base.pop("event_position", None)
            for src in evidence_map[key].values():
                separated.add((fact_key(base, active[src.fragment_id]), source_key(src)))

    def retain_sources(fact, allowed):
        key = fact.logical_key
        sources = evidence_map[key]
        checked = fact.confirmation_status != "unconfirmed"
        complete = fact.is_current and all(
            s.fragment_id in allowed and s.fragment_id not in keep_failed and s.fragment_id not in keep_model
            for s in fact.sources
        )
        missing = False
        for src in fact.sources:
            if src.fragment_id not in allowed:
                continue
            # Производные значения действительны только при повторном расчёте по их основаниям.
            if fact.value.get("derived") and src.fragment_id not in keep_failed:
                continue
            if not checked and (key, source_key(src)) in separated:
                continue
            # Вчера несколько упоминаний могли входить в один факт. Если правила
            # теперь разделяют их, оставляем каждую цитату у своего утверждения.
            matches = reclassified.get((fact.fact_type, fact.code, fact.value["author"], source_key(src)), [])
            if not checked and len(matches) == 1 and fact.value.get("source_method") == "rules":
                # Одна цитата может описывать несколько доз, дат или замеров.
                # Только смена трактовки того же упоминания заменяет прежнюю связь.
                target = matches[0]
                if not any(nested_quotes(src, other) for other in sources.values()) and all(
                    fact.value.get(field) == target.get(field)
                    for field in (
                        "date",
                        "dose",
                        "amount",
                        "unit",
                        "measurement_position",
                        "term_position",
                        "subject_position",
                        "strength",
                        "end_date",
                    )
                ):
                    continue
            values.setdefault(key, fact.value)
            matches = [k for k, other in sources.items() if nested_quotes(src, other)]
            if matches:
                # Для повторного локального разбора сохраняем полную цитату
                # контекста модели, даже если правила отбросили конечную точку.
                prior_context = fact.value.get("model_subject") and all(
                    sources[k].quote.rstrip(" .!?;\t") == src.quote.rstrip(" .!?;\t")
                    and sources[k].quote_end < src.quote_end
                    for k in matches
                )
                if (not checked and not prior_context) or source_key(src) in sources:
                    continue
                # Для решения врача сохраняем именно проверенные границы фразы.
                for match in matches:
                    sources.pop(match)
            else:
                missing = True
            sources[source_key(src)] = src

        if (
            checked
            or not fact.is_current
            or fact.value.get("derived")
            or key not in values
            or not any(s.fragment_id in allowed for s in fact.sources)
        ):
            return
        # Отсутствие хотя бы одной цитаты учитываем только после полного прохода.
        # При локальном или частичном запуске прежнее сомнение остаётся в силе.
        value = values[key]
        prior_issue = fact.value.get("quality_issue")
        if prior_issue == "not_repeated":
            prior_issue = fact.value.get("previous_quality_issue")
        if (missing and complete) or (not complete and fact.value.get("quality_issue") == "not_repeated"):
            updated = {
                **value,
                "review_reason": value.get("review_reason") or "meaning",
                "quality_issue": "not_repeated",
            }
            issue = value.get("quality_issue") or prior_issue
            if issue and issue != "not_repeated":
                updated["previous_quality_issue"] = issue
            values[key] = updated
        elif prior_issue and not value.get("quality_issue"):
            values[key] = {
                **value,
                "review_reason": value.get("review_reason") or "meaning",
                "quality_issue": prior_issue,
            }

    returned = active.keys() & restored_sources
    for key, fact in previous.items():
        if fact.is_current:
            retain_sources(fact, active)
        if key in restored:
            retain_sources(restored[key], returned)
        if fact.is_current and key not in values:
            fact.is_current = False
            report["retired"] += 1

    replacements = {}
    for key, value in values.items():
        prior = previous.get(key)
        new_sources = evidence_map[key]
        # У правил и модели одна цитата может различаться только конечным знаком.
        # Оставляем полную версию, не затрагивая повторы в других местах текста.
        old_keys = {source_key(s) for s in prior.sources} if prior else set()
        for src in list(new_sources.values()):
            bare = src.quote.rstrip(" .!?;\t")
            if bare and bare != src.quote:
                short = (src.fragment_id, src.quote_start, src.quote_start + len(bare))
                if short in new_sources:
                    keep_short = (
                        prior
                        and prior.confirmation_status != "unconfirmed"
                        and short in old_keys
                        and source_key(src) not in old_keys
                    )
                    new_sources.pop(source_key(src) if keep_short else short)
        flagged = (
            prior
            and prior.confirmation_status == "unconfirmed"
            and any(value.get(field) != prior.value.get(field) for field in _REVIEW_FIELDS)
        )
        corrected_input = (
            prior
            and value.get("calculation") == "bazett"
            and (bool(prior.value.get("input_corrected")) != bool(value.get("input_corrected")))
        )
        if (
            prior
            and prior.is_current
            and old_keys == set(new_sources)
            and not flagged
            and not corrected_input
        ):
            report["unchanged"] += 1
            continue
        status = "unconfirmed"
        # Решение распространяется на тот же факт при сохранении проверенного источника.
        decision = matching_decision(prior, restored.get(key), returned, new_sources)
        if decision and decision.confirmation_status != "unconfirmed" and not corrected_input:
            status = decision.confirmation_status
            value = {**decision.value, "known_at": value.get("known_at")}
        updated = save_version(
            session, run, key, patient.data_class, value, list(new_sources.values()), prior, status=status
        )
        if prior:
            replacements[prior.id] = updated
        report["created" if not prior else "updated"] += 1
    if replacements:
        from ..assistant.hints import follow_versions

        follow_versions(session, replacements)
