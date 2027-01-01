"""Термин из источника проверяется независимо от клинической интерпретации."""

import re
from dataclasses import dataclass, field

from ..facts.medication import FREQUENCY
from ..model_gateway import GatewayError
from ..model_privacy import require_safe_text
from ..morphology import analyzer
from .catalog import suggestion_key, terms
from .dosage import _DOSE_RE, _ORAL_FORM
from .language import has_predicate, language
from .medication_actions import _FORM_NAME, _actions
from .model_context import has_negation
from .quote_alignment import EvidenceWindow
from .term_matching import _fold, _matches
from .term_text import term_name

_KINDS = frozenset({"symptom", "event", "measurement", "medication", "diagnosis"})


def exact_term(phrase: str, quote: str, *, exact: bool = True) -> tuple[int, int]:
    """Общая граница термина в цитате для подсказок и проверяемых утверждений."""
    if not isinstance(phrase, str) or term_name(phrase) != phrase:
        raise ValueError()
    folded = _fold(phrase)
    if _matches(folded) or _actions(folded) or _DOSE_RE.search(folded):
        raise ValueError()
    pattern = re.escape(phrase if exact else folded)
    matches = list(re.finditer(r"(?<!\w)" + pattern + r"(?!\w)", quote if exact else _fold(quote)))
    if len(matches) != 1:
        raise ValueError()
    return matches[0].span()


def is_concept_name(phrase, kind):
    """Отличать самостоятельное название от целой реплики, действия, числа или отрицания."""
    if has_negation(phrase) or any(w.isdecimal() for w in phrase.split()):
        return False
    words = re.findall(r"[а-яёa-z]+", _fold(phrase))
    if not words:
        return False
    tags = [analyzer().parse(word)[0].tag for word in words]
    if any(t.POS == "NPRO" for t in tags):
        return False
    # У симптома или события бывает глагольная дословная формулировка.
    # Изолированное действие не указывает, что именно произошло.
    verb = any(t.POS in {"VERB", "GRND", "INFN"} for t in tags)
    if verb and (kind not in {"symptom", "event"} or not any(t.POS == "NOUN" for t in tags)):
        return False
    if tags[-1].POS in {"PREP", "CONJ", "PRCL"}:
        return False
    if len(tags) == 1 and tags[0].POS in {"ADJF", "ADJS", "PRTF", "PRTS", "ADVB"}:
        return False
    if kind == "medication" and len(words) == 1:
        # Подписи бланков задаются вместе с остальными языковыми маркерами.
        return not language()["therapy_category"].fullmatch(words[0])
    return True


def _form_caption(source, start, end):
    """В форме подпись стоит перед разделителем, иногда с пояснением в скобках."""
    tail = source.text[end:source.window.end]
    separator = re.match(r"[ \t]*(?:\([^()\n:]*\)[ \t]*)?[:=]", tail)
    if not separator or not source.visible(end, end + separator.end()):
        return False
    left = max(source.window.start, max(source.text.rfind(c, source.window.start, start) for c in "\n.;!?:=") + 1)
    return left == start or (
        source.visible(left, start) and not has_predicate(_fold(source.text[left:start]))
    )


def _medication_name(phrase, words):
    """Отделить название от режима, формы выпуска и перечисления препаратов."""
    if FREQUENCY.search(phrase):
        return False
    for index, word in enumerate(words):
        # Одиночная буква после названия может быть частью торгового имени.
        if _ORAL_FORM.fullmatch(word) or (not index or len(word) > 1) and re.fullmatch(_FORM_NAME, word):
            return False
        lemma = _fold(analyzer().parse(word)[0].normal_form)
        if language()["therapy_category"].fullmatch(lemma) or lemma in {"прием", "доза", "курс"}:
            return False
    # «Раствор Рингера» может быть цельным названием. Форма после названия
    # и указание назначения через «для» не входят в самостоятельную статью.
    return words[-1] != "раствор" and not any(w in {"и", "или", "либо", "для"} for w in words)


def _standalone_term(source, kind, start, end, doc_type):
    """Проверка резервной заявки не меняет правила привязки клинического факта."""
    phrase = _fold(source.text[start:end])
    words = phrase.split()
    if kind == "medication":
        return _medication_name(phrase, words)
    if kind not in {"symptom", "event"}:
        return True
    if kind == "event" and doc_type == "administrative_record" and _form_caption(source, start, end):
        return False
    parts = [analyzer().parse(w)[0].tag.POS for w in words]
    if all(pos == "ADVB" for pos in parts):
        return False
    # Оборот «при нагрузке» без описания признака зависит от остальной фразы.
    # Глагольное выражение «в ушах звенит» сохраняет собственное сказуемое.
    predicate = any(pos in {"VERB", "INFN", "PRTS", "PRED"} for pos in parts)
    if parts[0] == "PREP" and not predicate:
        return False
    return not (predicate and ("PRCL" in parts or "ли" in words))


def _alias(kind, phrase, label):
    matches = [t for t in terms() if t.fact_type == kind and t.label == label]
    if len(matches) == 1:
        return {"label": matches[0].label, "phrase": phrase, "code": matches[0].code}
    return None


@dataclass
class TermDiscovery:
    """Сбор только подтверждённых названий. Не хранит поля лечения, диагноза или пациента."""

    doc: object
    items: list[dict] = field(default_factory=list)

    def consider(self, source: EvidenceWindow, kind: str, quote: str, attrs: dict, *, located=None):
        if kind not in _KINDS or not isinstance(attrs, dict):
            return
        novel, alias = attrs.get("new_term"), attrs.get("alias_candidate")
        phrase = novel or alias
        if not isinstance(phrase, str) or bool(novel) == bool(alias):
            return
        try:
            if located is None:
                start, end = source.locate(quote, attrs.get("quote_anchor"))
            else:
                start, end = located.start, located.end
            if end <= source.window.cursor or not source.visible(start, end):
                return
            original = source.text[start:end]
            offset, limit = exact_term(phrase, original)
            position = start + offset
            if not is_concept_name(phrase, kind):
                return
            if not _standalone_term(source, kind, position, start + limit, getattr(self.doc, "doc_type", None)):
                return
            if kind == "diagnosis" and not language()["diagnosis_heading"].search(_fold(original[:offset])):
                return
            if any(hit.start < limit and hit.end > offset for hit in _matches(_fold(original))):
                return
            patient = getattr(self.doc, "patient", None)
            require_safe_text(
                phrase, patient_code=getattr(patient, "code", None), aliases=getattr(patient, "aliases", ()) or (),
            )
        except (ValueError, TypeError, GatewayError):
            return
        candidate = {
            "term_only": True, "fact_type": kind, "label": phrase, "term_candidate": phrase,
            "term_position": position, "start": start, "end": end,
        }
        if alias and (target := _alias(kind, phrase, attrs.get("label"))):
            candidate["alias_candidate"] = target
        self.items.append(candidate)

    def discard(self, item):
        self.items[:] = [candidate for candidate in self.items if candidate != item]

    def remaining(self, clinical):
        # Если проверяемый факт уже сохранил этот термин, достаточно его карточки.
        def key(item):
            phrase = item.get("term_candidate") or item.get("term_literal") or ""
            return suggestion_key(item["fact_type"], phrase, item.get("alias_candidate")), item.get("term_position")

        seen = {key(value) for value in clinical if value.get("term_position") is not None}
        result = []
        for candidate in self.items:
            if key(candidate) not in seen:
                result.append(candidate)
                seen.add(key(candidate))
        return result
