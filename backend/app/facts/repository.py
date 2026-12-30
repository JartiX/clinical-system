"""Версии фактов и привязка к неизменяемым фрагментам источников."""

import hashlib
import json
import uuid
from datetime import UTC, date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..models import Document, Fact, FactSource, Fragment, IngestionRun, Patient
from .schema import Review, corrected_value


class StaleFact(ValueError):
    pass


def lock_patient(session: Session, patient_id: uuid.UUID):
    # Все изменения карты берут блокировку в одном порядке, включая правки и отзыв файла.
    return session.scalars(select(Patient).where(Patient.id == patient_id).with_for_update()).one()


def is_text_fact(fact: Fact) -> bool:
    return fact.logical_key.startswith("extracted:") and "source_method" in fact.value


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
    body = json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()
    return "extracted:" + hashlib.sha256(body).hexdigest()


def source_key(src: FactSource):
    return src.fragment_id, src.quote_start, src.quote_end


def nested_quotes(a: FactSource, b: FactSource) -> bool:
    return a.fragment_id == b.fragment_id and (
        a.quote_start <= b.quote_start and b.quote_end <= a.quote_end
        or b.quote_start <= a.quote_start and a.quote_end <= b.quote_end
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


def _day(value):
    return date.fromisoformat(value) if value else None


def save_version(
    session: Session,
    run: IngestionRun,
    key: str,
    data_class: str,
    value: dict,
    sources: list[FactSource],
    previous: Fact | None,
    *,
    status="unconfirmed",
) -> Fact:
    if not sources:
        raise ValueError("Нельзя сохранить факт без цитаты")
    if previous:
        previous.is_current = False
    method = value["source_method"]
    epistemic = {"patient": "patient_reported", "informant": "informant_reported"}.get(
        value["author"], "model_extracted" if method == "model" else "rule_derived"
    )
    fact = Fact(
        id=uuid.uuid4(),
        patient_id=run.patient_id,
        ingestion_run_id=run.id,
        logical_key=key,
        data_class=data_class,
        version=previous.version + 1 if previous else 1,
        is_current=True,
        supersedes_id=previous.id if previous else None,
        confirmation_status=status,
        created_by=run.agent,
        fact_type=value["fact_type"],
        code=value.get("code"),
        negated=value["negated"],
        occurred_start=_day(value.get("date")),
        occurred_end=_day(value.get("end_date")),
        occurred_precision=value["precision"],
        known_at=_day(value.get("known_at")),
        epistemic_status=epistemic,
        value=value,
        sources=[
            FactSource(fragment_id=s.fragment_id, quote_start=s.quote_start, quote_end=s.quote_end, quote=s.quote)
            for s in sources
        ],
    )
    session.add(fact)
    return fact


def check_transition(fact: Fact, status: str) -> None:
    """Исправленный факт уже проверен. Новая версия требует изменения решения или полей."""
    previous = fact.confirmation_status
    if status == "confirmed" and previous in {"confirmed", "corrected"}:
        raise StaleFact("Факт уже принят. Чтобы изменить сведения, откройте пересмотр решения.")
    if status == "rejected" and previous == "rejected":
        raise StaleFact("Факт уже отклонён. Повторно отклонять его не требуется.")


def review_fact(session: Session, fact_id: uuid.UUID, decision: Review) -> Fact:
    from ..assistant.hints import catalog_state, follow_versions

    owner = session.scalar(select(Fact.patient_id).where(Fact.id == fact_id))
    if owner is None:
        raise LookupError("Факт не найден")
    lock_patient(session, owner)
    fact = session.scalar(select(Fact).where(Fact.id == fact_id).execution_options(populate_existing=True))
    if not fact or not is_text_fact(fact):
        raise LookupError("Факт не найден")
    if not fact.is_current or any(not s.fragment.document.is_current for s in fact.sources):
        raise StaleFact("Факт изменился. Обновите карту и проверьте актуальную версию")
    check_transition(fact, decision.status)
    value = dict(fact.value)
    if value.get("review_reason") and decision.status != "rejected":
        if not decision.verified_context:
            raise ValueError("Подтвердите смысл цитаты и её принадлежность пациенту")
        value.pop("review_reason")
        value["subject"] = "patient"
    if decision.changes or value.get("term_candidate") and decision.status != "rejected":
        from ..extraction.catalog import active_catalog, terms

        with active_catalog(session):
            if decision.changes:
                value = corrected_value(value, decision.changes)
            if (value.get("term_candidate") and not value.get("code")
                    and not {"label", "fact_type"}.intersection(decision.changes)):
                # При подтверждении действуют те же ограничения на код и единицу, что в подсказке.
                state, term = catalog_state(value, terms())
                if state == "recognized":
                    value.update(code=term.code, label=term.label, dictionary_match=True)
    value.pop("model_suggestion", None)
    if {"fact_type", "label"}.intersection(decision.changes):
        # Синоним из старого извлечения мог относиться к другому понятию.
        value.pop("alias_candidate", None)
    if value.get("code") or decision.status == "rejected":
        value.pop("alias_candidate", None)
    value.pop("model_subject", None)
    value.pop("quality_issue", None)
    value.pop("previous_quality_issue", None)
    value.pop("negation_scope", None)
    value.update(reviewer=decision.reviewer, review_note=decision.note)
    run = IngestionRun(
        id=uuid.uuid4(),
        patient_id=owner,
        kind="fact_review",
        agent=decision.reviewer,
        status="done",
        finished_at=datetime.now(UTC),
    )
    session.add(run)
    session.flush()
    new = save_version(
        session, run, fact.logical_key, fact.data_class, value, fact.sources, fact, status=decision.status
    )
    follow_versions(session, {fact.id: new})
    run.report = {
        "status": decision.status,
        "fact_id": str(new.id),
        "version": new.version,
        "changed_fields": sorted(decision.changes),
    }
    if (
        decision.status == "confirmed" and fact.confirmation_status == "unconfirmed"
        and not fact.value.get("review_reason") and not decision.changes
        and value.get("code") == fact.code and value.get("label") == fact.value.get("label")
    ):
        # Утверждение и привязка к источнику остались прежними. Сохраняем адрес
        # уже выполненной сверки. При правке, смене источника или возврате из
        # отклонённых этот адрес не наследуется.
        run.report = {**run.report, "comparison_origin": str(fact.id)}
    session.flush()
    return new


def load_facts(session, patient_id, *, key=None):
    query = select(Fact).where(
        Fact.patient_id == patient_id,
        Fact.logical_key.startswith("extracted:"),
        Fact.value.has_key("source_method"),
    )
    if key is not None:
        query = query.where(Fact.logical_key == key).order_by(Fact.version.desc())
    else:
        query = query.where(Fact.is_current.is_(True)).order_by(Fact.occurred_start.asc().nulls_last(), Fact.id)
    return list(
        session.scalars(
            query.options(
                selectinload(Fact.sources).selectinload(FactSource.fragment).selectinload(Fragment.document)
            )
        )
    )


def _context(text: str, start: int, end: int) -> tuple[str, str]:
    """Дословное окружение с границами между словами, максимум по 80 символов."""
    left, right = max(0, start - 80), min(len(text), end + 80)
    if left:
        while left < start and not text[left - 1].isspace() and not text[left].isspace():
            left += 1
    if right < len(text):
        while right > end and not text[right - 1].isspace() and not text[right].isspace():
            right -= 1
    return text[left:start], text[end:right]


def as_dict(fact: Fact) -> dict:
    sources = []
    for src in fact.sources:
        doc = src.fragment.document
        a, b = src.quote_start, src.quote_end
        before, after = _context(doc.text, a, b)
        sources.append(
            {
                "doc_id": str(doc.id),
                "title": doc.title,
                "doc_date": doc.doc_date.isoformat() if doc.doc_date else None,
                "quote": src.quote,
                "before": before,
                "after": after,
                "start": a,
                "end": b,
                "fragment_id": str(src.fragment_id),
            }
        )
    sources.sort(key=lambda s: (s["doc_date"] or "", s["doc_id"], s["start"]))
    return {
        **fact.value,
        "id": str(fact.id),
        "status": fact.confirmation_status,
        "version": fact.version,
        "sources": sources,
        "created_at": fact.created_at.isoformat(),
        "start": fact.value.get("measurement_position", sources[0]["start"] if sources else 0),
    }


def text_documents(patient_id):
    return (
        select(Document)
        .where(
            Document.patient_id == patient_id,
            Document.is_current.is_(True),
            Document.date_source != "table",
            # В ранних версиях у таблицы без отметок времени источник даты был «none».
            ~Document.fragments.any(Fragment.kind == "table_row"),
        )
        .order_by(Document.doc_date.asc().nulls_last(), Document.id)
    )


def latest_facts(session, patient):
    latest = (
        select(Fact.logical_key, func.max(Fact.version).label("version"))
        .where(
            Fact.patient_id == patient.id,
            Fact.logical_key.startswith("extracted:"),
            Fact.value.has_key("source_method"),
        )
        .group_by(Fact.logical_key)
        .subquery()
    )
    old = session.scalars(
        select(Fact)
        .join(latest, (Fact.logical_key == latest.c.logical_key) & (Fact.version == latest.c.version))
        .where(Fact.patient_id == patient.id)
        .options(selectinload(Fact.sources))
    )
    return {fact.logical_key: fact for fact in old}


def restored_facts(session, patient, previous, restored_sources, restored_fact_ids):
    if not restored_sources:
        return {}
    # В старых отчётах нет списка версий. Для них доступна только последняя версия.
    if restored_fact_ids is None:
        return previous
    snapshots = session.scalars(
        select(Fact)
        .where(Fact.patient_id == patient.id, Fact.id.in_(restored_fact_ids))
        .options(selectinload(Fact.sources))
    )
    return {fact.logical_key: fact for fact in snapshots if is_text_fact(fact)}


def matching_decision(prior, snapshot, restored_sources, new_keys):
    """Проверка расчётов и сохранение факта должны учитывать одно и то же решение."""
    if prior and any(source_key(s) in new_keys for s in prior.sources):
        return prior
    if snapshot and any(s.fragment_id in restored_sources and source_key(s) in new_keys for s in snapshot.sources):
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
                    fact.value.get(field) == target.get(field) for field in (
                        "date", "dose", "amount", "unit", "measurement_position", "term_position",
                        "subject_position", "strength", "end_date",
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
                    and sources[k].quote_end < src.quote_end for k in matches
                )
                if (not checked and not prior_context) or source_key(src) in sources:
                    continue
                # Для решения врача сохраняем именно проверенные границы фразы.
                for match in matches:
                    sources.pop(match)
            else:
                missing = True
            sources[source_key(src)] = src

        if (checked or not fact.is_current or fact.value.get("derived") or key not in values
                or not any(s.fragment_id in allowed for s in fact.sources)):
            return
        # Отсутствие хотя бы одной цитаты учитываем только после полного прохода.
        # При локальном или частичном запуске прежнее сомнение остаётся в силе.
        value = values[key]
        prior_issue = fact.value.get("quality_issue")
        if prior_issue == "not_repeated":
            prior_issue = fact.value.get("previous_quality_issue")
        if (missing and complete) or (not complete and fact.value.get("quality_issue") == "not_repeated"):
            updated = {**value, "review_reason": value.get("review_reason") or "meaning", "quality_issue": "not_repeated"}
            issue = value.get("quality_issue") or prior_issue
            if issue and issue != "not_repeated":
                updated["previous_quality_issue"] = issue
            values[key] = updated
        elif prior_issue and not value.get("quality_issue"):
            values[key] = {**value, "review_reason": value.get("review_reason") or "meaning", "quality_issue": prior_issue}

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
                        prior and prior.confirmation_status != "unconfirmed"
                        and short in old_keys and source_key(src) not in old_keys
                    )
                    new_sources.pop(source_key(src) if keep_short else short)
        flagged = (
            prior
            and prior.confirmation_status == "unconfirmed"
            and (
                value.get("review_reason") != prior.value.get("review_reason")
                or value.get("quality_issue") != prior.value.get("quality_issue")
                or value.get("previous_quality_issue") != prior.value.get("previous_quality_issue")
                or value.get("subject") != prior.value.get("subject")
                or value.get("model_suggestion") != prior.value.get("model_suggestion")
                or value.get("model_subject") != prior.value.get("model_subject")
                or value.get("negation_scope") != prior.value.get("negation_scope")
                or value.get("dictionary_match") != prior.value.get("dictionary_match")
                or value.get("term_candidate") != prior.value.get("term_candidate")
                or value.get("alias_candidate") != prior.value.get("alias_candidate")
                or any(
                    value.get(field) != prior.value.get(field)
                    for field in (
                        "code", "label", "negated", "uncertain", "author", "date", "precision", "dose",
                        "action", "intent", "strength", "frequency", "reason", "unit", "amount",
                    )
                )
            )
        )
        corrected_input = prior and value.get("calculation") == "bazett" and (
            bool(prior.value.get("input_corrected")) != bool(value.get("input_corrected"))
        )
        if prior and prior.is_current and old_keys == set(new_sources) and not flagged and not corrected_input:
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
