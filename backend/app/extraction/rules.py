"""Локальное извлечение кандидатов со ссылками на исходный текст."""

import re
from collections import defaultdict
from datetime import date

from ..morphology import analyzer
from .catalog import Term
from .catalog import terms as _terms
from .dates import find_time_mentions
from .dosage import _DOSE_RE, _PREVIOUS_DOSE
from .event_dates import _date_fields
from .event_intent import _event_fields
from .language import (
    CLINICAL_TYPES as _CLINICAL_TYPES,
)
from .language import (
    boundaries,
    conditional_event,
    has_predicate,
    needs_antecedent,
    speaker,
    subject_of,
    third_party_reference,
)
from .language import (
    language as _language,
)
from .language import (
    reported_author as _author,
)
from .measurement_values import (
    _continued_unit,
    _measurement_fields,
    derive_bmi,
    derive_qtc,
)
from .measurements import (
    dated_lab_row,
    lab_header,
    mask_decimal_intervals,
    separate_study,
    study_context,
    study_lines,
    study_scopes,
)
from .medication_actions import (
    Action,
    _actions,
    _list_continuation,
    _list_heading,
    _med_list,
    _medication_fields,
    _wrapped_regimen,
)
from .negation import _continued_denial, _negated, _negation
from .series import split_series
from .term_matching import (
    Match,
    _adjacent_code_title,
    _administrative_heading,
    _fold,
    _matches,
    _needs_review,
)

__all__ = ["extract"]

_DATE_HEADING = re.compile(r"^\s*дата\s+(?:приема|визита|беседы|осмотра|консультации)\s*[:=]")
_SEQUENCE = re.compile(r"^\s*(?:а\s+)?(?:потом|затем|теперь|через|спустя|впоследствии)\b")
_FORWARD = re.compile(r"\b(?:через|спустя)\s+")


def _read_clause(
    clause: str,
    start: int,
    end: int,
    anchor: date | None,
    author: str,
    context: str | None,
    previous: list[dict],
) -> list[dict]:
    rules = _language()
    author = _author(clause, author)
    if clause.endswith("?") and not rules["diagnosis_heading"].search(clause):
        return []
    hits = _matches(clause)
    meds = [hit for hit in hits if hit.term.fact_type == "medication"]
    actions = _actions(clause, meds)
    continued = []
    previous_meds = [fact for fact in previous if fact["fact_type"] == "medication"]
    has_titration = any(action.action == "change" for action in actions)
    sequence = _SEQUENCE.match(clause)
    has_transition = sequence and any(action.action in {"start", "change", "stop"} for action in actions)
    resumed_intake = any(a.action in {"taking", "not_taking"} for a in actions) and (
        _DOSE_RE.search(clause) or any(a.action == "not_taking" for a in actions)
    )
    if (
        not meds
        and len(previous_meds) == 1
        and previous_meds[0]["author"] == author
        and not previous_meds[0]["negated"]
        and not previous_meds[0]["uncertain"]
        and not previous_meds[0].get("review_reason")
        and (has_transition or resumed_intake or (has_titration or sequence) and _DOSE_RE.search(clause))
    ):
        term = previous_meds[0]
        continued = [Match(Term("medication", term["code"], term["label"]), 0, 0)]
        if not actions:
            actions = [Action("change", term["intent"], 0, 0)]
        meds = continued
    future_plan = any(
        action.intent == "prescription" and clause[action.start : action.end].split(" ", 1)[0].endswith("ть")
        for action in actions
    )
    if (
        any(action.intent == "prescription" for action in actions)
        and re.search(r"\b(?:до|по)\s+\d", clause)
        and not re.search(r"\b(?:с|от)\s+", clause)
        and not rules["history"].search(clause)
    ):
        future_plan = True
    time_sources = {
        fact["date"]: fact
        for fact in previous
        if fact.get("date")
        and fact["precision"] == "day"
        and fact.get("date_origin") == "text"
        and fact["author"] == author
        and not fact.get("negated")
        and not fact.get("uncertain")
        and not fact.get("review_reason")
    }
    previous_source = (
        next(iter(time_sources.values())) if len(time_sources) == 1 and _FORWARD.search(clause) else None
    )
    narrative_anchor = date.fromisoformat(previous_source["date"]) if previous_source else None
    date_text = mask_decimal_intervals(clause) if any(h.term.calculation == "lab" for h in hits) else clause
    times = find_time_mentions(
        date_text, anchor, prefer_future=future_plan, narrative_anchor=narrative_anchor
    )
    if meds and has_titration:
        # В записи «с 1.25 до 2.5 мг» первая дробь похожа на дату без года.
        for dose in _DOSE_RE.finditer(clause):
            if old := _PREVIOUS_DOSE.search(clause[: dose.start()]):
                times = [t for t in times if not (old.start("old") <= t.start < old.end("old"))]
    if (
        meds
        and context
        and not (
            context == "reply"
            or meds[0].start == 0
            or _med_list(clause[: meds[0].start])
            or _list_heading(clause[:meds[0].start])
            or rules["prescription_heading"].match(clause)
            or rules["taken_heading"].match(clause)
        )
    ):
        context = None
    if context == "reply":
        context = "actual"
    repeats = defaultdict(list)
    for position, left, right in split_series(clause, hits):
        repeats[position].append((left, right))
    facts = []
    seen = set()
    for index, hit in enumerate(hits + continued):
        term = hit.term
        negated, check_denial = _negation(clause, hits, index) if index < len(hits) else (False, False)
        uncertain = bool(rules["uncertainty"].search(clause) or re.search(r"\bможет быть\b", clause) or clause.endswith("?"))
        fields = {"negated": negated}
        action = None
        context_source = previous_meds[0] if continued and hit in continued else previous_source
        quote_start = context_source["start"] if context_source else start
        if term.fact_type == "medication":
            if rules["allergy_context"].search(clause[: hit.start]):
                continue
            fields, action = _medication_fields(clause, hit, meds, actions, author, negated, context, times)
        elif term.fact_type == "measurement":
            if context == "prescription" and term.calculation not in {None, "height", "weight", "bmi"}:
                continue
            right = hits[index + 1].start if index + 1 < len(hits) else len(clause)
            value = _measurement_fields(clause, hit, negated, times, right)
            if value is None:
                continue
            fields.update(value)
            if uncertain and "reference_status" in fields:
                fields["reference_status"] = "unknown"
        elif term.fact_type in {"symptom", "event"} and (
            conditional_event(clause[: hit.start], clause[hit.end :])
            or re.search(r"\bпри\s+(?:[а-я]+,\s*)?$", clause[:hit.start]) and (
                _DOSE_RE.search(clause[:hit.start]) or context == "prescription"
                or re.match(r"^[авпс]/[вкм]\b", clause)
            )
        ):
            uncertain = True
            fields.update(review_reason="meaning", quality_issue="condition")
        elif term.fact_type == "event":
            details = _event_fields(
                clause, hit, context, actions, author, times, negated, check_denial, facts, quote_start, end
            )
            if details is None:
                continue
            fields.update(details)
        literal = clause[hit.start : hit.end]
        if term.code == "consultation" or (
            term.fact_type == "event" and not fields.get("intent") and not negated
            and (author != "clinician" or uncertain or re.search(r"\bна\s+$", clause[:hit.start]))
        ):
            fields.setdefault("review_reason", "meaning")
            fields.setdefault("quality_issue", "action")
        if check_denial and term.fact_type not in {"symptom", "medication"}:
            fields.update(review_reason="meaning", quality_issue="denial")
        if term.fact_type == "symptom":
            fields["_literal_span"] = (start + hit.start, start + hit.end)
            if check_denial or negated and any(
                other.term.code == term.code and not _negated(clause, hits, i)
                for i, other in enumerate(hits) if i != index
            ):
                fields.update(review_reason="meaning", quality_issue="denial")
        if literal and _needs_review(hit, clause):
            fields.update(
                review_reason="meaning",
                dictionary_match=True,
                term_literal=literal,
                term_position=start + hit.start,
            )
        if quote_start < start:
            fields["evidence"] = [
                {"start": quote_start, "end": context_source["end"]},
                {"start": start, "end": end},
            ]
        base = {
            "fact_type": term.fact_type,
            "code": term.code,
            "label": term.label,
            "start": quote_start,
            "end": end,
            "author": author,
            "uncertain": uncertain,
            **_date_fields(clause, times, anchor, hit, action, bool(rules["history"].search(clause))),
        }
        # Сохраняем ключ уже существующего первого замера при добавлении повторов.
        # Повтор названия в одном заключении. Сохраняем разные даты и полярности.
        if term.calculation == "ecg" and term.code in seen and any(
            f["code"] == term.code and f["negated"] == negated and f.get("date") == base.get("date") for f in facts
        ):
            continue
        if term.fact_type == "measurement" and term.code in seen:
            base["measurement_position"] = start + hit.start
            fields["evidence"] = [{"start": start + hit.start, "end": start + right}]
        count = len(facts)
        _append_fact(facts, base, fields)
        if term.fact_type == "measurement":
            seen.update(item["code"] for item in facts[count:])
        if (
            term.fact_type != "measurement"
            or not repeats.get(hit.start)
            or negated
            or uncertain
            or "amount" not in fields
        ):
            continue
        for left, right in repeats[hit.start]:
            # Повтор наследует название и контекст. Число и единицу разбираем заново.
            if any(t.start < right and t.end > left for t in times):
                continue
            piece = clause[hit.start : hit.end] + clause[left:right]
            label = Match(term, 0, hit.end - hit.start)
            extra = _measurement_fields(piece, label, False, [], len(piece))
            if not extra or "amount" not in extra:
                continue
            span = {"start": start + left, "end": start + right}
            extra.update(
                **span,
                negated=False,
                measurement_position=span["start"],
                evidence=[{"start": start, "end": start + hit.end}, span],
            )
            if fields.get("dictionary_match"):
                extra.update(dictionary_match=True, review_reason="meaning")
            _append_fact(facts, base, extra)
    return facts


def _append_fact(facts: list[dict], base: dict, fields: dict):
    paired = next((name for name in ("diastolic", "qtc") if name in fields), None)
    second = fields.pop(paired) if paired else None
    facts.append({**base, **fields})
    if paired:
        target = next(t for t in _terms() if t.calculation == paired)
        facts.append({**facts[-1], "code": target.code, "label": target.label, "amount": second})


def _mark_subject(facts: list[dict], header: tuple[int, int] | None):
    for fact in facts:
        fact.update(subject="unclear", review_reason="subject")
        if header:
            span = {"start": header[0], "end": header[1]}
            quotes = fact.setdefault("evidence", [{"start": fact["start"], "end": fact["end"]}])
            if span not in quotes:
                quotes.insert(0, span)


def _dialogue_address(clause: str, items: list[dict]) -> bool:
    """Не присваивать собеседнику вопросы и согласуемое с ним будущее действие."""
    if not any(item["fact_type"] in {"medication", "event"} for item in items):
        return False
    for word in re.findall(r"\b[а-я]+\b", clause)[:5]:
        form = analyzer().parse(word)[0].tag
        if form.POS == "VERB" and (
            form.mood == "impr" or form.person == "2per"
            or form.person == "1per" and form.number == "plur" and form.tense == "futr"
        ):
            return True
    return False


def _previous_question(text: str, start: int) -> tuple[int, int] | None:
    """Учитывать, о ком спрашивают, в коротком ответе без явного подлежащего."""
    prefix = text[max(0, start - 500):start]
    question = re.search(r"([^.!?;\n]+\?)[ \t]*\r?\n(?:[ \t]*\r?\n)?[ \t]*$", prefix)
    if not question:
        return None
    for word in re.findall(r"\b[а-я]+\b", _fold(question[1])):
        form = analyzer().parse(word)[0].tag
        if form.POS == "NPRO" and form.person == "3per":
            left = start - len(prefix)
            return left + question.start(1), left + question.end(1)
    return None


def extract(text: str, doc_date: date | None, doc_type: str) -> list[dict]:
    """Найти кандидатов с точными позициями цитат внутри переданного фрагмента."""
    if doc_type in {"informant_interview", "informant_record"}:
        default_author = "informant"
    elif doc_type == "interview_transcript":
        default_author = "patient"
    else:
        default_author = "clinician" if doc_type in _CLINICAL_TYPES else "unknown"
    facts = []
    offset = 0
    drug_question = False
    previous = []
    section = None
    section_span = None
    header = study = None
    prior_person = None
    kinds = {t.code: t.calculation for t in _terms() if t.calculation}
    lines = study_lines(_fold(text))
    scopes = study_scopes(lines)
    for line_index, source_line in enumerate(lines):
        if not source_line:
            continue
        scope = scopes.get(line_index)
        if not scope and (doc_type in _CLINICAL_TYPES or doc_type == "informant_record"):
            for following_index in range(line_index + 1, len(lines)):
                following = lines[following_index]
                if (
                    not source_line.endswith(("\n", "\r")) or following_index in scopes
                    or not (
                        _wrapped_regimen(source_line.rstrip(), following.strip())
                        or (field := re.match(r"^\s*[а-я]+\b", following)) and
                        _administrative_heading(source_line.rstrip(), following[field.end():])
                    )
                ):
                    break
                # Пробелы той же длины сохраняют смещения в исходном документе.
                source_line = source_line.replace("\r", " ").replace("\n", " ") + following
                lines[following_index] = ""
        skip = scope.skip if scope else 0
        usable = source_line[skip:]
        line = usable.strip()
        line_offset = offset + skip + len(usable) - len(usable.lstrip())
        offset += len(source_line)
        if not line or skip:
            prior_person = None
            previous = []
            if not (
                not line and section_span and not text[section_span[1]:line_offset].strip()
                and line_index + 1 < len(lines) and re.match(r"\s*(?:[-–—•]|\d+[.)])", lines[line_index + 1])
            ):
                section = section_span = None
            header = study = None
            drug_question = False
            if not line:
                continue
        if (
            doc_type == "interview_transcript" and line.endswith(",") and line_index + 1 < len(lines)
            and re.match(r"^\s*[^.:!?\n]{1,36}\?", lines[line_index + 1])
        ):
            previous = []
            prior_person = None
            continue
        if _DATE_HEADING.match(line):
            prior_person = None
            doc_date = next(
                (mention.value for mention in find_time_mentions(line, doc_date) if mention.value), doc_date
            )
            previous = []
            section = None
            section_span = None
            header = study = None
            continue
        role, body = speaker(line)
        author = role or default_author
        if role:
            prior_person = None
            section = section_span = None
        line_offset += len(line) - len(body)
        line = body
        cursor = 0
        replying = drug_question and author == "patient"
        drug_question = (
            author == "clinician" and line.endswith("?") and bool(_language()["drug_question"].search(line))
        )
        if heading := _list_heading(line):
            section, length = heading
            section_span = (line_offset, line_offset + length)
        elif re.match(r"^\s*[а-я][а-я\s-]{1,34}:\s*", line):
            section = section_span = None
        context = "reply" if replying else section
        list_span = section_span
        # Разделитель табличных ячеек заменяем без изменения позиций цитат.
        if re.match(r"^[^;]{1,60};\s*[<>≤≥]?\d+(?:[.,]\d+)?\s*;[^;]+;\s*[\d<>≤≥]", line):
            line = line.replace(";", "|")
        if table := lab_header(line, line_offset):
            prior_person = None
            header = table
            previous = []
            continue
        if header and context != "prescription":
            rows = dated_lab_row(
                header,
                _matches(line),
                line,
                line_offset,
                offset,
                lines[line_index + 1 : line_index + 1 + len(header.dates)],
                author,
            )
            if rows is not None:
                if scope and scope.review:
                    _mark_subject(rows, scope.review)
                facts.extend(rows)
                previous = []
                continue
            if not re.fullmatch(r"[<>≤≥]?\s*\d+(?:[.,]\d+)?", line):
                header = None
        subject = "patient"
        for delimiter in [*boundaries(line), None]:
            if (
                delimiter
                and delimiter[0].startswith(",")
                and re.match(r"(?:через|спустя|затем|потом)\b", line[delimiter.end() :])
                and _language()["uncertainty"].search(line[cursor : delimiter.start()])
            ):
                continue
            limit = (
                delimiter.end()
                if delimiter
                and (delimiter[0] in {"?", "!"} or line.endswith(("рт. ст.", "рт.ст."), 0, delimiter.end()))
                else delimiter.start()
                if delimiter
                else len(line)
            )
            raw_clause = line[cursor:limit]
            clause = raw_clause.strip()
            start = line_offset + cursor + len(raw_clause) - len(raw_clause.lstrip())
            if (
                delimiter is None and line_index + 1 < len(lines)
                and source_line.endswith(("\r", "\n"))
                and line_index + 1 not in scopes
                and (extra := _continued_denial(clause, lines[line_index + 1])
                     or _continued_unit(clause, lines[line_index + 1]))
            ):
                clause = _fold(text[start : offset + extra])
                # Сохраняем исходные координаты остатка строки после переноса.
                following = lines[line_index + 1]
                if following[extra:].startswith(","):
                    extra += 1
                lines[line_index + 1] = " " * extra + following[extra:]
            if subject == "patient" or _language()["new_subject"].match(clause):
                subject = subject_of(clause, _author(clause, author))
            if subject == "other":
                previous = []
                study = None
            elif clause:
                if cursor and (heading := _list_heading(clause)):
                    context, length = heading
                    list_span = (start, start + length)
                # Новое самостоятельное сказуемое завершает предыдущий перечень.
                # Своё действие у текущей позиции извлекается из её же текста.
                if list_span and list_span[1] <= start and has_predicate(clause):
                    context = list_span = section = section_span = None
                previous = _read_clause(
                    clause, start, start + len(clause), doc_date, author, context, previous
                )
                if list_span and context and list_span[1] <= start:
                    for item in previous:
                        if (
                            item["fact_type"] not in {"medication", "event"} or item.get("intent") != context
                            or item.get("evidence") or item.get("action") in {"change", "stop", "not_taking"}
                        ):
                            continue
                        item["evidence"] = [
                            {"start": list_span[0], "end": list_span[1]},
                            {"start": item["start"], "end": item["end"]},
                        ]
                study = study_context(study, clause, start, author, previous, kinds)
                # Реплики без подписей не доказывают, что говорит сам пациент.
                if (
                    doc_type in {"interview_transcript", "informant_interview"}
                    and not role and not _language()["first_person"].search(clause)
                    and (re.search(r"\b(?:вы|вас|вам|ваш\w*)\b", clause) or (
                        line_index + 1 < len(lines) and re.match(r"\s*нет\b", lines[line_index + 1])
                    ) or _dialogue_address(clause, previous))
                ):
                    for item in previous:
                        item.update(review_reason="meaning", quality_issue="author", author="unknown")
                        if item["fact_type"] == "event" and not item.get("intent"):
                            item["intent"] = "mention"
                if (
                    prior_person and doc_type in _CLINICAL_TYPES and not scope and not cursor
                    and separate_study(_fold(text[slice(*prior_person)]), clause)
                ):
                    prior_person = None
                if (
                    previous and not prior_person and not role and not cursor and not has_predicate(clause)
                    and doc_type in {"interview_transcript", "informant_interview"}
                ):
                    prior_person = _previous_question(text, start)
                if needs_antecedent(clause, author, prior_person is not None):
                    _mark_subject(previous, prior_person)
                elif subject == "unclear" or (scope and scope.review):
                    _mark_subject(previous, scope.review if scope else None)
                if facts and previous and _adjacent_code_title(text, facts[-1], previous[0]):
                    # Оставляем точный код и обе части цитаты для проверки врачом.
                    facts[-1].update(end=previous.pop(0)["end"], review_reason="meaning", quality_issue="meaning")
                facts.extend(previous)
            if (
                delimiter and delimiter[0] == ";" and subject == "patient"
                and not any(item.get("review_reason") or item.get("negated") for item in previous)
                and (shared := _list_continuation(clause))
            ):
                context, list_span = shared, (start, start + len(clause))
            elif list_span != section_span and (
                not delimiter or delimiter[0] != ";" or not previous
                or not all(item.get("intent") == context and item.get("action") in {"taking", "prescribed"}
                           and not item.get("review_reason") for item in previous)
            ):
                context, list_span = section, section_span
            if clause:
                prior_person = (start, start + len(clause)) if third_party_reference(clause) else None
            # В «у отца диабет, принимает ...» после запятой субъект не меняется.
            if delimiter and not delimiter[0].startswith(","):
                subject = "patient"
            cursor = delimiter.end() if delimiter else len(line)
    return sorted(
        facts + derive_bmi(facts) + derive_qtc(facts), key=lambda fact: (fact["start"], fact["end"])
    )
