"""Языковые признаки, общие для локального разбора и проверки цитат."""

import json
import re
from functools import lru_cache

from ..config import settings
from ..content import get_content
from ..morphology import analyzer
from .catalog import base_terms

CLINICAL_TYPES = frozenset({
    "psychiatric_exam",
    "specialist_consultation",
    "day_hospital",
    "referral",
    "emergency_visit",
    "discharge_summary",
    "progress_note",
    "stage_epicrisis",
    "instrumental_study",
})
ASSERTION_BREAK = re.compile(r"[!?;]+|(?<!\bтаб)\.(?!\d)|\n+")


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
    # У сложных специальностей сохраняется вторая основа («нейрохирург»).
    return any(
        role in _specialties() or language()["staff"].fullmatch(role)
        for role in (normal, *(normal[i:] for i in range(2, len(normal) - 5)))
    )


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


def _owner(prefix: str) -> bool:
    """Между «у» и владельцем допустимы определения, но не другое подлежащее."""
    match = _OWNER.search(prefix)
    if not match:
        return False
    return not any(
        _PATIENT.fullmatch(word) or _main_form(word).POS in {"NOUN", "VERB"}
        for word in match[0].split()[1:]
    )


def _patient_actor(text: str) -> bool:
    """«Затем пациент сообщил» меняет тему, а «со слов мужа пациентки» — нет."""
    for word in re.finditer(r"\bпациент[а-я]*\b", text):
        form = _main_form(word[0])
        if form.case == "nomn" and form.number == "sing":
            return True
    return False


def has_speech_recipient(text: str) -> bool:
    """Адресат перед глаголом речи не становится автором сообщения или его субъектом."""
    first = _WORD.match(text)
    if not first or "datv" not in person_cases(first[0]):
        return False
    # У омонимичной формы может быть и именительный множественного числа,
    # но с глаголом в единственном числе согласовать его нельзя.
    if any(p.tag.case == "nomn" and p.tag.number == "sing" for p in analyzer().parse(first[0])):
        return False
    return bool(
        re.match(r"\s+[а-я]+\s*,\s*что\s+", text[first.end():])
        and _dependent_noun(text, first)
    )


def _dependent_noun(text: str, word: re.Match) -> bool:
    """Отличать объект переживаний и зависимое существительное от действующего лица."""
    before = text[: word.start()]
    forms = analyzer().parse(word[0])
    after = text[word.end():].lstrip()
    if _owner(before) or language()["personal_action"].match(after):
        return False
    # В «рекомендовано обратиться к врачу» дательный управляется предлогом,
    # тогда как в «врачу рекомендовано лечение» он обозначает получателя.
    destination = re.search(r"\bк(?:о)?\s+((?:[а-я]+\s+){0,2})$", before)
    if (
        destination and any(p.tag.case == "datv" for p in forms)
        and (forms[0].normal_form == "специалист" or _staff(word[0]))
        and all(_main_form(modifier).POS == "ADJF" for modifier in destination[1].split())
    ):
        return True
    # Услуга в перечне может быть названа без специальности врача.
    # Владелец результата («анализы специалиста») требует отдельной проверки.
    service = re.search(r"\b(?:консультаци\w*|осмотр\w*|прием\w*)\s+((?:[а-я]+\s+){0,2})$", before)
    if (
        service and any(p.tag.case == "gent" for p in forms)
        and (forms[0].normal_form == "специалист" or _staff(word[0]))
        and all(_main_form(modifier).POS == "ADJF" for modifier in service[1].split())
    ):
        return True
    # В составной должности второе слово уточняет специальность того же врача.
    if (head := re.search(r"\b([а-я]+)-$", before)) and _staff(head[1]):
        base = _main_form(head[1])
        if any((p.tag.case, p.tag.number) == (base.case, base.number) for p in forms):
            return True
    # Между двумя однородными инфинитивами дополнение не является
    # самостоятельным действующим лицом («стал опасаться коллег, избегать встреч»).
    if forms[0].tag.number == "plur" and not person_cases(word[0]).intersection({"nomn", "datv"}):
        previous = re.search(r"\b([а-я]+)\s+$", before)
        following = re.match(r",\s*([а-я]+)\b", after)
        if (
            previous and following and _main_form(previous[1]).POS == _main_form(following[1]).POS == "INFN"
            and _main_form(previous[1]).transitivity == "intr"
            and not language()["other_treatment"].search(text)
        ):
            return True
    # В «сестре объясняет, что...» адресат в дательном падеже не
    # является подлежащим. У получателя назначения иная роль.
    if any(p.tag.case == "datv" for p in forms) and not language()["other_treatment"].search(text):
        if (
            forms[0].tag.number == "plur" and re.search(r"\b(?:о|об)\s+(?:[а-я]+\s+){1,2}$", before)
            and (predicate := re.match(r"не\s+([а-я]+)\b", after))
        ):
            form = _main_form(predicate[1])
            if form.POS == "VERB" and form.number == "sing" and form.transitivity == "tran":
                return True
        speech = re.match(r"([а-я]+)\s*,\s*что\b", after)
        if not speech and re.match(r",\s*что\b", after):
            speech = re.search(r"\b([а-я]+)\s+$", before)
        if speech:
            verb = _main_form(speech[1])
            if verb.POS == "VERB" and verb.number == "sing" and (
                verb.transitivity == "tran" or _patient_actor(before)
            ):
                return True
        # У «по цветам» несколько одинаково вероятных словарных разборов.
        # Дательный после предлога сам по себе не задаёт нового субъекта.
        if re.search(r"\bпо\s+$", before) and any(
            p.tag.case == "datv" and p.tag.animacy == "inan" for p in forms
        ):
            return True
    # Родительный падеж после предлога здесь указывает на сопровождающего.
    if any(p.tag.case == "gent" for p in forms):
        escort = re.search(r"\bв\s+сопровождении\s+((?:[а-я]+\s+){0,2})$", before)
        if escort and all(_main_form(w).POS == "ADJF" for w in escort[1].split()):
            return True
    # В «переживает за брата» форма винительного совпадает с родительным.
    if re.search(r"(?<!-)\bза\s+$", before) and any(p.tag.case == "accs" for p in forms):
        return True
    if re.search(r"\b(?:страх|боязнь)\s+$", before) and any(p.tag.case == "gent" for p in forms):
        return True
    # В отрицательной именной конструкции словарь иногда предлагает
    # только одушевлённую форму, несовместимую с согласованным определением.
    if re.match(r"нет\b", after) and (modifier := re.search(r"\b([а-я]+)\s+$", before)):
        singular = any(
            p.tag.POS == "ADJF" and p.tag.case == "gent" and p.tag.number == "sing"
            for p in analyzer().parse(modifier[1])
        )
        if singular and all(
            p.tag.number == "plur" and p.tag.case == "nomn" for p in forms
        ):
            return True
    # «Отёки лица», «отёки рук и лица»: у второго существительного
    # есть неодушевлённый разбор в родительном падеже. «У третьего лица»
    # и «доверенные лица» сохраняют исходную проверку человека.
    if not any(p.tag.animacy == "inan" and p.tag.case == "gent" for p in forms):
        return False
    head = re.search(r"\b([а-я]+)\s+(?:и\s+)?$", before)
    if not head:
        return False
    return any(
        p.tag.POS == "NOUN" and p.tag.animacy == "inan"
        for p in analyzer().parse(head[1])
    )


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
        if _modifies_noun(word[0], after) or _dependent_noun(text, word):
            continue
        owner = "gent" in cases and (study or _owner(before))
        recipient = "datv" in cases and treatment
        actor = "nomn" in cases and (
            rules["personal_action"].match(after) or _PAST_INTAKE.match(after) or _END_INTAKE.match(after)
        )
        # У врача и у пациента разные роли в «врач назначил» и «у врача выявлено».
        is_staff = _staff(word[0])
        if is_staff and re.search(
            r"\b(?:(?:консультаци\w*|наблюдени\w*|осмотр\w*|прием\w*|обследовани\w*|экг)\s+(?:у\s+)?"
            r"|(?:был[аи]?|наблюда\w*ся|обратил(?:ся|ась))\s+[ку]\s+)$", before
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
_SHORT = re.compile(r"\b(?:табл?|капс|tabl?|caps?|мл|мм|рт|уд|реф|ч|з|ед|изм|ч\.\s?с|с\.\s?с)$")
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
            if _SHORT.search(prefix) or re.search(r"\b(?:общ|(?:не)?прям|непр)$", prefix):
                continue
            if re.search(r"\d\s*р$", prefix) and not text[mark.end():].strip():
                continue
            if re.search(r"(?<![а-яa-z])т$", prefix) and re.match(r"\s*[а-яa-z]", text[mark.end():]):
                continue
            if re.search(r"\bсут$", prefix) and re.match(r"\s*\d+\s*(?:р|раз)\b", text[mark.end():]):
                continue
            if re.search(r"\bст$", prefix) and re.match(r"\s*,", text[mark.end() :]):
                continue
            if re.search(r"\bг$", prefix) and not _AFTER_YEAR.match(text, mark.end()):
                continue
        clause_start = mark.end()
        yield mark


def conditional_event(before: str, after: str) -> bool:
    """В «при … носить» событие — условие рекомендации, в «при … носил» — часть анамнеза."""
    if not re.search(r"\bпри\s+(?:\w+\s+){0,3}$", before):
        return False
    for word in _WORD.finditer(after):
        form = analyzer().parse(word[0])[0].tag
        if form.POS in {"INFN", "VERB"}:
            return form.POS == "INFN" or form.mood == "impr"
    return bool(re.match(r"\s*(?:\w+\s+){0,4}[-–—]\s*\w", after))


def has_dependent_person_form(text: str) -> bool:
    """Есть ли форма, которую раньше ошибочно принимали за упоминание другого лица."""
    return any(person_cases(word[0]) and _dependent_noun(text, word) for word in _WORD.finditer(text))


def third_party_reference(text: str) -> bool:
    """Соседняя фраза о человеке требует сверки отсылки, даже без известной роли."""
    reported = _REPORT.search(text)
    return any(
        person_cases(word[0])
        and not (reported and word.span() == reported.span(1))
        and not _dependent_noun(text, word)
        and not _staff(word[0])
        and not _modifies_noun(word[0], text[word.end() : word.end() + 60].lstrip())
        for word in _WORD.finditer(text)
    )


def possible_possessor(text: str) -> bool:
    """Родительный падеж в пояснении может указывать владельца жалобы."""
    for word in _WORD.finditer(text):
        cases = person_cases(word[0])
        if "gent" not in cases:
            continue
        # У «знакомые лица» определение согласуется с именительным множественного,
        # хотя без контекста у существительного возможен и родительный единственного.
        modifier = re.search(r"\b([а-я]+)\s+$", text[:word.start()])
        if "nomn" in cases and modifier:
            form = _main_form(modifier[1])
            if form.POS == "ADJF" and form.case == "nomn" and any(
                p.tag.case == "nomn" and p.tag.number == form.number for p in analyzer().parse(word[0])
            ):
                continue
        return True
    return False


def needs_antecedent(text: str, author: str, previous_person: bool = False) -> bool:
    """Без явной смены лица автор может продолжить рассказ о другом человеке."""
    if (
        author not in {"patient", "clinician", "informant"}
        or language()["first_person"].search(text)
        or language()["new_subject"].match(text)
        or _patient_actor(text)
    ):
        return False
    return previous_person or bool(
        author == "patient" and re.match(r"^(?:он[аи]?|у (?:него|нее|них)|ему|ей|им)\b", text)
    )


def temporal_boundary(text: str, position: int) -> int:
    """Вернуть начало части с самостоятельным временем относительно другого события."""
    return max(
        (m.end() for m in re.finditer(r",\s*(?:после|до)\s+котор\w+\b", text[:position])),
        default=0,
    )


@lru_cache(maxsize=4096)
def _main_form(word: str):
    return analyzer().parse(word)[0].tag


def has_predicate(text: str) -> bool:
    """Новое сказуемое ограничивает область предшествующего отрицания."""
    return any(_main_form(word[0]).POS in {"VERB", "PRTS"} for word in _WORD.finditer(text))


def intervening_adverbial(text: str) -> bool:
    """Пропустить краткое обстоятельство вроде «при осмотре» или «на момент беседы»."""
    if not re.fullmatch(r"(?:[а-я]+\s+){1,5}", text):
        return False
    words = [_main_form(word) for word in text.split()]
    if all(word.POS == "ADVB" for word in words):
        return True
    if words[0].POS != "PREP" or words[-1].POS != "NOUN":
        return False
    return all(
        word.POS in {"NOUN", "ADJF"} and word.animacy != "anim" and word.case != "nomn"
        for word in words[1:]
    )
