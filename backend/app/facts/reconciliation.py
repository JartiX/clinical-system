"""Согласование нового разбора с прошлыми версиями, цитатами и решениями врача."""

from ..assistant.hint_versions import follow_versions
from .evidence import fact_key, nested_quotes, source_key
from .schema import corrected_value
from .versions import save_version

# Повторное извлечение может уточнить неподтверждённое утверждение без смены
# ключа или границ цитаты. Для решения врача сохраняем проверенную версию.
_REVIEW_FIELDS = (
    "review_reason",
    "quality_issue",
    "previous_quality_issue",
    "review_not_repeated",
    "requested_review",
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
    "intake_period",
    "strength",
    "duration_text",
    "duration_days",
    "frequency",
    "reason",
    "unit",
    "amount",
    "measurement_context",
    "specimen",
    "result_status",
    "comparator",
    "missing",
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


def _base_key(value, document_key):
    """Общий ключ утверждения до разделения по субъекту или событию."""
    base = dict(value)
    base.pop("subject_position", None)
    base.pop("event_position", None)
    return fact_key(base, document_key)


def _same_mention(fact, target):
    """Одна цитата может описывать несколько доз, дат или замеров."""
    # Раньше в «75 мг 1 капс» масса формы могла считаться разовой дозой.
    revised_form = (
        fact.fact_type == "medication" and not fact.value.get("strength")
        and target.get("strength") and target["strength"] == fact.value.get("dose_text")
    )
    return all(
        (revised_form and field in {"strength", "dose"}) or fact.value.get(field) == target.get(field)
        for field in (
            "date", "dose", "amount", "unit", "measurement_position", "term_position",
            "subject_position", "strength", "duration_text", "duration_days", "intake_period", "end_date",
        )
    )


class _SourceIndex:
    """Распределение цитат в новом разборе до возврата прежних оснований."""

    def __init__(self, docs, values, evidence_map):
        self.active = {fr.id: doc.logical_key for doc in docs for fr in doc.fragments}
        self.separated = set()
        self.reclassified = {}
        for key, value in values.items():
            sources = evidence_map[key].values()
            if value.get("source_method") == "rules" and value.get("code") and not value.get("derived"):
                for src in sources:
                    identity = value["fact_type"], value["code"], value["author"], source_key(src)
                    self.reclassified.setdefault(identity, []).append(value)
            if "subject_position" in value or "event_position" in value:
                for src in sources:
                    base = _base_key(value, self.active[src.fragment_id])
                    self.separated.add((base, source_key(src)))

    def moved(self, fact, src, sources):
        """Перешла ли цитата в отдельную группу или к новой трактовке того же упоминания."""
        if source_key(src) not in sources:
            base = fact.logical_key
            if "subject_position" in fact.value or "event_position" in fact.value:
                base = _base_key(fact.value, self.active[src.fragment_id])
            if (base, source_key(src)) in self.separated:
                return True
        identity = fact.fact_type, fact.code, fact.value["author"], source_key(src)
        matches = self.reclassified.get(identity, [])
        return (
            len(matches) == 1 and fact.value.get("source_method") == "rules"
            and not any(nested_quotes(src, other) for other in sources.values())
            and _same_mention(fact, matches[0])
        )


def _retain_quote(fact, src, sources, checked):
    """Вернуть прежнюю цитату и сообщить, пропустил ли её новый разбор."""
    matches = [k for k, other in sources.items() if nested_quotes(src, other)]
    if matches:
        # Не укорачивать проверенную врачом цитату или контекст модели на конечный знак.
        prior_context = fact.value.get("model_subject") and all(
            sources[k].quote.rstrip(" .!?;\t") == src.quote.rstrip(" .!?;\t")
            and sources[k].quote_end < src.quote_end
            for k in matches
        )
        if (not checked and not prior_context) or source_key(src) in sources:
            return False
        for match in matches:
            sources.pop(match)
    sources[source_key(src)] = src
    return not matches


def _review_value(previous, value, *, missing, complete):
    """При неполном разборе сохранять сомнения, при полном отметить исчезнувшие предложения."""
    retained_only = value is previous
    # Отправка записи на проверку из помощника принадлежит пользователю.
    # При уточнении кода или формулировки она остаётся у той же цепочки версий.
    if previous.get("requested_review"):
        value = {**value, "requested_review": True}
    prior_issue = previous.get("quality_issue")
    if prior_issue == "not_repeated":
        prior_issue = previous.get("previous_quality_issue")
    prior_advice = previous.get("model_suggestion") or previous.get("review_advice")
    repeated_advice = value.get("model_suggestion") or value.get("review_advice")
    # Новая версия извлекла прежнюю правку напрямую. Предложение больше
    # не нужно, но это не означает, что исходное утверждение исчезло.
    if not retained_only and prior_advice and isinstance(prior_advice, dict) and all(
        value.get(k) == v for k, v in prior_advice.items()
    ):
        prior_advice = None
        if prior_issue == "action" and value.get("intent") in {"prescription", "actual"}:
            prior_issue = None
    stale = (
        (previous.get("review_not_repeated") or (complete and prior_advice))
        and (not repeated_advice or retained_only)
    )
    if stale or (missing and complete) or (not complete and previous.get("quality_issue") == "not_repeated"):
        updated = {
            **value,
            "review_reason": value.get("review_reason") or "meaning",
            "quality_issue": "not_repeated",
        }
        if stale:
            # Точная правка остаётся в истории. Повторно предлагать её
            # можно лишь при новом подтверждении по этой цитате.
            updated.pop("model_suggestion", None)
            updated.pop("review_advice", None)
            updated["review_not_repeated"] = True
        issue = value.get("quality_issue")
        if issue in (None, "not_repeated"):
            issue = prior_issue
        if issue and issue != "not_repeated":
            updated["previous_quality_issue"] = issue
        return updated
    if (
        not complete and prior_issue == "subject" and value.get("review_reason") == "subject"
        and value.get("quality_issue") == "incomplete" and value.get("subject") == previous.get("subject")
    ):
        # После сбора нескольких цитат сомнение в принадлежности остаётся
        # важнее общего предупреждения о неполноте фразы.
        return {**value, "quality_issue": prior_issue}
    if prior_issue and not value.get("quality_issue"):
        return {
            **value,
            "review_reason": value.get("review_reason") or "meaning",
            "quality_issue": prior_issue,
        }
    return value


def _retain_sources(fact, allowed, index, values, evidence_map, keep_failed, keep_model):
    """Сохранить основания только из действующих или возвращённых фрагментов."""
    key = fact.logical_key
    sources = evidence_map[key]
    checked = fact.confirmation_status != "unconfirmed"
    protected = checked or fact.value.get("requested_review")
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
        if not protected and index.moved(fact, src, sources):
            continue
        values.setdefault(key, fact.value)
        if _retain_quote(fact, src, sources, checked):
            missing = True

    if (
        checked
        or not fact.is_current
        or fact.value.get("derived")
        or key not in values
        or not any(s.fragment_id in allowed for s in fact.sources)
    ):
        return
    values[key] = _review_value(fact.value, values[key], missing=missing, complete=complete)


def _deduplicate_quotes(prior, old_keys, new_sources):
    """Сохранить полную цитату либо проверенную короткую версию той же фразы."""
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


def _version_to_save(prior, snapshot, returned, value, new_sources):
    """Отличить неизменённую версию от нового факта и переноса решения врача."""
    old_keys = {source_key(s) for s in prior.sources} if prior else set()
    _deduplicate_quotes(prior, old_keys, new_sources)
    if suggestion := value.get("model_suggestion"):
        # После объединения оснований старая правка может уже совпадать с записью
        # или противоречить новой дозе. Исходный ответ сохранён в истории версий.
        try:
            corrected_value(value, suggestion)
        except ValueError:
            value = value.copy()
            value.pop("model_suggestion")
            value.setdefault("review_reason", "meaning")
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
        return None
    status = "unconfirmed"
    # Решение распространяется на тот же факт при сохранении проверенного источника.
    decision = matching_decision(prior, snapshot, returned, new_sources)
    if decision and decision.confirmation_status != "unconfirmed" and not corrected_input:
        status = decision.confirmation_status
        value = {**decision.value, "known_at": value.get("known_at")}
    return value, status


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
    """Вернуть прежние основания, снять устаревшие версии и записать только изменения."""
    index = _SourceIndex(docs, values, evidence_map)
    returned = index.active.keys() & restored_sources
    for key, fact in previous.items():
        if fact.is_current:
            _retain_sources(fact, index.active, index, values, evidence_map, keep_failed, keep_model)
        if key in restored:
            _retain_sources(restored[key], returned, index, values, evidence_map, keep_failed, keep_model)
        if fact.is_current and key not in values:
            fact.is_current = False
            report["retired"] += 1

    replacements = {}
    for key, value in values.items():
        prior = previous.get(key)
        new_sources = evidence_map[key]
        version = _version_to_save(prior, restored.get(key), returned, value, new_sources)
        if version is None:
            report["unchanged"] += 1
            continue
        value, status = version
        updated = save_version(
            session, run, key, patient.data_class, value, list(new_sources.values()), prior, status=status
        )
        if prior:
            replacements[prior.id] = updated
        report["created" if not prior else "updated"] += 1
    if replacements:
        follow_versions(session, replacements)
