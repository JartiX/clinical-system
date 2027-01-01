"""Совпадения со словарём, нормализация кодов и границы упоминаний."""

import re
from dataclasses import dataclass

from ..morphology import analyzer
from .catalog import Term
from .catalog import terms as _terms
from .dosage import _ALIAS_END
from .language import has_predicate
from .language import language as _language

_TRANSLATION = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯё",
    "abcdefghijklmnopqrstuvwxyzабвгдеежзийклмнопрстуфхцчшщъыьэюяе",
)


def _fold(text: str) -> str:
    # Замены символов не меняют смещения относительно исходного фрагмента.
    return text.translate(_TRANSLATION)


_ICD_CYRILLIC = str.maketrans(dict(zip("авсекмнортхуф", "abcekmhoptxyf", strict=True)))
_ICD = re.compile(r"(?<![\w-])[a-zавсекмнортхуф]\d{2}(?:\.\d{1,2})?(?![\w./-])")
_ATC = re.compile(r"[a-z]\d{2}[a-z]{2}\d{2}")
_LOINC = re.compile(r"\d{4,5}-\d")
_SPECIFIC_GRAVITY = re.compile(r"\b(?:уд\.?|удельн\w+)\s*$")


@dataclass(frozen=True)
class Match:
    term: Term
    start: int
    end: int


def _icd_code(code: str) -> str:
    return _fold(code).translate(_ICD_CYRILLIC).upper()


def _code_term(fact_type: str, code: str) -> Term | None:
    return next(
        (term for term in _terms() if term.fact_type == fact_type and term.code == code),
        None,
    )


def normalize_candidate(fact_type: str, label: str, code: str | None = None) -> tuple[str | None, str]:
    """Вернуть код и каноническую подпись, когда запись есть в локальном словаре."""
    clean_label = _fold(label).strip()
    clean_code = _fold(code or "").strip()
    if fact_type == "diagnosis" and _ICD.fullmatch(clean_code or clean_label):
        explicit_code = _icd_code(clean_code or clean_label)
        term = _code_term(fact_type, explicit_code) or _code_term(fact_type, explicit_code.split(".")[0])
        return explicit_code, term.label if term else label.strip()
    for term in _terms():
        if term.fact_type != fact_type:
            continue
        if clean_code and clean_code == _fold(term.code or ""):
            return term.code, term.label
    for term in _terms():
        if term.fact_type == fact_type and (
            clean_label == _fold(term.label) or term.pattern.fullmatch(clean_label)
        ):
            return term.code, term.label
    if fact_type == "medication" and _ATC.fullmatch(clean_code):
        return clean_code.upper(), label.strip()
    if fact_type == "measurement" and _LOINC.fullmatch(clean_code):
        return clean_code, label.strip()
    return None, label.strip()


def _needs_review(hit: Match, clause: str) -> bool:
    term = hit.term
    if term.extension:
        return True
    if not term.original_pattern:
        return False
    matched = term.original_pattern.match(clause, hit.start)
    return not matched or matched.end() != hit.end


def _administrative_heading(before: str, after: str) -> bool:
    """В заголовке перечислены поля формы, а не утверждения о событиях."""
    heading = before.rsplit(":", 1)[-1]
    return bool(
        re.match(r"\s*(?:■+\s*)?:", after)
        and re.search(r"\b(?:о|об|обо)\s+[^:;]+\s+и\s*$", heading)
        and not has_predicate(heading)
    )


def _matches(clause: str) -> list[Match]:
    matches = []
    for term in _terms():
        # Короткий синоним в объединённом шаблоне не должен укорачивать исходное
        # название, например отделять название анализа от его числового значения.
        spans = {(m.start(), m.end()) for m in term.pattern.finditer(clause)}
        if term.original_pattern:
            spans.update((m.start(), m.end()) for m in term.original_pattern.finditer(clause))
        matches.extend(Match(term, start, end) for start, end in sorted(spans, key=lambda s: (s[0], -s[1])))
    for match in _ICD.finditer(clause):
        code = _icd_code(match[0])
        term = _code_term("diagnosis", code) or _code_term("diagnosis", code.split(".")[0])
        related = next(
            (
                hit
                for hit in matches
                if hit.term.fact_type == "diagnosis"
                and (
                    hit.term.code == code or hit.term.code == code.split(".")[0]
                    or (
                        "." in (hit.term.code or "") and code.startswith(hit.term.code)
                        and match.end() <= hit.start
                        and not clause[match.end():hit.start].strip(" :–—-()")
                    )
                )
                and max(hit.start - match.end(), match.start() - hit.end) <= 12
            ),
            None,
        )
        if related:
            matches.remove(related)
            matches.append(
                Match(
                    Term(
                        "diagnosis",
                        code,
                        related.term.label,
                        extension=_needs_review(related, clause),
                    ),
                    min(related.start, match.start()),
                    max(related.end, match.end()),
                )
            )
        elif term or _language()["diagnosis_heading"].search(clause[: match.start()]):
            matches.append(
                Match(
                    Term(
                        "diagnosis",
                        code,
                        term.label if term else code,
                        extension=bool(term and term.extension),
                    ),
                    match.start(),
                    match.end(),
                )
            )
    # Даже уже опубликованное пополнение другого типа не вытесняет штатное
    # упоминание с контекстом, например название препарата перед дозой.
    original = [hit for hit in matches if not _needs_review(hit, clause)]
    candidates = sorted(
        (hit for hit in matches if not _needs_review(hit, clause) or not any(
            base.term.fact_type != hit.term.fact_type and base.start < hit.end and hit.start < base.end
            for base in original
        )),
        key=lambda hit: (-(hit.end - hit.start), hit.start),
    )
    selected = []
    for hit in candidates:
        if not any(other.start < hit.end and hit.start < other.end for other in selected):
            selected.append(hit)
    result: list[Match] = []
    for hit in sorted(selected, key=lambda hit: hit.start):
        if (
            result and hit.term.fact_type == "symptom" and hit.term.code
            and result[-1].term.fact_type == hit.term.fact_type
            and result[-1].term.code == hit.term.code
            and clause[result[-1].end:hit.start].strip() == ":"
            and not clause[:result[-1].start].strip()
            and clause[result[-1].start:result[-1].end] == clause[hit.start:hit.end]
        ):
            # В форме «признак: признак отрицает» первое совпадение — заголовок.
            result.pop()
        if hit.term.fact_type == "event":
            before, after = clause[:hit.start], clause[hit.end:]
            # В составной рубрике «сведения о … и …:» нет события. Смотрим
            # только до ближайшего двоеточия, а не на глаголы в соседних полях.
            heading = before.rsplit(":", 1)[-1]
            if _administrative_heading(before, after):
                continue
            # В реквизитах перед кодом название метода может входить
            # в наименование подразделения, без сообщения о проведении.
            if (
                ":" in after and _ICD.search(after) and not has_predicate(before + after.partition(":")[0])
                and analyzer().parse(clause[hit.start:hit.end])[0].tag.case == "gent"
            ):
                nouns = [analyzer().parse(word)[0].tag for word in re.findall(r"\b[а-я]+\b", heading)]
                if sum(t.POS == "NOUN" and t.case == "gent" for t in nouns) >= 2:
                    continue
        if hit.term.code == "consultation":
            before, after = clause[:hit.start], clause[hit.end:]
            # Пустые реквизиты, рубрики и названия полей сами по себе не
            # устанавливают событие. Учитываем содержательное продолжение.
            if not re.search(r"[а-яa-z]", before + after) or re.search(r"\bдата\s+(?:\w+\s+){0,2}\(?$", before):
                continue
            if re.search(r"\bна\s+$", before) and any(
                form.tag.case == "loct" for form in analyzer().parse(clause[hit.start:hit.end])
            ):
                continue
            if any(f.term.code == hit.term.code and f.start > hit.start for f in selected) and not before.strip():
                continue
        if (
            hit.term.calculation == "weight"
            and _SPECIFIC_GRAVITY.search(clause[: hit.start])
            and not re.search(r"\d\s*уд\.?\s*$", clause[: hit.start])
        ):
            continue
        # Два соседних названия одного вещества через дробь или в скобках
        # поясняют одну позицию. Перед вторым названием не должно быть дозы.
        if (
            result
            and hit.term.fact_type == "medication"
            and hit.term.code
            and result[-1].term.fact_type == "medication"
            and hit.term.code == result[-1].term.code
        ):
            separator = clause[result[-1].end : hit.start].strip()
            if separator == "/" or separator == "(" and _ALIAS_END.match(clause, hit.end):
                if _needs_review(hit, clause):
                    result[-1] = hit
                continue
        result.append(hit)
    return result


def _distance(start: int, end: int, left: int, right: int) -> int:
    return max(0, left - end, start - right)


def _adjacent_code_title(text: str, prior: dict, first: dict) -> bool:
    """Расшифровка сразу за более точным кодом, без смены контекста."""
    code = prior.get("code") or ""
    category = first.get("code") or ""
    return (
        prior["fact_type"] == first["fact_type"] == "diagnosis"
        and "." in category and code != category and code.startswith(category)
        and prior["label"] == code and prior["end"] <= first["start"]
        and re.fullmatch(r"[. \t]*(?:\r?\n[ \t]*)?", text[prior["end"]:first["start"]]) is not None
        and text[prior["start"]:prior["end"]].rstrip().endswith(code)
        and not prior.get("review_reason") and not first.get("review_reason")
        and all(prior.get(k) == first.get(k) for k in ("author", "date", "negated", "uncertain", "precision"))
    )
