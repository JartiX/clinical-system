"""Языковые признаки, общие для локального разбора и проверки цитат."""

import json
import re
from functools import lru_cache

from ..config import settings
from ..content import get_content
from ..morphology import analyzer
from .catalog import base_terms


@lru_cache
def language() -> dict:
    with (settings.content_dir / "extraction_patterns.json").open(encoding="utf-8") as stream:
        data = json.load(stream)
    rules = {
        key: re.compile(rf"(?<!\w)(?:{pattern})") for key, pattern in data.items() if isinstance(pattern, str)
    }
    rules["actions"] = [
        (action, intent, re.compile(rf"(?<!\w)(?:{pattern})(?!\w)"))
        for action, intent, pattern in data["actions"]
    ]
    rules["speakers"] = {
        key: re.compile(rf"^\s*[-–—]?\s*(?:{pattern})\s*:\s*") for key, pattern in data["speakers"].items()
    }
    rules["reported_by"] = {key: re.compile(pattern) for key, pattern in data["reported_by"].items()}
    rules["staff"] = re.compile(data["speakers"]["clinician"])
    return rules


_WORD = re.compile(r"\b[а-я]{3,48}\b")
_ROLE = re.compile(r"^\s*[-–—]?\s*([а-я]{3,48})\s*:\s*")
_REPORT = re.compile(r"\bсо\s+слов\s+([а-я]{3,48})\b")
_REFERENCE_GROUP = re.compile(r"[(\[]\s*\d+(?:[.,]\d+)?\s*[-–—]\s*\d+[^)\]]*[)\]]")
_OWNER = re.compile(r"\bу\s+(?:\w+\s+){0,2}$")
_PATIENT = re.compile(r"(?:пациент\w*|больн(?:ой|ая|ого|ому|ую))")
_PAST_INTAKE = re.compile(r"\b(?:(?P<negative>не)\s+)?принял[аи]?\b")
_END_INTAKE = re.compile(r"\bпрекрат(?P<form>ил[аи]?|ить)\s+(?:принимать|пить|использовать|вдыхать)\b")


@lru_cache
def _specialties() -> set[str]:
    return {
        entry.label.lower().split()[-1] for entry in get_content().vocabulary if entry.kind == "specialty"
    }


@lru_cache(maxsize=1024)
def _staff(word: str) -> bool:
    normal = analyzer().parse(word)[0].normal_form
    return normal in _specialties() or bool(language()["staff"].fullmatch(normal))


@lru_cache(maxsize=8192)
def person_cases(word: str) -> frozenset[str]:
    """Используем словарный разбор. Догадки о неизвестных терминах могут давать имена."""
    if _PATIENT.fullmatch(word) or not analyzer().word_is_known(word):
        return frozenset()
    forms = analyzer().parse(word)
    main = forms[0]
    if not (main.tag.POS == "NOUN" and main.tag.animacy == "anim" or main.normal_form == "знакомый"):
        return frozenset()
    # Аббревиатуры показателей иногда совпадают со словоформой имени.
    if any(term.pattern.fullmatch(word) for term in base_terms()):
        return frozenset()
    return frozenset(p.tag.case for p in forms if p.normal_form == main.normal_form)


def _modifies_noun(word: str, following: str) -> bool:
    # Например, «рабочим дням» и «рабочим назначено» имеют разный смысл.
    next_word = _WORD.match(following)
    if not next_word:
        return False
    adjectives = {(p.tag.case, p.tag.number) for p in analyzer().parse(word) if p.tag.POS == "ADJF"}
    if not adjectives:
        return False
    noun = analyzer().parse(next_word[0])[0].tag
    return noun.POS == "NOUN" and noun.animacy == "inan" and (noun.case, noun.number) in adjectives


def speaker(text: str) -> tuple[str | None, str]:
    for role, pattern in language()["speakers"].items():
        if match := pattern.match(text):
            return role, text[match.end() :]
    label = _ROLE.match(text)
    if label and "nomn" in person_cases(label[1]):
        return ("clinician" if _staff(label[1]) else "informant"), text[label.end() :]
    return None, text


def reported_author(text: str, fallback: str | None = None) -> str | None:
    for role, pattern in language()["reported_by"].items():
        if pattern.search(text):
            return role
    if (source := _REPORT.search(text)) and "gent" in person_cases(source[1]):
        return "clinician" if _staff(source[1]) else "informant"
    return fallback


def subject_of(clause: str, author: str, *, study: bool = False) -> str:
    """Отличать владельца данных от источника сообщения и исполнителя назначения."""
    rules = language()
    _, text = speaker(_REFERENCE_GROUP.sub(" ", clause))
    if author == "informant" and rules["first_person"].search(text):
        return "other"
    reported = _REPORT.search(text)
    ambiguous = bool(rules["unclear_subject"].search(text))
    treatment = rules["other_treatment"].search(text)
    for word in _WORD.finditer(text):
        if reported and word.span() == reported.span(1):
            continue
        cases = person_cases(word[0])
        if not cases:
            continue
        before, after = (
            text[max(0, word.start() - 100) : word.start()],
            text[word.end() : word.end() + 60].lstrip(),
        )
        if _modifies_noun(word[0], after):
            continue
        owner = "gent" in cases and (study or _OWNER.search(before))
        recipient = "datv" in cases and treatment
        actor = "nomn" in cases and (
            rules["personal_action"].match(after) or _PAST_INTAKE.match(after) or _END_INTAKE.match(after)
        )
        # У врача и у пациента разные роли в «врач назначил» и «у врача выявлено».
        is_staff = _staff(word[0])
        if is_staff and re.search(
            r"\b(?:консультаци\w*|осмотр\w*|прием\w*|обследовани\w*|экг\s+у)\s+(?:у\s+)?$", before
        ):
            continue
        if owner or recipient or (actor and not is_staff):
            if author == "informant" and not reported:
                return "unclear"
            return "other"
        if not is_staff and cases.intersection({"nomn", "datv", "gent"}):
            ambiguous = True
    return "unclear" if ambiguous else "patient"


_STOP = re.compile(r"[!?;]+|\.(?!\d)|,\s*")
_SHORT = re.compile(r"\b(?:таб|мл|мм|рт|уд|реф|ч|з|ед|изм|ч\.\s?с|с\.\s?с)$")
_AFTER_YEAR = re.compile(r"\s+(?:сегодня|вчера|назнач\w*|нача\w*|принима\w*|пациент\w*)\b")
_NEXT = re.compile(
    r"(?:а|но|зато|однако|затем|потом|через|спустя|(?:на\s+)?(?:повторн\w*\s+)?экг|"
    r"я|мне|у\s+\w+|(?:(?:фактически|реально|пациент\w*)\s+)?(?:не\s+)?принима(?:ю|ет|л[аи]?))\b"
)


def boundaries(text: str):
    """Разделить высказывания, сохраняя сокращения, дроби и позиции в оригинале."""
    last = depth = clause_start = 0
    for mark in _STOP.finditer(text):
        part = text[last : mark.start()]
        depth = max(0, depth + part.count("(") - part.count(")"))
        last = mark.end()
        if mark[0].startswith(","):
            if _REPORT.fullmatch(text[clause_start : mark.start()].strip()):
                continue
            if not _NEXT.match(text, mark.end()) or depth:
                continue
        elif mark[0] == ".":
            prefix = text[max(0, mark.start() - 12) : mark.start()]
            if _SHORT.search(prefix):
                continue
            if re.search(r"\bст$", prefix) and re.match(r"\s*,", text[mark.end() :]):
                continue
            if re.search(r"\bг$", prefix) and not _AFTER_YEAR.match(text, mark.end()):
                continue
        clause_start = mark.end()
        yield mark


def conditional_event(before: str, after: str) -> bool:
    """В «при … носить» событие — условие рекомендации, в «при … носил» — часть анамнеза."""
    if not re.search(r"\bпри\s+$", before):
        return False
    for word in _WORD.finditer(after):
        form = analyzer().parse(word[0])[0].tag
        if form.POS in {"INFN", "VERB"}:
            return form.POS == "INFN" or form.mood == "impr"
    return False


def third_party_reference(text: str) -> bool:
    """Соседняя фраза о человеке требует сверки отсылки, даже без известной роли."""
    return any(
        person_cases(word[0])
        and not _staff(word[0])
        and not _modifies_noun(word[0], text[word.end() : word.end() + 60].lstrip())
        for word in _WORD.finditer(text)
    )


def needs_antecedent(text: str, author: str, previous_person: bool = False) -> bool:
    """В расшифровке пациент может продолжить рассказ о третьем лице без его имени."""
    if (
        author != "patient"
        or language()["first_person"].search(text)
        or language()["new_subject"].match(text)
    ):
        return False
    return previous_person or bool(re.match(r"^(?:он[аи]?|у (?:него|нее|них)|ему|ей|им)\b", text))
